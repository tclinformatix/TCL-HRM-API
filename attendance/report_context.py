"""
One prefetched bundle of everything an attendance report asks per employee-day.

Reports repeat the same handful of questions for every employee on every date: is this
a weekend, is it a holiday, what shift were they on, is there a pending leave or
regularization, what were their punches. Each of those was answered with its own query
*inside* the nested loop, so a 500-employee month asked them ~15,000 times each.
``company_custom_range_report`` also called ``BiotimeService.fetch_all_records`` in
there - a full-company HTTP crawl of BioTime, per employee, per day, discarding
everything but one person's punches.

Build one of these per request and answer from memory.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections import Counter, defaultdict

from .holiday_calendar import HolidayCalendar
from .models import AttendanceRecord, AttendanceRegularizationRequest, BiotimePunch
from .shift_resolver import ownership_window, resolve_windows

logger = logging.getLogger(__name__)

WEEKLY_HOLIDAYS = 'Weekly Holidays'

_WEEKDAY_NUMBERS = {
    'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
    'friday': 4, 'saturday': 5, 'sunday': 6,
}


class ReportContext:
    """Prefetched answers for a company, a set of employees and a date range."""

    def __init__(self, company, employees, start: dt.date, end: dt.date, *,
                 with_punches: bool = False):
        self.company = company
        self.employees = list(employees)
        self.start = start
        self.end = end
        self.dates = [start + dt.timedelta(days=offset)
                      for offset in range((end - start).days + 1)]

        self._weekend_weekdays = self._load_weekend_weekdays()
        self.calendar = HolidayCalendar(
            company, start, end,
            locations={e.employee_working_location for e in self.employees
                       if e.employee_working_location},
        ).load_employee_specific(self.employees)

        self.windows = resolve_windows(self.employees, self.dates, company=company)
        self._records = self._load_records()
        self._pending_leave = self._load_pending_leave()
        self._pending_regularization = self._load_pending_regularization()
        self._punches = self._load_punches() if with_punches else {}

    # -- loading ----------------------------------------------------------

    def _load_weekend_weekdays(self) -> set:
        """
        The company's weekly non-working days, resolved once.

        ``get_company_non_working_days`` is a DB ``.get()``, and it was called inside
        the per-day loop - so ``employees x days`` times for a value that cannot
        change during a request. Its unguarded ``.get()`` also raises when a company
        has no (or several) "Weekly Holidays" rows, which the callers' blanket
        ``except`` turned into an opaque 400.
        """
        from business_company.models import Holiday

        # Any company-wide weekly recurring holiday counts, whatever it is called: the
        # name was a convention, and a company that named its row differently lost
        # every weekend from its reports.
        days = ','.join(
            Holiday.objects.filter(
                company=self.company, is_recurring_weekly=True, location__isnull=True,
            ).exclude(non_working_days__isnull=True).values_list('non_working_days', flat=True)
        )
        return {
            _WEEKDAY_NUMBERS[name]
            for name in (d.strip().lower() for d in days.split(','))
            if name in _WEEKDAY_NUMBERS
        }

    def _load_records(self) -> dict:
        rows = (
            AttendanceRecord.objects
            .filter(employee__in=self.employees, date__range=(self.start, self.end))
            .select_related('employee', 'created_by', 'locked_by')
            .order_by('date')
        )
        # Indexed both ways up front. Scanning the flat dict per employee would be
        # O(employees^2 x days) - a Python-level N+1 replacing the SQL one.
        self._records_by_employee = defaultdict(list)
        by_pair = {}
        for record in rows:
            by_pair[(record.employee_id, record.date)] = record
            self._records_by_employee[record.employee_id].append(record)
        return by_pair

    def _load_pending_leave(self) -> dict:
        """``{(employee_id, date): (leave_request_pk, company_pk)}`` for pending leave in range."""
        from service_leave_management.models import LeaveRequest

        pending = {}
        rows = LeaveRequest.objects.filter(
            employee__in=self.employees,
            leave_start_date__lte=self.end,
            leave_end_date__gte=self.start,
            status='Pending',
        ).values_list(
            'pk', 'employee_id', 'leave_start_date', 'leave_end_date', 'employee__employee_company_id',
        )

        for pk, employee_id, leave_start, leave_end, company_id in rows:
            cursor = max(leave_start, self.start)
            stop = min(leave_end, self.end)
            while cursor <= stop:
                pending.setdefault((employee_id, cursor), (pk, company_id))
                cursor += dt.timedelta(days=1)
        return pending

    def _load_pending_regularization(self) -> dict:
        """``{(employee_id, date): (request_pk, company_pk)}`` for pending requests."""
        rows = AttendanceRegularizationRequest.objects.filter(
            employee__in=self.employees,
            attendance_record__date__range=(self.start, self.end),
            status='pending',
        ).values_list(
            'pk', 'employee_id', 'attendance_record__date', 'employee__employee_company_id',
        )

        return {
            (employee_id, record_date): (pk, company_id)
            for pk, employee_id, record_date, company_id in rows
        }

    def _load_punches(self) -> dict:
        """
        Stored punches, keyed by the shift that owns them.

        Reads the local ``BiotimePunch`` table. This used to be an HTTP call to
        BioTime per employee per day; for a 500-employee month that was 15,000
        full-company crawls to display a handful of punch times.
        """
        if not self.windows:
            return {}

        earliest = min(ownership_window(w)[0] for w in self.windows.values())
        latest = max(ownership_window(w)[1] for w in self.windows.values())

        rows = (
            BiotimePunch.objects
            .filter(company=self.company,
                    employee__in=self.employees,
                    punch_time__gte=earliest,
                    punch_time__lt=latest)
            .values_list('employee_id', 'punch_time', 'area_alias', 'terminal_alias')
            .order_by('punch_time')
        )

        windows_by_employee = defaultdict(list)
        for (employee_id, _date), window in self.windows.items():
            windows_by_employee[employee_id].append(window)

        by_pair = defaultdict(list)
        for employee_id, punch_time, area, terminal in rows:
            for window in windows_by_employee.get(employee_id, ()):
                lower, upper = ownership_window(window)
                if lower <= punch_time < upper:
                    by_pair[(employee_id, window.date)].append({
                        'time': punch_time,
                        'location': area or 'Unknown',
                        'terminal': terminal or 'Unknown',
                    })
                    break
        return by_pair

    # -- queries ----------------------------------------------------------

    def record_for(self, employee, date: dt.date):
        return self._records.get((getattr(employee, 'pk', employee), date))

    def records_for(self, employee) -> list:
        """This employee's records in the range, date-ordered."""
        return self._records_by_employee.get(getattr(employee, 'pk', employee), [])

    def is_weekend(self, date: dt.date) -> bool:
        return date.weekday() in self._weekend_weekdays

    def is_holiday(self, employee, date: dt.date) -> bool:
        location = getattr(employee, 'employee_working_location', None)
        return self.calendar.is_off_for(employee, date, location)

    def holiday_info(self, employee, date: dt.date):
        """Name/type/description of the holiday covering ``date``, or None."""
        location = getattr(employee, 'employee_working_location', None)
        holiday = self.calendar.holiday_for(date, location)
        if holiday is None:
            if self.calendar.has_specific_holiday(employee, date):
                return {'name': 'Employee Holiday', 'type': 'weekly', 'description': ''}
            return None

        holiday_type = (
            'weekly' if holiday.is_recurring_weekly else
            'monthly' if holiday.is_recurring_monthly else
            'yearly' if holiday.is_recurring_yearly else 'one-time'
        )
        return {
            'name': holiday.name,
            'type': holiday_type,
            'description': holiday.description or '',
        }

    def summary_for(self, employee) -> dict:
        """
        Per-status counts and hour totals for one employee, computed in memory.

        Reports did this with five to seven separate ``COUNT(*)`` round-trips plus an
        aggregate, *per employee* - and then, because ``sum(r.x for r in qs)`` twice
        over the same queryset does not reuse a result cache, executed the queryset
        two more times to total the hours.
        """
        records = self.records_for(employee)
        counts = Counter(record.status for record in records)

        worked = sum(record.workhours or 0 for record in records)
        overtime = sum(record.overtime_hours or 0 for record in records)
        late_minutes = sum(record.late_minutes or 0 for record in records)

        return {
            'records': records,
            'total_records': len(records),
            'present': counts['present'] + counts['exchanged_leave'],
            'absent': counts['absent'],
            'late': counts['late'],
            'half_day': counts['half_day'],
            'on_leave': counts['on_leave'],
            'holiday': counts['holiday'],
            'working_days': len(records) - counts['holiday'],
            'total_worked_hours': worked,
            'total_overtime_hours': overtime,
            'total_regular_hours': worked - overtime,
            'total_late_minutes': late_minutes,
            'total_late_hours': late_minutes / 60,
        }

    def window_for(self, employee, date: dt.date):
        return self.windows.get((getattr(employee, 'pk', employee), date))

    def duty_duration_hours(self, employee, date: dt.date) -> float:
        """
        Contracted length of this employee's shift on this date.

        Reports used to resolve one schedule for the whole period and stamp its
        duration on every day, using ``datetime.combine(date.today(), ...)`` - so the
        window was built against *today* rather than the day being reported, an
        employee who changed shift mid-month got one arbitrary shift throughout, and a
        24-hour shift measured zero.
        """
        window = self.window_for(employee, date)
        return window.duration_hours if window else 0.0

    def pending_markers(self, employee, date: dt.date) -> str:
        """``'*AFL'``, ``'*AFR'``, both, or ``''`` - two EXISTS queries, now zero."""
        key = (getattr(employee, 'pk', employee), date)
        markers = []
        if key in self._pending_leave:
            markers.append('*AFL')
        if key in self._pending_regularization:
            markers.append('*AFR')
        return ' '.join(markers)

    def leave_details(self, employee, date: dt.date) -> dict:
        """Pending-leave block, identical in shape to ``get_leave_details_for``."""
        from notification.utils.service import notification_service

        found = self._pending_leave.get((getattr(employee, 'pk', employee), date))
        if found is None:
            return {'applied_for_leave': False, 'link': ''}
        pk, company_id = found
        return {
            'applied_for_leave': True,
            'link': notification_service.generate_link(
                f'leave-management/employee-leave-management/{pk}?company={company_id}'
            ),
        }

    def regularization_details(self, employee, date: dt.date) -> dict:
        """Pending-regularization block, identical in shape to the viewset helper."""
        from notification.utils.service import notification_service

        found = self._pending_regularization.get((getattr(employee, 'pk', employee), date))
        if found is None:
            return {'applied_for_regularization': False, 'link': ''}
        pk, company_id = found
        return {
            'applied_for_regularization': True,
            'link': notification_service.generate_link(
                f'attendance/employee-regularization/{pk}?company={company_id}'
            ),
        }

    def punches_for(self, employee, date: dt.date) -> list:
        return self._punches.get((getattr(employee, 'pk', employee), date), [])
