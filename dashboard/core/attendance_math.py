"""
Attendance counts and rate for one employee over one date range.

There is exactly one definition of the attendance rate in this codebase and it
lives in :mod:`attendance.metrics`. This module does not restate it -- it
assembles the inputs that formula needs and hands them over.

What it exists to prevent, all of which the dashboard it replaces did:

- **A guessed denominator.** `EmployeeDashboard._calculate_working_days_in_month`
  returns a hardcoded 22 when a company has no `AttendanceSettings`, and
  `days * 0.7` from a bare `except`. Both are inventions, and both silently
  change every percentage on the page.
- **`Holiday.is_date_off`.** It matches `Q(location=...)` *or*
  `Q(location__isnull=True)`, never both, so passing a location -- which every
  caller does -- hides every company-wide holiday. Eid and the annual shutdown
  became working days and everyone looked absent. :class:`HolidayCalendar`
  documents this verbatim and is the fixed reader.
- **A query per employee per day.** The calendar is loaded once for the range.

The rate itself is `attendance.metrics.attendance_rate`, which returns ``None``
-- not ``0.0`` -- for a period with no working days, because a month of nothing
but holidays has an undefined rate and 0% reads as "never showed up".
"""
import datetime as dt
from dataclasses import dataclass, field

from django.db.models import Count, Q

from attendance import metrics
from attendance.holiday_calendar import HolidayCalendar
from attendance.models import AttendanceRecord, AttendanceStatus
from employee.models import EmployeeWorkSchedule


def _iter_dates(start, end):
    current = start
    while current <= end:
        yield current
        current += dt.timedelta(days=1)


def scheduled_ranges(employee):
    """
    The windows in which this employee has a shift, oldest first.

    A null `effective_from` is an unbounded start and a null `effective_to` an
    unbounded end -- both are nullable on the model and both occur, typically on
    the row somebody created when the employee joined and never dated.
    """
    rows = EmployeeWorkSchedule.objects.filter(
        employee=employee, workshift__isnull=False,
    ).values_list('effective_from', 'effective_to')
    return [(start or dt.date.min, end or dt.date.max) for start, end in rows]


@dataclass
class AttendanceWindow:
    """
    One employee's attendance over one range, with every number reconcilable.

    `working_days` is the denominator: days that were neither a holiday nor a
    weekly off *and* on which the employee had a shift. `unscheduled_days` is
    reported beside it rather than folded into it -- an employee with no work
    schedule owes no attendance, and quietly counting those days either way
    turns a data-entry gap into a performance figure.
    """

    start: dt.date
    end: dt.date
    working_days: int = 0
    unscheduled_days: int = 0
    off_days: int = 0
    counts: dict = field(default_factory=dict)

    @property
    def present(self):
        return self.counts.get(AttendanceStatus.PRESENT, 0)

    @property
    def late(self):
        return self.counts.get(AttendanceStatus.LATE, 0)

    @property
    def half_day(self):
        return self.counts.get(AttendanceStatus.HALF_DAY, 0)

    @property
    def on_leave(self):
        return self.counts.get(AttendanceStatus.ON_LEAVE, 0)

    @property
    def exchanged_leave(self):
        return self.counts.get(AttendanceStatus.EXCHANGED_LEAVE, 0)

    @property
    def absent(self):
        return self.counts.get(AttendanceStatus.ABSENT, 0)

    @property
    def credited(self):
        return metrics.credited_days(
            self.present, self.late, self.half_day, self.on_leave, self.exchanged_leave,
        )

    @property
    def rate(self):
        """``None`` when nothing was owed. Never a fabricated 0.0."""
        return metrics.attendance_rate(
            present=self.present, late=self.late, half_day=self.half_day,
            on_leave=self.on_leave, exchanged_leave=self.exchanged_leave,
            working_days=self.working_days,
        )

    @property
    def unrecorded_days(self):
        """
        Working days with no attendance row at all.

        Not the same as absent: absence is a recorded judgement, this is a gap.
        The old HR dashboard added the absent count only `if total_records > 0`,
        so a day nobody synced reported zero absences instead of everybody
        missing -- which is the failure this number makes visible.
        """
        recorded = sum(
            count for status, count in self.counts.items()
            if status != AttendanceStatus.HOLIDAY
        )
        return max(self.working_days - recorded, 0)

    def serialize(self):
        return {
            'from': self.start.isoformat(),
            'to': self.end.isoformat(),
            'working_days': self.working_days,
            'unscheduled_days': self.unscheduled_days,
            'off_days': self.off_days,
            'present': self.present,
            'late': self.late,
            'half_day': self.half_day,
            'on_leave': self.on_leave,
            'exchanged_leave': self.exchanged_leave,
            'absent': self.absent,
            'unrecorded_days': self.unrecorded_days,
            'credited_days': self.credited,
            'rate': self.rate,
            'rate_display': metrics.format_rate(self.rate),
            'rate_label': metrics.ATTENDANCE_RATE_LABEL,
        }


def build_window(employee, start, end, calendar=None):
    """
    Two queries: the status counts, and the schedule rows.

    (Plus whatever the shared :class:`HolidayCalendar` costs, which is why the
    caller may pass one in -- a provider covering several employees or several
    ranges builds it once.)
    """
    if end < start:
        start, end = end, start

    if calendar is None:
        calendar = HolidayCalendar(
            employee.employee_company, start, end,
            locations=[employee.employee_working_location] if employee.employee_working_location else None,
        )
        calendar.load_employee_specific([employee])

    counts = {
        row['status']: row['total']
        for row in AttendanceRecord.objects
        .filter(employee=employee, date__gte=start, date__lte=end)
        .values('status')
        .annotate(total=Count('id'))
    }

    ranges = scheduled_ranges(employee)
    location = employee.employee_working_location

    window = AttendanceWindow(start=start, end=end, counts=counts)
    for date in _iter_dates(start, end):
        if calendar.is_off_for(employee, date, location):
            window.off_days += 1
            continue
        if not any(low <= date <= high for low, high in ranges):
            # No shift on this date. Not a working day, and reported separately
            # so the gap is visible rather than absorbed into the percentage.
            window.unscheduled_days += 1
            continue
        window.working_days += 1

    return window

# ---------------------------------------------------------------------------
# Many employees at once.


def _calendars_for(employees, start, end):
    """
    One :class:`HolidayCalendar` per company in the population.

    Holidays are company-scoped, and a workforce view spans several companies.
    Building one calendar per employee would put the query count back where
    `HolidayCalendar` was written to take it from.
    """
    by_company = {}
    for employee in employees:
        company = employee.employee_company
        if company is None:
            continue
        by_company.setdefault(company.pk, (company, []))[1].append(employee)

    calendars = {}
    for company_id, (company, members) in by_company.items():
        locations = {
            member.employee_working_location for member in members
            if member.employee_working_location is not None
        }
        calendar = HolidayCalendar(company, start, end, locations=locations or None)
        calendar.load_employee_specific(members)
        calendars[company_id] = calendar
    return calendars


def build_windows(employees, start, end):
    """
    An :class:`AttendanceWindow` per employee, in a fixed number of queries.

    Three plus one per company: the status counts grouped by employee, the
    schedule rows for the whole population, and each company's holiday calendar.
    Nothing scales with the number of days or the number of employees.

    Returns `{employee_pk: AttendanceWindow}`. Employees with no rows still get
    a window, because "nobody recorded anything for this person" is a fact the
    data-quality view needs and a silent omission would hide.
    """
    employees = list(employees)
    if not employees:
        return {}
    if end < start:
        start, end = end, start

    counts = {}
    for row in (AttendanceRecord.objects
                .filter(employee__in=employees, date__gte=start, date__lte=end)
                .values('employee_id', 'status')
                .annotate(total=Count('id'))):
        counts.setdefault(row['employee_id'], {})[row['status']] = row['total']

    ranges = {}
    for employee_id, low, high in EmployeeWorkSchedule.objects.filter(
        employee__in=employees, workshift__isnull=False,
    ).values_list('employee_id', 'effective_from', 'effective_to'):
        ranges.setdefault(employee_id, []).append(
            (low or dt.date.min, high or dt.date.max)
        )

    calendars = _calendars_for(employees, start, end)
    dates = list(_iter_dates(start, end))

    windows = {}
    for employee in employees:
        window = AttendanceWindow(
            start=start, end=end, counts=counts.get(employee.pk, {}),
        )
        calendar = calendars.get(getattr(employee.employee_company, 'pk', None))
        scheduled = ranges.get(employee.pk, [])
        location = employee.employee_working_location

        for date in dates:
            if calendar is not None and calendar.is_off_for(employee, date, location):
                window.off_days += 1
                continue
            if not any(low <= date <= high for low, high in scheduled):
                window.unscheduled_days += 1
                continue
            window.working_days += 1

        windows[employee.pk] = window
    return windows


def aggregate(windows):
    """
    Roll several windows into one set of figures.

    The rate is `sum(numerators) / sum(denominators)`, NOT the mean of the
    per-employee rates. Those differ whenever people have different numbers of
    working days -- a part-timer with four owed days and a perfect record would
    otherwise pull the company average as hard as someone with twenty-two.
    """
    windows = list(windows)
    totals = {
        'employees': len(windows),
        'working_days': sum(w.working_days for w in windows),
        'unscheduled_days': sum(w.unscheduled_days for w in windows),
        'off_days': sum(w.off_days for w in windows),
        'present': sum(w.present for w in windows),
        'late': sum(w.late for w in windows),
        'half_day': sum(w.half_day for w in windows),
        'on_leave': sum(w.on_leave for w in windows),
        'exchanged_leave': sum(w.exchanged_leave for w in windows),
        'absent': sum(w.absent for w in windows),
        'unrecorded_days': sum(w.unrecorded_days for w in windows),
    }
    totals['credited_days'] = metrics.credited_days(
        totals['present'], totals['late'], totals['half_day'],
        totals['on_leave'], totals['exchanged_leave'],
    )
    rate = metrics.attendance_rate(
        present=totals['present'], late=totals['late'], half_day=totals['half_day'],
        on_leave=totals['on_leave'], exchanged_leave=totals['exchanged_leave'],
        working_days=totals['working_days'],
    )
    totals['rate'] = rate
    totals['rate_display'] = metrics.format_rate(rate)
    totals['rate_label'] = metrics.ATTENDANCE_RATE_LABEL

    # How much of the period the rate is actually built from.
    #
    # This exists because the rate alone is not interpretable. A population with
    # 10,076 owed days and 1,311 attendance rows produces a mathematically
    # correct 9.9% that reads as a catastrophic attendance problem, when what it
    # actually says is that 87% of the period was never recorded. The number is
    # not wrong; presenting it without this is.
    totals['coverage'] = (
        None if not totals['working_days']
        else (totals['working_days'] - totals['unrecorded_days']) / totals['working_days'] * 100
    )
    return totals
