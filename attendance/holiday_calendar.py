"""
Answering "is this a day off for this employee?" without a query per employee per day.

``Holiday.is_date_off`` costs two queries every call (an EXISTS over explicit holidays,
then a full fetch of weekly holidays that it loops over in Python), and
``EmployeeSpecificHolidayUtil.employee_has_specific_holiday`` costs a third with an
unindexable ``holiday_days__contains`` substring match. Every report and the sync
called all three *inside* a per-employee, per-day loop - so a 500-employee month asked
the same handful of questions 45,000 times.

This loads the same data once for a whole date range and answers from memory. The
truth rules are copied from ``Holiday.is_date_off`` deliberately, so behaviour does not
drift; the only change is when the rows are read.
"""

from __future__ import annotations

import datetime as dt
from typing import Iterable, Optional

from django.db.models import Q

from business_company.models import Holiday
from employee.models import EmployeeSpecificHoliday

_WEEKDAY_NAMES = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


def _day_name(date: dt.date) -> str:
    return _WEEKDAY_NAMES[date.weekday()]


class HolidayCalendar:
    """
    Prefetched holiday answers for one company over one date range.

    Build once per sync batch or per report request, then call
    :meth:`is_company_holiday` and :meth:`is_off_for` freely.
    """

    def __init__(self, company, start: dt.date, end: dt.date, locations: Optional[Iterable] = None):
        self.company = company
        self.start = start
        self.end = end

        self._explicit = []
        self._weekly = []
        self._specific_days_by_employee: dict[int, set] = {}
        self._company_cache: dict[tuple, bool] = {}

        self._load(locations)

    # -- loading ----------------------------------------------------------

    def _load(self, locations):
        location_ids = None
        if locations is not None:
            location_ids = {getattr(loc, 'pk', loc) for loc in locations if loc is not None}

        holidays = Holiday.objects.filter(company=self.company)
        if location_ids:
            holidays = holidays.filter(Q(location__isnull=True) | Q(location_id__in=location_ids))

        for holiday in holidays:
            if holiday.is_recurring_weekly:
                self._weekly.append(holiday)
            else:
                self._explicit.append(holiday)

    def load_employee_specific(self, employees):
        """
        Prefetch per-employee weekly offs for the given employees.

        Separate from ``__init__`` because the employee set is not always known when
        the calendar is built (reports scope it later).
        """
        employee_ids = [getattr(e, 'pk', e) for e in employees]
        if not employee_ids:
            return self

        for row in EmployeeSpecificHoliday.objects.filter(employee_id__in=employee_ids):
            days = row.holiday_days
            if not days:
                continue
            if isinstance(days, str):
                names = {d.strip().lower() for d in days.split(',') if d.strip()}
            else:
                names = {str(d).strip().lower() for d in days}
            self._specific_days_by_employee.setdefault(row.employee_id, set()).update(names)

        return self

    # -- queries ----------------------------------------------------------

    def _matches_explicit(self, holiday, date: dt.date) -> bool:
        if holiday.date is None:
            return False
        if holiday.end_date and holiday.date <= date <= holiday.end_date:
            return True
        if holiday.date == date and not holiday.end_date:
            return True
        if holiday.is_recurring_monthly and holiday.date.day == date.day:
            return True
        if (holiday.is_recurring_yearly
                and holiday.date.day == date.day
                and holiday.date.month == date.month):
            return True
        return False

    def _in_scope(self, holiday, location_id) -> bool:
        """
        A holiday applies if it is company-wide, or if it names this location.

        ``Holiday.location`` is a nullable FK, and a null there means "not scoped to a
        location" - i.e. the whole company. ``Holiday.is_date_off`` reads it the other
        way round: given a location it matches ``Q(location=location)`` only, and given
        none it matches ``Q(location__isnull=True)`` only. So the two kinds of holiday
        were mutually exclusive, and since the sync always passed a location, a
        company-wide holiday **never applied to anybody**. Eid, national holidays, the
        annual shutdown - all silently ignored, every employee marked absent.
        """
        if holiday.location_id is None:
            return True
        return location_id is not None and holiday.location_id == location_id

    def is_company_holiday(self, date: dt.date, location=None) -> bool:
        """Company-wide or location-specific holiday for ``date``."""
        location_id = getattr(location, 'pk', location)
        cache_key = (date, location_id)
        if cache_key in self._company_cache:
            return self._company_cache[cache_key]

        def in_scope(holiday):
            return self._in_scope(holiday, location_id)

        result = any(
            in_scope(holiday) and self._matches_explicit(holiday, date)
            for holiday in self._explicit
        )

        if not result:
            name = _day_name(date)
            for holiday in self._weekly:
                if not in_scope(holiday) or not holiday.non_working_days:
                    continue
                if name in {d.strip().lower() for d in holiday.non_working_days.split(',')}:
                    result = True
                    break

        self._company_cache[cache_key] = result
        return result

    def has_specific_holiday(self, employee, date: dt.date) -> bool:
        """Per-employee weekly off. Requires :meth:`load_employee_specific` first."""
        days = self._specific_days_by_employee.get(getattr(employee, 'pk', employee))
        return bool(days) and _day_name(date) in days

    def is_off_for(self, employee, date: dt.date, location=None) -> bool:
        """The question the sync and every report actually ask."""
        return (
            self.is_company_holiday(date, location)
            or self.has_specific_holiday(employee, date)
        )

    def holiday_for(self, date: dt.date, location=None):
        """
        The Holiday row behind :meth:`is_company_holiday`, for reports that show a name.

        Report code used to re-query for this immediately after ``is_date_off`` had
        already found it - two more queries per day to recover data just thrown away.
        """
        location_id = getattr(location, 'pk', location)

        def in_scope(holiday):
            return self._in_scope(holiday, location_id)

        for holiday in self._explicit:
            if in_scope(holiday) and self._matches_explicit(holiday, date):
                return holiday

        name = _day_name(date)
        for holiday in self._weekly:
            if not in_scope(holiday) or not holiday.non_working_days:
                continue
            if name in {d.strip().lower() for d in holiday.non_working_days.split(',')}:
                return holiday
        return None
