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
- **A denominator containing next week.** The range a dashboard asks for is
  usually "this month", which on the 10th is two-thirds in the future. Counting
  those shifts as owed both depressed the rate and produced a warning telling
  the employee that twenty days of attendance were missing. `as_of` bounds it.
- **A numerator counting days the denominator excluded.** Bounding the
  denominator is only half the job. The status counts used to come from one
  aggregate over the whole range, so every day the loop below skipped -- a
  holiday, a weekly off, a day with no shift on the schedule, a day still ahead
  -- could still contribute to the numerator. Approving leave writes `ON_LEAVE`
  rows across the *entire* future span at approval time, so on the 10th of a
  month with leave booked for the 20th-24th the numerator gained five days the
  denominator never got, and the rate read 162%. Statuses are now tallied inside
  the same loop that builds the denominator, so a day can only be credited if it
  was owed. What is found on the other days is reported, not discarded.

The rate itself is `attendance.metrics.attendance_rate`, which returns ``None``
-- not ``0.0`` -- for a period with no working days, because a month of nothing
but holidays has an undefined rate and 0% reads as "never showed up".
"""
import datetime as dt
from dataclasses import dataclass, field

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
    weekly off, on which the employee had a shift, *and which have already
    happened*. `unscheduled_days` and `scheduled_ahead` are reported beside it
    rather than folded into it -- an employee with no work schedule owes no
    attendance, and neither does one whose shift is next Tuesday. Quietly
    counting either turns a calendar fact into a performance figure.

    `as_of` is where "already happened" stops. It defaults to today, so the
    common case -- a dashboard asking for the current month -- measures the part
    of the month that has been lived rather than the whole of it.
    """

    start: dt.date
    end: dt.date
    as_of: dt.date = None
    working_days: int = 0
    unscheduled_days: int = 0
    scheduled_ahead: int = 0
    off_days: int = 0
    # Credited records found on days that owed nothing. Split by which of the
    # denominator's three exclusions caught the day, because they mean different
    # things to a reader: a holiday worked, a shift missing from the schedule,
    # and leave already approved for next week are three different facts.
    credited_off_days: int = 0
    credited_unscheduled_days: int = 0
    credited_ahead_days: int = 0
    counts: dict = field(default_factory=dict)

    #: `weekday index (Mon=0) -> {working_days, present, late, ...}`, counted only
    #: over days that are in `working_days`.
    #:
    #: Kept per weekday rather than per date because that is the only shape any
    #: reader has ever wanted from it, and a per-date dict over a 60-day range
    #: times 350 employees is 21,000 entries held to answer a seven-bar chart.
    #: The same guard as `counts` applies: a day only lands here once the loop
    #: has decided it was owed, so a weekday rate can never exceed 100%.
    weekday_counts: dict = field(default_factory=dict)

    #: Exclusion reason -> the counter it feeds. Not annotated, so the dataclass
    #: leaves it as a plain class attribute rather than making it a field.
    _EXCLUDED_COUNTERS = {
        'off': 'credited_off_days',
        'unscheduled': 'credited_unscheduled_days',
        'ahead': 'credited_ahead_days',
    }

    #: The status keys a weekday bucket tallies. `HOLIDAY` is absent on purpose:
    #: a holiday is excluded from `working_days` before this is ever reached.
    _WEEKDAY_STATUSES = (
        AttendanceStatus.PRESENT, AttendanceStatus.LATE, AttendanceStatus.HALF_DAY,
        AttendanceStatus.ON_LEAVE, AttendanceStatus.EXCHANGED_LEAVE,
        AttendanceStatus.ABSENT,
    )

    def credit(self, status):
        """Count one record on a day that IS in `working_days`."""
        if status is not None:
            self.counts[status] = self.counts.get(status, 0) + 1

    def credit_weekday(self, weekday, status):
        """
        Tally one owed day against the weekday it fell on.

        Called from the same branch as :meth:`credit` and never from anywhere
        else, so the weekday denominators sum back to `working_days` exactly.
        """
        bucket = self.weekday_counts.get(weekday)
        if bucket is None:
            bucket = {'working_days': 0}
            bucket.update({str(name): 0 for name in self._WEEKDAY_STATUSES})
            self.weekday_counts[weekday] = bucket
        bucket['working_days'] += 1
        if status is not None and str(status) in bucket:
            bucket[str(status)] += 1

    def note_excluded(self, reason, status):
        """
        Note a credited record on a day that owed no attendance.

        Deliberately not added to `counts`: the day is not in `working_days`, so
        crediting it would put the numerator above the denominator, which is
        precisely how this rate used to exceed 100%. Counting it here keeps the
        fact visible instead -- the same choice `scheduled_ahead` and
        `unscheduled_days` already make for the denominator's side of it.
        """
        if status is None or status not in metrics.CREDITED_STATUSES:
            return
        counter = self._EXCLUDED_COUNTERS[reason]
        setattr(self, counter, getattr(self, counter) + 1)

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
        ELAPSED working days with no attendance row at all.

        Not the same as absent: absence is a recorded judgement, this is a gap.
        The old HR dashboard added the absent count only `if total_records > 0`,
        so a day nobody synced reported zero absences instead of everybody
        missing -- which is the failure this number makes visible.

        Elapsed, because `working_days` excludes anything after `as_of`. Before
        that clamp existed, asking for "this month" on the 10th reported the
        remaining twenty shifts as unrecorded and told the employee to go and
        ask HR about attendance that had not been owed yet.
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
            'as_of': self.as_of.isoformat() if self.as_of else None,
            'working_days': self.working_days,
            'unscheduled_days': self.unscheduled_days,
            # Scheduled shifts still in the future. Reported so the UI can say
            # "20 days still to come" as a neutral fact, rather than leaving the
            # reader to wonder why a full month shows eight working days.
            'scheduled_ahead': self.scheduled_ahead,
            'off_days': self.off_days,
            # Credit that was earned but is not owed, so is not in the rate.
            'credited_off_days': self.credited_off_days,
            'credited_unscheduled_days': self.credited_unscheduled_days,
            'credited_ahead_days': self.credited_ahead_days,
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


def build_window(employee, start, end, calendar=None, as_of=None):
    """
    Two queries: the status counts, and the schedule rows.

    (Plus whatever the shared :class:`HolidayCalendar` costs, which is why the
    caller may pass one in -- a provider covering several employees or several
    ranges builds it once.)

    `as_of` defaults to today and bounds what the window treats as owed. Callers
    with a request-scoped clock pass `context.as_of` so that a report run against
    a historical date reproduces the numbers of that date.
    """
    if end < start:
        start, end = end, start
    if as_of is None:
        as_of = dt.date.today()

    if calendar is None:
        calendar = HolidayCalendar(
            employee.employee_company, start, end,
            locations=[employee.employee_working_location] if employee.employee_working_location else None,
        )
        calendar.load_employee_specific([employee])

    # By date, not aggregated by status: a status only counts once the loop
    # below has decided the date was owed. `(employee, date)` is unique
    # (`unique_employee_date_attendance`), so a dict cannot lose a row.
    statuses = dict(
        AttendanceRecord.objects
        .filter(employee=employee, date__gte=start, date__lte=end)
        .values_list('date', 'status')
    )

    ranges = scheduled_ranges(employee)
    location = employee.employee_working_location

    window = AttendanceWindow(start=start, end=end, as_of=as_of)
    for date in _iter_dates(start, end):
        status = statuses.get(date)
        if calendar.is_off_for(employee, date, location):
            window.off_days += 1
            window.note_excluded('off', status)
            continue
        if not any(low <= date <= high for low, high in ranges):
            # No shift on this date. Not a working day, and reported separately
            # so the gap is visible rather than absorbed into the percentage.
            window.unscheduled_days += 1
            window.note_excluded('unscheduled', status)
            continue
        if date > as_of:
            # A shift that has not come round yet. Counted separately for the
            # same reason as an unscheduled day: nothing is owed, so folding it
            # into the denominator would report an attendance problem that is
            # really just a calendar.
            window.scheduled_ahead += 1
            window.note_excluded('ahead', status)
            continue
        window.working_days += 1
        window.credit(status)
        window.credit_weekday(date.weekday(), status)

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


def build_windows(employees, start, end, as_of=None):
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
    if as_of is None:
        as_of = dt.date.today()

    statuses = {}
    for employee_id, date, status in (
        AttendanceRecord.objects
        .filter(employee__in=employees, date__gte=start, date__lte=end)
        .values_list('employee_id', 'date', 'status')
    ):
        statuses.setdefault(employee_id, {})[date] = status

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
        window = AttendanceWindow(start=start, end=end, as_of=as_of)
        calendar = calendars.get(getattr(employee.employee_company, 'pk', None))
        scheduled = ranges.get(employee.pk, [])
        own = statuses.get(employee.pk, {})
        location = employee.employee_working_location

        for date in dates:
            status = own.get(date)
            if calendar is not None and calendar.is_off_for(employee, date, location):
                window.off_days += 1
                window.note_excluded('off', status)
                continue
            if not any(low <= date <= high for low, high in scheduled):
                window.unscheduled_days += 1
                window.note_excluded('unscheduled', status)
                continue
            if date > as_of:
                window.scheduled_ahead += 1
                window.note_excluded('ahead', status)
                continue
            window.working_days += 1
            window.credit(status)
            window.credit_weekday(date.weekday(), status)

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
        'scheduled_ahead': sum(w.scheduled_ahead for w in windows),
        'off_days': sum(w.off_days for w in windows),
        'credited_off_days': sum(w.credited_off_days for w in windows),
        'credited_unscheduled_days': sum(w.credited_unscheduled_days for w in windows),
        'credited_ahead_days': sum(w.credited_ahead_days for w in windows),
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


#: Monday first, matching the calendar grids everywhere else in the workspace.
WEEKDAY_LABELS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


def aggregate_weekdays(windows):
    """
    The same rate, asked seven times: once per day of the week.

    A period rate says *how much* attendance is missing; this says *when*. They
    are different questions and only the second one is actionable -- a workforce
    that is fine Tuesday to Thursday and 20 points down on Sunday has a shift or
    a weekend-roster problem, not an attendance culture problem, and no trend
    line over dates can show that because every bucket mixes all seven days.

    Built from `AttendanceWindow.weekday_counts`, which is filled in the same
    branch that fills `working_days`, so the seven denominators sum back to the
    period's own denominator exactly. Rows for weekdays nobody was ever owed a
    shift on are still returned, with `working_days: 0` and a `None` rate --
    dropping them would silently reshape the axis between one period and the
    next, and a `None` rate is what "nothing was owed" means everywhere else
    in this module.

    Returns seven rows, Monday first.
    """
    totals = {index: {} for index in range(7)}
    for window in windows:
        for index, bucket in (window.weekday_counts or {}).items():
            target = totals.setdefault(index, {})
            for name, value in bucket.items():
                target[name] = target.get(name, 0) + value

    rows = []
    for index in range(7):
        bucket = totals.get(index) or {}
        working_days = bucket.get('working_days', 0)
        counted = {
            name: bucket.get(str(name), 0)
            for name in AttendanceWindow._WEEKDAY_STATUSES
        }
        recorded = sum(counted.values())
        rate = metrics.attendance_rate(
            present=counted[AttendanceStatus.PRESENT],
            late=counted[AttendanceStatus.LATE],
            half_day=counted[AttendanceStatus.HALF_DAY],
            on_leave=counted[AttendanceStatus.ON_LEAVE],
            exchanged_leave=counted[AttendanceStatus.EXCHANGED_LEAVE],
            working_days=working_days,
        )
        rows.append({
            'weekday': WEEKDAY_LABELS[index],
            'index': index,
            'working_days': working_days,
            'present': counted[AttendanceStatus.PRESENT],
            'late': counted[AttendanceStatus.LATE],
            'half_day': counted[AttendanceStatus.HALF_DAY],
            'on_leave': counted[AttendanceStatus.ON_LEAVE],
            'absent': counted[AttendanceStatus.ABSENT],
            'unrecorded_days': max(working_days - recorded, 0),
            'rate': rate,
            'rate_display': metrics.format_rate(rate),
        })
    return rows
