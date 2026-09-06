"""
HR Analytics: workforce, attendance health, leave and data quality.

Every queryset here starts from `ScopeFilter`, without exception. That is the
whole point of the rewrite: the endpoint this replaces scoped its *employee*
queryset to the caller's companies and locations and then built the attendance
queryset beside it filtered by date alone --

    attendance_queryset = AttendanceRecord.objects.filter(
        date__gte=start_date, date__lte=end_date,
    )

-- so every count, percentage, ranking and trend on a permission-gated endpoint
was computed over the entire database, and then divided by a scoped headcount.
A single-location HR officer saw the whole group's attendance and a percentage
built from two incompatible populations.

`ScopeFilter.by_employee` always applies company AND location, and has no
argument that turns either half off, so that shape cannot be written again.
"""
import datetime as dt

from django.db.models import Count, Q

from attendance.models import AttendanceStatus
from dashboard.core import features as F
from dashboard.core import params as param_utils
from dashboard.core import periods
from dashboard.core.attendance_math import aggregate, build_windows
from dashboard.core.cache import TTL_HISTORICAL, TTL_SERIES, TTL_TODAY
from dashboard.core.errors import BadParameter
from dashboard.core.provider import AnalyticsProvider, register
from employee.models import (
    EmployeeBasicInformation,
    EmployeeContactInformation,
    EmployeeEducationalInformation,
    EmployeeEmergencyContactInformation,
    EmployeeNationalityInformation,
    EmployeePersonalInformation,
    EmployeeWorkSchedule,
)
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import (
    EMPLOYED_STATUSES,
    HierarchyGraphBuilder,
)
from service_leave_management.models import LeaveRequest

HR = 'hr'

#: Statuses that mean the person has left. Kept beside `EMPLOYED_STATUSES`,
#: which the hierarchy module already defines, rather than restated as a literal.
DEPARTED_STATUSES = ('Resigned', 'Terminated', 'Retired')

#: Dimensions a breakdown may group by, mapped to the ORM path and the label
#: field. A `?by=` value outside this dict is a 400, not a silent default --
#: silently grouping by something else produces a chart that answers a different
#: question than its title.
BREAKDOWNS = {
    'department': ('employee_department', 'employee_department__name'),
    'location': ('employee_working_location', 'employee_working_location__name'),
    'designation': ('employee_designation', 'employee_designation__title'),
    'status': ('employee_status', 'employee_status'),
}

#: Dimensions that are not a column on `EmployeeBasicInformation` and so cannot
#: be grouped by the ORM. Two are derived from a date and one lives on another
#: table; all three are bucketed in Python by `_derived_breakdown`.
#:
#: They are kept in a separate dict rather than given a fake ORM path in
#: `BREAKDOWNS`, because `?by=` is validated against the union of both and the
#: build then branches on which dict the name came from -- a single dict would
#: need a sentinel value meaning "not really a path", which is how the two kinds
#: end up confused.
DERIVED_BREAKDOWNS = ('gender', 'age_band', 'tenure_band')

#: (upper bound in years, label). The last entry is open-ended.
AGE_BANDS = ((25, 'Under 25'), (35, '25-34'), (45, '35-44'), (55, '45-54'), (None, '55+'))

#: (upper bound in years, label). Tenure bands are finer at the bottom because
#: that is where attrition actually happens -- lumping everyone under two years
#: together hides the first-year leavers a retention question is asking about.
TENURE_BANDS = (
    (1, 'Under 1 year'), (2, '1-2 years'), (5, '2-4 years'),
    (10, '5-9 years'), (None, '10+ years'),
)


class HRProvider(AnalyticsProvider):
    """Everything on the HR Analytics tab."""

    tab = HR
    requires = ((F.HR_DASHBOARD, F.VIEW),)

    def employees(self, active_only=True):
        return self.scope.employees(active_only=active_only)


def _label(value, fallback='Unassigned'):
    """
    A group with no value is a real group, not a missing one.

    `location__in=[...]` never matches NULL, so the endpoint this replaces
    dropped every employee with no working location out of its rankings without
    saying so -- the totals stopped adding up and nobody could see why.
    """
    return value if value else fallback


def _completed_years(start, as_of):
    """
    Whole years between two dates, without pulling in a date library.

    `(as_of - start).days / 365.25` is wrong at the boundary often enough to
    matter here: somebody who joined exactly a year ago belongs in "1-2 years",
    and the float form puts a leap year's worth of them in "Under 1 year".
    """
    if start is None or as_of is None:
        return None
    years = as_of.year - start.year
    if (as_of.month, as_of.day) < (start.month, start.day):
        years -= 1
    return years


def _band_label(years, bands):
    """The first band whose upper bound the value falls under; the last is open."""
    if years is None or years < 0:
        return None
    for upper, label in bands:
        if upper is None or years < upper:
            return label
    return bands[-1][1]


@register
class WorkforceSummaryProvider(HRProvider):
    """Headcount, movement and composition for the scoped population."""

    key = 'hr.workforce_summary'
    widget = 'hr.workforce_summary'
    cache_ttl = TTL_HISTORICAL
    cache_domains = ('employee',)

    def build(self):
        everyone = self.employees(active_only=False)

        by_status = {
            _label(row['employee_status'], 'Unknown'): row['total']
            for row in everyone.values('employee_status').annotate(total=Count('employee_id'))
        }
        employed = sum(by_status.get(status, 0) for status in EMPLOYED_STATUSES)
        departed = sum(by_status.get(status, 0) for status in DEPARTED_STATUSES)

        start, end = self.context.date_from, self.context.date_to
        joiners = everyone.filter(
            employee_joining_date__gte=start, employee_joining_date__lte=end,
        ).count()

        # Any of the three departure dates falling in the window. They are
        # separate nullable fields -- there is no single "left on" column -- so
        # a leaver count that reads only one of them under-reports.
        leavers = everyone.filter(
            Q(employee_termination_date__gte=start, employee_termination_date__lte=end)
            | Q(employee_resigned_date__gte=start, employee_resigned_date__lte=end)
            | Q(employee_retired_date__gte=start, employee_retired_date__lte=end)
        ).count()

        return {
            'period': {
                'from': start.isoformat(), 'to': end.isoformat(),
                'label': self.context.period_label(),
            },
            'headcount': {
                'employed': employed,
                'departed': departed,
                'total_on_file': sum(by_status.values()),
                'by_status': by_status,
            },
            'movement': {
                'joiners': joiners,
                'leavers': leavers,
                'net': joiners - leavers,
                # Not a "turnover rate": that needs an average headcount over the
                # period, and the model keeps no headcount history to average.
                'basis': 'Counts of joining and departure dates inside the period.',
            },
        }


@register
class WorkforceBreakdownProvider(HRProvider):
    """
    Headcount split by one dimension.

    Seven dimensions, served two different ways. Four are columns on
    `EmployeeBasicInformation` and are grouped by the database. Three --
    `gender`, `age_band`, `tenure_band` -- are not: gender and date of birth live
    on `EmployeePersonalInformation`, and both bands are derived from a date
    rather than stored. Those are counted in Python from a single extra query.

    Whichever path runs, the rows sum to headcount. An employee with no personal
    record is counted as `Unknown` rather than dropped, for the reason `_label`
    exists: a ranking whose bars do not add up to the total on the tile beside it
    is a ranking nobody can act on.
    """

    key = 'hr.workforce_breakdown'
    widget = 'hr.workforce_breakdown'
    cache_ttl = TTL_HISTORICAL
    cache_domains = ('employee',)

    def dimension(self):
        return param_utils.get_str(
            self.context.request.query_params, 'by',
            default='department', choices=tuple(BREAKDOWNS) + DERIVED_BREAKDOWNS,
        )

    def cache_extra(self):
        # `as_of` as well as the dimension, because the age and tenure bands are
        # computed against it and it is NOT part of the standard cache key. The
        # column dimensions ignore it; paying one extra key segment for them is
        # cheaper than a rule about which dimensions may share an entry.
        as_of = self.context.as_of
        return f'{self.dimension()}|{as_of.isoformat() if as_of else "na"}'

    def build(self):
        by = self.dimension()
        counts = (
            self._derived_counts(by) if by in DERIVED_BREAKDOWNS
            else self._column_counts(by)
        )

        rows = sorted(
            ({'key': key, 'value': value} for key, value in counts.items()),
            key=lambda row: -row['value'],
        )
        return {
            'by': by,
            'rows': rows,
            'total': sum(row['value'] for row in rows),
        }

    # ------------------------------------------------------------------

    def _column_counts(self, by):
        """Grouped by the database, for the dimensions that are columns."""
        _, label_path = BREAKDOWNS[by]
        return {
            _label(row[label_path]): row['total']
            for row in self.employees()
            .values(label_path)
            .annotate(total=Count('employee_id'))
        }

    def _derived_counts(self, by):
        """
        Counted in Python, for the dimensions no column holds.

        `tenure_band` needs only the joining date, which is on the employee row
        already, so it costs no extra query. `gender` and `age_band` need one
        query against `EmployeePersonalInformation`, filtered by
        `employee_id__in` -- the relation on that table is a field NAMED
        `employee_id`, so `employee__in` raises `FieldError`, which is the same
        trap `DataQualityProvider` documents.
        """
        as_of = self.context.as_of or dt.date.today()

        if by == 'tenure_band':
            joined = self.employees().values_list('employee_joining_date', flat=True)
            counts = {}
            for joining_date in joined:
                label = _band_label(_completed_years(joining_date, as_of), TENURE_BANDS)
                # No joining date is a real state in this data, and "Unknown" is
                # the honest label for it -- not zero years, which would report
                # a missing field as a new hire.
                counts[label or 'Unknown'] = counts.get(label or 'Unknown', 0) + 1
            return counts

        employee_ids = set(self.employees().values_list('employee_id', flat=True))
        if not employee_ids:
            return {}

        personal = EmployeePersonalInformation.objects.filter(
            employee_id__in=employee_ids,
        ).values_list('employee_id', 'employee_gender', 'employee_date_of_birth')

        counts = {}
        seen = set()
        for employee_id, gender, date_of_birth in personal:
            seen.add(employee_id)
            if by == 'gender':
                # The column is free text with choices, stored lowercase by the
                # model default; title-cased here so the chart does not read as
                # a database dump.
                label = _label(str(gender).strip().title() if gender else None, 'Unknown')
            else:
                label = _band_label(_completed_years(date_of_birth, as_of), AGE_BANDS) or 'Unknown'
            counts[label] = counts.get(label, 0) + 1

        missing = len(employee_ids - seen)
        if missing:
            counts['Unknown'] = counts.get('Unknown', 0) + missing
        return counts


@register
class HeadcountSeriesProvider(HRProvider):
    """
    Headcount, joiners and leavers over time.

    ## Why this is reconstructed rather than read

    `employee_status` is a CURRENT-STATE column. There is no headcount history
    table anywhere in this schema, so the only way to answer "how many people did
    we have in January" is to rebuild it from the dates each employee carries:
    they were here if they had joined by then and had not yet left.

    ## Movement and headcount are counted over different populations, on purpose

    **Joiners and leavers** use exactly the predicates `WorkforceSummaryProvider`
    uses -- over everybody on file, with no status test, and matching a leaver on
    ANY of the three departure dates rather than the earliest. So the columns on
    this chart sum to the numbers on the tiles above it. They have to: two
    figures answering the same question with different totals is the specific
    failure this file's docstring was written about.

    **The headcount line** cannot be counted that way, because it needs a moment
    to add and remove each person at, and two populations have none:

      * somebody not currently employed who carries none of the three departure
        dates -- there is no moment to remove them at, so including them would
        show them employed forever. Here that is 52 people, nearly all
        `Inactive`, a status that is in neither the employed nor the departed
        list; leaving them in put the last point four above the headcount tile.
      * somebody with no joining date -- there is no moment to add them at.

    Both are excluded from the line and counted on `basis.unplaceable`.

    A third contradiction is reported but not resolved: an employee whose status
    says they are employed while carrying a departure date in the past. Dates win
    on the line, because the line is a function of time and a status column is
    not -- but the count is named on `basis.employed_with_a_departure_date` so
    the residual gap against the tile has something to point at rather than
    looking like an arithmetic error.
    """

    key = 'hr.headcount_series'
    widget = 'hr.headcount_series'
    cache_ttl = TTL_SERIES
    cache_domains = ('employee',)

    #: The same guard `AttendanceSeriesProvider` carries, for the same reason:
    #: each bucket is an independent pass, so an unbounded range would let one
    #: request walk years of days.
    MAX_BUCKETS = 60

    def build(self):
        buckets = list(periods.iter_buckets(
            self.context.date_from, self.context.date_to, self.context.granularity,
        ))
        if len(buckets) > self.MAX_BUCKETS:
            raise BadParameter(
                f'That range needs {len(buckets)} points at this granularity. '
                f'Choose a coarser granularity or a shorter range.'
            )

        # One query. `active_only=False` because a series about departures
        # cannot be built from a population departures have been filtered out of.
        people = list(
            self.employees(active_only=False).values_list(
                'employee_joining_date',
                'employee_termination_date',
                'employee_resigned_date',
                'employee_retired_date',
                'employee_status',
            )
        )

        # `movement` is everybody, matching the summary tile. `placeable` is the
        # subset the line can be drawn from. The two lists are built in one pass
        # rather than by filtering twice, so it is visible here that they differ
        # and why.
        movement, placeable = [], []
        gone_without_a_date = undated_joiners = employed_with_a_departure = 0

        for joining, terminated, resigned, retired, status in people:
            departures = [date for date in (terminated, resigned, retired) if date]
            movement.append((joining, departures))

            if departures and status in EMPLOYED_STATUSES:
                employed_with_a_departure += 1
            # Tested against EMPLOYED_STATUSES rather than DEPARTED_STATUSES,
            # because those two do not partition the column: `Inactive` is in
            # neither, and a rule written the other way round leaves every one of
            # those people counted as present for the whole series.
            if not departures and status not in EMPLOYED_STATUSES:
                gone_without_a_date += 1
                continue
            if joining is None:
                undated_joiners += 1
                continue
            placeable.append((joining, min(departures) if departures else None))

        points = []
        for start, end in buckets:
            # A stock measured at the CLOSE of the bucket, so somebody who left
            # during it is already gone from it. That is what makes
            # `headcount(n) - headcount(n-1)` equal `net(n)`: counting a leaver
            # as still present on their last day would report a departure in one
            # bucket and remove them in the next, and the line would stop
            # agreeing with the columns drawn against it.
            headcount = sum(
                1 for joining, left_on in placeable
                if joining <= end and (left_on is None or left_on > end)
            )
            joiners = sum(
                1 for joining, _ in movement if joining and start <= joining <= end
            )
            leavers = sum(
                1 for _, departures in movement
                if any(start <= date <= end for date in departures)
            )
            points.append({
                'bucket': periods.bucket_label(start, self.context.granularity),
                'from': start.isoformat(),
                'to': end.isoformat(),
                'headcount': headcount,
                'joiners': joiners,
                'leavers': leavers,
                'net': joiners - leavers,
            })

        return {
            'granularity': self.context.granularity,
            'points': points,
            'basis': {
                'method': 'Movement is counted over everybody on file, the same '
                          'way the headcount tile counts it. The headcount line '
                          'is rebuilt from joining and departure dates, because '
                          'nothing in this schema records a headcount history.',
                'population': len(movement),
                'placed': len(placeable),
                'unplaceable': gone_without_a_date + undated_joiners,
                'gone_without_a_date': gone_without_a_date,
                'joined_without_a_date': undated_joiners,
                'employed_with_a_departure_date': employed_with_a_departure,
            },
        }


@register
class AttendanceSummaryProvider(HRProvider):
    """
    Attendance health for the scoped population.

    The rate is `sum(credited days) / sum(working days)` across the population,
    not the mean of everybody's percentages, and the denominator counts days
    that were genuinely owed. The endpoint this replaces divided attendance
    *record counts* by *headcount*, which is not a rate of anything: a month of
    records over a single day's headcount routinely exceeded 100%, and the
    employee dashboard beside it clamped the overflow to 100 rather than fixing
    the formula.
    """

    key = 'hr.attendance_summary'
    widget = 'hr.attendance_summary'
    cache_ttl = TTL_TODAY
    cache_domains = ('attendance', 'employee', 'holiday')

    def build(self):
        employees = list(self.employees().select_related(
            'employee_company', 'employee_working_location',
        ))
        windows = build_windows(
            employees, self.context.date_from, self.context.date_to,
            as_of=self.context.as_of,
        )
        totals = aggregate(windows.values())

        return {
            'period': {
                'from': self.context.date_from.isoformat(),
                'to': self.context.date_to.isoformat(),
                'label': self.context.period_label(),
            },
            'totals': totals,
            'data_quality': {
                # Surfaced, never folded into the rate. Both are gaps in what was
                # recorded, and a percentage that quietly absorbs them reports a
                # data-entry problem as a performance one.
                'employees_without_schedule': sum(
                    1 for window in windows.values()
                    if window.working_days == 0 and window.unscheduled_days > 0
                ),
                'unscheduled_days': totals['unscheduled_days'],
                'unrecorded_days': totals['unrecorded_days'],
                'coverage': totals['coverage'],
                # Below this, the rate says more about the attendance sync than
                # about the workforce, and the UI labels it as unreliable rather
                # than printing it as a finding.
                'coverage_is_low': (
                    totals['coverage'] is not None and totals['coverage'] < 80
                ),
            },
        }


@register
class AttendanceSeriesProvider(HRProvider):
    """Attendance over time, bucketed by the requested granularity."""

    key = 'hr.attendance_series'
    widget = 'hr.attendance_series'
    cache_ttl = TTL_SERIES
    cache_domains = ('attendance', 'employee', 'holiday')

    #: A guard, not a preference. Each bucket is an independent aggregation, so
    #: an unbounded range would let one request walk years of days.
    MAX_BUCKETS = 60

    def build(self):
        employees = list(self.employees().select_related(
            'employee_company', 'employee_working_location',
        ))
        buckets = list(periods.iter_buckets(
            self.context.date_from, self.context.date_to, self.context.granularity,
        ))
        if len(buckets) > self.MAX_BUCKETS:
            raise BadParameter(
                f'That range needs {len(buckets)} points at this granularity. '
                f'Choose a coarser granularity or a shorter range.'
            )

        points = []
        for start, end in buckets:
            totals = aggregate(
                build_windows(employees, start, end, as_of=self.context.as_of).values()
            )
            points.append({
                'bucket': periods.bucket_label(start, self.context.granularity),
                'from': start.isoformat(),
                'to': end.isoformat(),
                'rate': totals['rate'],
                'present': totals['present'],
                'late': totals['late'],
                'absent': totals['absent'],
                'on_leave': totals['on_leave'],
                'working_days': totals['working_days'],
            })

        return {
            'granularity': self.context.granularity,
            'employees': len(employees),
            'points': points,
        }


@register
class AttendanceBreakdownProvider(HRProvider):
    """Attendance rate by department or location, worst first."""

    key = 'hr.attendance_breakdown'
    widget = 'hr.attendance_breakdown'
    cache_ttl = TTL_SERIES
    cache_domains = ('attendance', 'employee', 'holiday')

    def dimension(self):
        return param_utils.get_str(
            self.context.request.query_params, 'by',
            default='department', choices=('department', 'location'),
        )

    def cache_extra(self):
        return self.dimension()

    def build(self):
        by = self.dimension()
        attribute = ('employee_department' if by == 'department'
                     else 'employee_working_location')

        employees = list(self.employees().select_related(
            'employee_company', 'employee_working_location', 'employee_department',
        ))
        windows = build_windows(
            employees, self.context.date_from, self.context.date_to,
            as_of=self.context.as_of,
        )

        grouped = {}
        for employee in employees:
            related = getattr(employee, attribute, None)
            name = _label(getattr(related, 'name', None))
            grouped.setdefault(name, []).append(windows[employee.pk])

        rows = []
        for name, group in grouped.items():
            totals = aggregate(group)
            rows.append({
                'key': name,
                'employees': totals['employees'],
                'rate': totals['rate'],
                'rate_display': totals['rate_display'],
                'absent': totals['absent'],
                'unrecorded_days': totals['unrecorded_days'],
            })

        # Worst first, and groups with no owed days last rather than sorted as
        # if they were zero -- `None` means "no rate", not "the worst rate".
        rows.sort(key=lambda row: (row['rate'] is None, row['rate'] or 0))
        return {'by': by, 'rows': rows}


@register
class LeaveSummaryProvider(HRProvider):
    """Who is off, who is waiting, and what is coming."""

    key = 'hr.leave_summary'
    widget = 'hr.leave_summary'
    cache_ttl = TTL_TODAY
    cache_domains = ('leave', 'employee')

    def build(self):
        as_of = self.context.as_of or dt.date.today()
        requests = self.scope.by_employee(LeaveRequest.objects.all())

        # OVERLAP, not containment. The endpoint this replaces asked for leave
        # whose start AND end both fell inside the period, so anybody already
        # away when the window opened -- which is most people on long leave --
        # was reported as being at work.
        on_leave_now = requests.filter(
            status='Approved',
            leave_start_date__lte=as_of,
            leave_end_date__gte=as_of,
        ).select_related('employee', 'employee__employee_department', 'leave_policy')

        upcoming = requests.filter(
            status='Approved',
            leave_start_date__gt=as_of,
            leave_start_date__lte=as_of + dt.timedelta(days=7),
        ).count()

        pending = requests.filter(status='Pending').count()

        by_type, by_department = {}, {}
        people = []
        for leave in on_leave_now:
            leave_type = _label(
                getattr(leave.leave_policy, 'leave_type', None), 'Unspecified',
            )
            department = _label(
                getattr(leave.employee.employee_department, 'name', None),
            )
            by_type[leave_type] = by_type.get(leave_type, 0) + 1
            by_department[department] = by_department.get(department, 0) + 1
            people.append({
                'employee_id': leave.employee.employee_id,
                'name': leave.employee.employee_full_name(),
                'department': department,
                'leave_type': leave_type,
                'from': leave.leave_start_date.isoformat(),
                'to': leave.leave_end_date.isoformat(),
                'returns_on': (leave.leave_end_date + dt.timedelta(days=1)).isoformat(),
            })

        people.sort(key=lambda row: row['to'])
        return {
            'as_of': as_of.isoformat(),
            'on_leave_today': len(people),
            'pending_requests': pending,
            'starting_within_7_days': upcoming,
            'by_type': by_type,
            'by_department': by_department,
            'people': people,
        }


@register
class DataQualityProvider(HRProvider):
    """
    The records that will cause a problem later.

    Everything here is derived from presence, because there is no
    `is_complete` field anywhere in the employee model -- what exists is a set
    of one-to-one detail tables that may or may not have a row. Bank details are
    deliberately NOT counted as a profile defect: they are optional at model
    level, and flagging them as incomplete would put most of the workforce on a
    list that means nothing. They are reported separately as a payroll blocker,
    which is what they actually are.
    """

    key = 'hr.data_quality'
    widget = 'hr.data_quality'
    cache_ttl = TTL_HISTORICAL
    cache_domains = ('employee', 'hierarchy')

    PROFILE_PARTS = (
        ('personal', EmployeePersonalInformation),
        ('contact', EmployeeContactInformation),
        ('emergency_contact', EmployeeEmergencyContactInformation),
        ('education', EmployeeEducationalInformation),
        ('nationality', EmployeeNationalityInformation),
    )

    def build(self):
        employees = self.employees()
        employee_ids = set(employees.values_list('employee_id', flat=True))
        total = len(employee_ids)

        missing = {}
        for name, model in self.PROFILE_PARTS:
            # The relation on every one of these tables is named `employee_id`,
            # not `employee` -- it is a OneToOne/FK whose field name happens to
            # look like a column. `employee__in` raises FieldError.
            present = set(
                model.objects.filter(employee_id__in=employee_ids)
                .values_list('employee_id', flat=True)
            )
            missing[name] = len(employee_ids - present)

        scheduled = set(
            EmployeeWorkSchedule.objects
            .filter(employee__in=employee_ids, workshift__isnull=False)
            .values_list('employee_id', flat=True)
        )

        issues = [
            {'key': 'no_work_schedule',
             'label': 'No work schedule',
             'count': len(employee_ids - scheduled),
             'why': 'Attendance cannot be scored: these people have no owed days.',
             'action': '/employees/employee-work-schedule'},
            {'key': 'no_working_location',
             'label': 'No working location',
             'count': employees.filter(employee_working_location__isnull=True).count(),
             'why': 'Location-scoped reports and holiday rules cannot place them.',
             'action': '/employees'},
            {'key': 'no_department',
             'label': 'No department',
             'count': employees.filter(employee_department__isnull=True).count(),
             'why': 'They fall into "Unassigned" in every departmental breakdown.',
             'action': '/employees'},
        ]
        issues.extend(
            {'key': f'missing_{name}',
             'label': f'Missing {name.replace("_", " ")} details',
             'count': count,
             'why': 'Profile section has no record.',
             'action': '/employees'}
            for name, count in missing.items() if count
        )
        issues.sort(key=lambda row: -row['count'])

        return {
            'population': total,
            'issues': [issue for issue in issues if issue['count']],
            'integrity': self._integrity(),
        }

    def _integrity(self):
        """
        Reporting-line faults, restricted to people the caller can see.

        Cycles come from `HierarchyGraphBuilder.find_cycles()`, the hierarchy
        module's own detector, rather than from anything reimplemented here. It
        answers for the whole database, so its result is intersected with the
        visible population -- a cycle in a company the caller cannot see is not
        their problem and its existence is not theirs to learn.

        A cycle matters because it is what makes a naive subordinate walk run
        forever, which is exactly what the dashboard's own hierarchy endpoint
        did until the workspace replaced it.
        """
        from employee.models import EmployeeReportingHierarchy

        visible = set(self.scope.visible_employee_ids())
        if not visible:
            return {'checked': False, 'reason': 'No employees in scope.'}

        cycles = [
            cycle for cycle in HierarchyGraphBuilder.find_cycles()
            if visible.intersection(cycle)
        ]

        with_lines = set(
            EmployeeReportingHierarchy.objects
            .filter(is_active=True, employee__in=visible)
            .values_list('employee_id', flat=True)
        )

        return {
            'checked': True,
            'cycles': len(cycles),
            # Not "orphans": an employee with no reporting line is a gap in the
            # data, and calling it an orphan implies the model has a tree it does
            # not. Approvals that walk the line stop dead at these people.
            'without_reporting_line': len(visible - with_lines),
        }


@register
class HierarchyBoardProvider(HRProvider):
    """
    Company-wide and department-wise reporting structure.

    Delegates to `HierarchyGraphBuilder.build_scope_graph`, the employee
    module's own engine. The scope arguments are taken from the caller's
    validated context, never from raw query parameters: `AnalyticsContext.build`
    has already rejected a company or location outside the caller's grant with a
    403, so there is no id here that has not been checked.
    """

    key = 'hr.hierarchy'
    widget = 'hr.hierarchy'
    cache_ttl = TTL_HISTORICAL
    cache_domains = ('employee', 'hierarchy')

    def department_id(self):
        return param_utils.get_int(self.context.request.query_params, 'department')

    def cache_extra(self):
        return str(self.department_id() or '')

    def build(self):
        company_ids = self.context.scoped_company_ids
        if not company_ids:
            return {'nodes': [], 'edges': [], 'stats': {},
                    'scope': {'kind': 'none', 'reason': 'No company in scope.'}}

        # One company at a time: reporting lines do not cross companies, and a
        # merged graph of several would draw a structure that does not exist.
        company_id = self.context.company_id or sorted(company_ids)[0]
        department_id = self.department_id()

        graph = HierarchyGraphBuilder().build_scope_graph(
            company_id=company_id,
            department_id=department_id,
            location_id=self.context.location_id,
        )
        # Merged, not replaced: `build_scope_graph` puts its own `scope` on the
        # payload and the renderer reads it.
        graph['scope'] = {
            **(graph.get('scope') or {}),
            'kind': 'department' if department_id else 'company',
            'company': company_id,
            'department': department_id,
            'location': self.context.location_id,
            'selectable_companies': sorted(company_ids),
        }
        return graph
