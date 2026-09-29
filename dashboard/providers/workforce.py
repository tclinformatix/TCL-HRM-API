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
import logging

from django.db.models import Count, Q

from attendance.models import AttendanceRecord, AttendanceStatus
from dashboard.core import features as F
from dashboard.core import params as param_utils
from dashboard.core import periods
from attendance import metrics
from dashboard.core.attendance_math import aggregate, aggregate_weekdays, build_windows
from dashboard.core.cache import TTL_HISTORICAL, TTL_SERIES, TTL_TODAY
from dashboard.core.errors import BadParameter
from dashboard.core.provider import AIMetric, AIParam, AnalyticsProvider, register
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
from service_leave_management.models import LeaveRequest, LeaveRequestApproval
from service_payroll.models import EmployeeSalaryStructure

logger = logging.getLogger(__name__)

HR = 'hr'

#: Where a leave request opens, if the leave workflow cannot be loaded.
#:
#: The approval descriptor is the source of truth and `_leave_deep_link` reads
#: it; this is the fallback for the one case where the import fails. Kept
#: character-identical to the descriptor's own template on purpose -- a
#: divergent fallback is a link that 404s only on the path nobody tests.
LEAVE_DEEP_LINK = '/leave-management/employee-leave-management/{parent_pk}'


def _leave_workflow():
    """
    The registered `leave_request` approval workflow, or `None`.

    Imported lazily. `dashboard.approvals` pulls in six modules' models at import
    time and this module is loaded while the provider registry is being built --
    importing it at the top would tie provider registration to model loading
    order for no gain.
    """
    try:
        from dashboard.approvals.registry import get as get_workflow
    except Exception:  # pragma: no cover - an import failure, not a code path
        logger.exception('The leave approval workflow could not be loaded')
        return None
    return get_workflow('leave_request')


def _leave_deep_link(record_id):
    workflow = _leave_workflow()
    template = getattr(workflow, 'deep_link', None) or LEAVE_DEEP_LINK
    return template.format(parent_pk=record_id)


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

#: How many names a "who" list on a summary payload carries.
#:
#: A cap rather than the whole set, on every list that answers "which people".
#: These payloads are read by a modal, not exported from one -- the reports
#: behind `WidgetExports` are where a complete roster comes from -- and an
#: uncapped list turns a cached summary into an unbounded response the moment a
#: company restructures. Each list ships a `*_truncated` count beside it so the
#: reader is told the sample is a sample.
PEOPLE_SAMPLE = 25

#: How many people the attendance watchlist names. Twelve fits a card without a
#: scrollbar and is about as many conversations as anyone starts in a week.
WATCHLIST_SIZE = 12

#: Fewest owed days before somebody may appear on the watchlist. Below this the
#: rate is an anecdote: one absence against a single owed day is 0%, and it would
#: top the list every time somebody joined mid-period.
MIN_OWED_DAYS = 3

#: How badly a data-quality gap bites, which is not the same as how many people
#: it affects. 338 employees with no emergency contact is a big number and
#: nothing stops working; three with no salary structure is a small number and
#: three people do not get paid. Ranking that list by count alone -- which is
#: what it did -- buries the second under the first every time, which is why the
#: severity travels with each check rather than being inferred in the browser.
BLOCKER = 'blocker'
RISK = 'risk'
GAP = 'gap'

#: (key, heading, what it means) in the order they should be worked through.
SEVERITIES = (
    (BLOCKER, 'Stops payroll or attendance',
     'Something will not run at all for these people.'),
    (RISK, 'Makes the numbers wrong',
     'They are counted, but placed wrongly in every breakdown.'),
    (GAP, 'Incomplete records',
     'Nothing breaks today; the record is not finished.'),
)

SEVERITY_ORDER = {key: index for index, (key, _, _) in enumerate(SEVERITIES)}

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

    ai_summary = 'Headcount, movement (joiners/leavers) and composition for a period.'
    ai_metrics = (
        AIMetric(name='employed', unit='people'),
        AIMetric(name='departed', unit='people'),
        AIMetric(name='joiners', unit='people'),
        AIMetric(name='leavers', unit='people'),
        AIMetric(name='net', unit='people'),
    )

    def build(self):
        everyone = self.employees(active_only=False)

        by_status = {
            _label(row['employee_status'], 'Unknown'): row['total']
            for row in everyone.values('employee_status').annotate(total=Count('employee_id'))
        }
        employed = sum(by_status.get(status, 0) for status in EMPLOYED_STATUSES)
        departed = sum(by_status.get(status, 0) for status in DEPARTED_STATUSES)

        start, end = self.context.date_from, self.context.date_to
        joined = everyone.filter(
            employee_joining_date__gte=start, employee_joining_date__lte=end,
        )

        # Any of the three departure dates falling in the window. They are
        # separate nullable fields -- there is no single "left on" column -- so
        # a leaver count that reads only one of them under-reports.
        left = everyone.filter(
            Q(employee_termination_date__gte=start, employee_termination_date__lte=end)
            | Q(employee_resigned_date__gte=start, employee_resigned_date__lte=end)
            | Q(employee_retired_date__gte=start, employee_retired_date__lte=end)
        )
        joiners = joined.count()
        leavers = left.count()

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
                # WHO, not only how many. A joiner count tells an HR lead the size
                # of this month's intake; the NAMES are what they act on -- an
                # onboarding checklist, a work schedule, a payroll record. The two
                # counts above are computed over the whole queryset and stay
                # authoritative; these lists are capped, and `*_truncated` says
                # when the cap bit rather than letting a reader take the sample
                # for the set.
                'joiners_people': self._people(joined, PEOPLE_SAMPLE),
                'leavers_people': self._people(left, PEOPLE_SAMPLE),
                'joiners_truncated': max(joiners - PEOPLE_SAMPLE, 0),
                'leavers_truncated': max(leavers - PEOPLE_SAMPLE, 0),
                # Not a "turnover rate": that needs an average headcount over the
                # period, and the model keeps no headcount history to average.
                'basis': 'Counts of joining and departure dates inside the period.',
            },
        }

    @staticmethod
    def _people(queryset, limit):
        """A capped, display-ready slice of an employee queryset."""
        rows = queryset.select_related(
            'employee_department', 'employee_designation', 'employee_working_location',
        ).order_by('-employee_joining_date')[:limit]
        return [{
            'employee_id': person.pk,
            'name': person.employee_full_name(),
            'department': _label(getattr(person.employee_department, 'name', None)),
            'designation': _label(
                getattr(person.employee_designation, 'title', None), 'Unspecified',
            ),
            'location': _label(getattr(person.employee_working_location, 'name', None)),
            'status': person.employee_status,
            'joined_on': (
                person.employee_joining_date.isoformat()
                if person.employee_joining_date else None
            ),
            'left_on': next(
                (date.isoformat() for date in (
                    person.employee_resigned_date,
                    person.employee_termination_date,
                    person.employee_retired_date,
                ) if date), None,
            ),
        } for person in rows]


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

    ai_summary = (
        'Headcount split by one dimension -- department, location, '
        'designation, status, gender, age band or tenure band.'
    )
    ai_params = (
        AIParam(name='by', type='string',
                choices=tuple(BREAKDOWNS) + DERIVED_BREAKDOWNS, required=False),
    )
    ai_metrics = (AIMetric(name='value', unit='people'),)
    ai_list_field = 'rows'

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

    ai_summary = 'Headcount, joiners and leavers over time -- a trend, not a single figure.'
    ai_metrics = (
        AIMetric(name='headcount', unit='people'),
        AIMetric(name='joiners', unit='people'),
        AIMetric(name='leavers', unit='people'),
        AIMetric(name='net', unit='people'),
    )
    ai_list_field = 'points'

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

    # Phase 3's first AI-exposed provider -- see ai_access/views.py and
    # docs/claude-tasks/ai-request-understanding/plan.md.
    ai_summary = (
        'Attendance health for a period: the pooled rate, coverage, and the '
        'people carrying the shortfall.'
    )
    ai_metrics = (
        AIMetric(name='rate', unit='percent', definition_key='attendance_rate'),
        AIMetric(name='coverage', unit='percent',
                 definition_key='how much of the period was actually recorded, '
                                'not part of the rate itself'),
        AIMetric(name='present', unit='days'),
        AIMetric(name='absent', unit='days'),
        AIMetric(name='late', unit='days'),
        AIMetric(name='on_leave', unit='days'),
        AIMetric(name='working_days', unit='days'),
    )
    ai_list_field = 'watchlist'

    def build(self):
        employees = list(self.employees().select_related(
            'employee_company', 'employee_working_location', 'employee_department',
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
            # Both of these are derived from `windows`, which is already built.
            # No extra query, no extra endpoint, no extra permission -- they are
            # the two questions a period rate cannot answer on its own, and the
            # data to answer them was being computed and thrown away.
            'by_weekday': aggregate_weekdays(windows.values()),
            'watchlist': self._watchlist(employees, windows),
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

    @staticmethod
    def _watchlist(employees, windows):
        """
        The people carrying the shortfall, worst first.

        A department ranking says which GROUP is behind; it cannot say whether
        that is forty people slightly down or three people who have not been in
        for a fortnight. Those need different actions and the group chart cannot
        tell them apart, which is why an HR lead reading only the ranking ends up
        opening the attendance module to find out.

        Ranked by days LOST -- absences plus unrecorded owed days -- rather than
        by rate. A rate sorts a part-timer with two owed days and one absence
        (50%) above someone with twenty owed days and eight absences (60%), and
        the second person is the one to talk to. `MIN_OWED_DAYS` keeps a single
        owed day out of the list for the same reason.

        Only people with owed days appear: someone with no work schedule owes no
        attendance, and listing them here would report a configuration gap as a
        performance problem. `DataQualityProvider` counts them, which is the
        honest place for it.
        """
        rows = []
        for employee in employees:
            window = windows.get(employee.pk)
            if window is None or window.working_days < MIN_OWED_DAYS:
                continue
            lost = window.absent + window.unrecorded_days
            if not lost and not window.late:
                continue
            rows.append({
                'employee_id': employee.pk,
                'name': employee.employee_full_name(),
                'department': _label(getattr(employee.employee_department, 'name', None)),
                'location': _label(getattr(employee.employee_working_location, 'name', None)),
                'working_days': window.working_days,
                'present': window.present,
                'absent': window.absent,
                'late': window.late,
                'unrecorded_days': window.unrecorded_days,
                'days_lost': lost,
                'rate': window.rate,
                'rate_display': metrics.format_rate(window.rate),
            })

        rows.sort(key=lambda row: (
            -row['days_lost'], row['rate'] if row['rate'] is not None else 0, row['name'],
        ))
        return rows[:WATCHLIST_SIZE]


@register
class AttendanceSeriesProvider(HRProvider):
    """Attendance over time, bucketed by the requested granularity."""

    key = 'hr.attendance_series'
    widget = 'hr.attendance_series'
    cache_ttl = TTL_SERIES
    cache_domains = ('attendance', 'employee', 'holiday')

    ai_summary = (
        'Attendance over time, bucketed by day, week or month -- a trend, '
        'not a single figure.'
    )
    ai_metrics = (
        AIMetric(name='rate', unit='percent', definition_key='attendance_rate'),
        AIMetric(name='present', unit='days'),
        AIMetric(name='absent', unit='days'),
        AIMetric(name='late', unit='days'),
        AIMetric(name='on_leave', unit='days'),
        AIMetric(name='working_days', unit='days'),
    )
    ai_list_field = 'points'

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

    ai_summary = 'Attendance rate by department or location, worst first.'
    ai_params = (
        AIParam(name='by', type='string', choices=('department', 'location'),
                required=False),
    )
    ai_metrics = (
        AIMetric(name='rate', unit='percent', definition_key='attendance_rate'),
        AIMetric(name='employees', unit='people'),
        AIMetric(name='absent', unit='days'),
        AIMetric(name='unrecorded_days', unit='days'),
    )
    ai_list_field = 'rows'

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
    """
    Who is not at work today, who is waiting on a decision, and what is coming.

    ## Three lists, because "not in today" has three causes

    The version this replaces answered only the first: people on APPROVED leave
    right now. That is a third of the question an HR lead opens this panel to
    ask. Somebody who applied for leave and is waiting on an approver is also not
    coming in -- and if the approver is the person reading the panel, the reason
    they are not coming in is that nobody has decided yet. Somebody marked absent
    this morning is not coming in either, and nothing on the page said so.

    So the payload carries three lists:

      * ``people``          -- approved leave overlapping today
      * ``pending_people``  -- applied for, not yet decided, still ahead
      * ``absent_today``    -- an ``absent`` attendance record dated today

    ## Deciding from the list

    Each pending row carries the ``actions`` block of the ``leave_request``
    approval workflow -- the SAME descriptor the Approval Center reads -- when,
    and only when, the caller is personally able to act on it right now. The
    verdict comes from ``LeaveRequestApproval._can_user_act_now()``, the model's
    own rule, exactly as :mod:`dashboard.approvals` gets it; this provider
    reimplements nothing and cannot disagree with the engine that performs the
    approval. A row the caller cannot act on carries ``can_act: false`` and a
    deep link, which is the honest answer: the request exists, it is not yours
    to decide.
    """

    key = 'hr.leave_summary'
    widget = 'hr.leave_summary'
    cache_ttl = TTL_TODAY
    # `attendance` joins the list because `absent_today` reads today's records.
    # A domain missing here is a panel still showing somebody as absent after
    # their attendance has been corrected.
    cache_domains = ('leave', 'employee', 'attendance')

    ai_summary = (
        'Who is not at work today: on approved leave, waiting on a pending '
        'request, or absent with nothing on file.'
    )
    ai_metrics = (
        AIMetric(name='on_leave_today', unit='people'),
        AIMetric(name='pending_requests', unit='people'),
        AIMetric(name='absent_today_count', unit='people'),
    )

    @classmethod
    def ai_strip(cls, data):
        """`pending_people` carries `can_act`/`approval_id`/`actions` for the
        Approval Center's own write flow (see `_decisions_for`) -- none of it
        belongs in a read-only AI tool's output. Copied rather than mutated
        in place: this is only ever called from `ai_access`, but a payload
        that silently lost a field for the dashboard's own client because it
        shared a reference with this method would be a much worse bug to
        chase than the one this method exists to prevent.
        """
        stripped = dict(data)
        stripped['pending_people'] = [
            {k: v for k, v in row.items()
             if k not in ('can_act', 'approval_id', 'actions')}
            for row in data.get('pending_people') or []
        ]
        return stripped

    #: How far ahead a pending application is still "coming up". Beyond this it
    #: is a plan rather than a staffing fact, and it belongs in the leave module
    #: rather than on a panel about today.
    PENDING_HORIZON_DAYS = 30

    def build(self):
        as_of = self.context.as_of or dt.date.today()
        # STILL EMPLOYED, on every list below.
        #
        # `ScopeFilter.by_employee` applies company and location and deliberately
        # says nothing about employment status -- that is right for an approval
        # queue, where a resigned employee's pending request still has to be
        # decided. It is wrong here. "Who is not in today" is a staffing question
        # about the people who were expected in, and a leave record or an
        # attendance row belonging to somebody who resigned last year is neither
        # news nor actionable: the panel was listing retired directors under
        # "Absent" every morning.
        #
        # `EMPLOYED_STATUSES` is the org chart's own set -- Active and On Leave --
        # so Inactive, Resigned, Terminated and Retired all drop out, and this
        # panel counts the same population `self.employees()` does everywhere
        # else on the page.
        employed = {'employee__employee_status__in': EMPLOYED_STATUSES}
        requests = self.scope.by_employee(LeaveRequest.objects.all()).filter(**employed)
        related = (
            'employee', 'employee__employee_department',
            'employee__employee_designation', 'leave_policy',
        )

        # OVERLAP, not containment. The endpoint this replaces asked for leave
        # whose start AND end both fell inside the period, so anybody already
        # away when the window opened -- which is most people on long leave --
        # was reported as being at work.
        on_leave_now = requests.filter(
            status='Approved',
            leave_start_date__lte=as_of,
            leave_end_date__gte=as_of,
        ).select_related(*related)

        upcoming = requests.filter(
            status='Approved',
            leave_start_date__gt=as_of,
            leave_start_date__lte=as_of + dt.timedelta(days=7),
        ).count()

        pending_all = requests.filter(status='Pending')
        pending = pending_all.count()

        # Still ahead of us, and near enough to matter. A pending request whose
        # dates have already passed is a records problem for the leave module,
        # not a staffing fact for today.
        pending_open = list(
            pending_all
            .filter(
                leave_end_date__gte=as_of,
                leave_start_date__lte=as_of + dt.timedelta(days=self.PENDING_HORIZON_DAYS),
            )
            .select_related(*related)
            .order_by('leave_start_date')[:PEOPLE_SAMPLE]
        )

        by_type, by_department = {}, {}
        people = []
        for leave in on_leave_now:
            row = self._leave_row(leave, as_of)
            by_type[row['leave_type']] = by_type.get(row['leave_type'], 0) + 1
            by_department[row['department']] = by_department.get(row['department'], 0) + 1
            row['returns_on'] = (leave.leave_end_date + dt.timedelta(days=1)).isoformat()
            people.append(row)

        people.sort(key=lambda row: row['to'])

        decisions = self._decisions_for(pending_open)
        pending_people = []
        for leave in pending_open:
            row = self._leave_row(leave, as_of)
            row['applied_on'] = (
                leave.created_at.date().isoformat() if leave.created_at else None
            )
            row['starts_in_days'] = (leave.leave_start_date - as_of).days
            row['is_out_today'] = leave.leave_start_date <= as_of <= leave.leave_end_date
            row.update(decisions.get(leave.pk) or {'can_act': False, 'actions': {}})
            pending_people.append(row)

        absent_today = self._absent_today(as_of)

        return {
            'as_of': as_of.isoformat(),
            'on_leave_today': len(people),
            'pending_requests': pending,
            'starting_within_7_days': upcoming,
            'by_type': by_type,
            'by_department': by_department,
            'people': people,
            # Everything below is what "who is not in today" actually needs, and
            # none of it existed: the panel showed approved leave and called that
            # the answer.
            'pending_people': pending_people,
            'pending_actionable': sum(1 for row in pending_people if row['can_act']),
            'pending_showing': len(pending_people),
            'absent_today': absent_today,
            'absent_today_count': len(absent_today),
            'out_today': (
                len(people)
                + len(absent_today)
                + sum(1 for row in pending_people if row['is_out_today'])
            ),
        }

    # ------------------------------------------------------------------

    @staticmethod
    def _leave_row(leave, as_of):
        """The fields all three lists share, so three lists cannot drift apart."""
        employee = leave.employee
        return {
            'record_id': leave.pk,
            'employee_id': employee.employee_id,
            'name': employee.employee_full_name(),
            'department': _label(getattr(employee.employee_department, 'name', None)),
            'designation': _label(
                getattr(employee.employee_designation, 'title', None), 'Unspecified',
            ),
            'leave_type': _label(
                getattr(leave.leave_policy, 'leave_type', None), 'Unspecified',
            ),
            'status': leave.status,
            'from': leave.leave_start_date.isoformat(),
            'to': leave.leave_end_date.isoformat(),
            'days': leave.leave_days,
            # Truncated rather than omitted: a one-line reason is what turns a
            # row into a decision, and the full text is one click away.
            'reason': (leave.leave_reason or '')[:180],
            'deep_link': _leave_deep_link(leave.pk),
        }

    def _decisions_for(self, leaves):
        """
        ``{leave_request_pk: {can_act, approval_id, actions}}`` for the caller.

        One query for the whole list, and only over approval rows that NAME the
        caller -- the same cheap prefilter :class:`ApprovalCenterService` applies
        before it asks the model anything. ``_can_user_act_now()`` is then the
        model's own verdict, per row, so a change to the leave policy rules is
        reflected here without this file being touched.
        """
        employee = self.context.employee
        if employee is None or not leaves:
            return {}

        workflow = _leave_workflow()
        if workflow is None:
            return {}

        rows = (
            LeaveRequestApproval.objects
            .filter(leave_request__in=[leave.pk for leave in leaves], status='Pending')
            .filter(
                Q(signatory_employee=employee)
                | Q(line_manager=employee)
                | Q(department_lead=employee)
            )
            .select_related('leave_request')
            .distinct()
        )

        decisions = {}
        for row in rows:
            request = row.leave_request
            # A requester never approves their own request. Applied here for the
            # same reason `WorkflowDescriptor.exclude_self_requests` applies it
            # there: only some of the legacy models enforce it themselves.
            if request.employee_id == employee.pk or request.pk in decisions:
                continue
            try:
                actionable = bool(row._can_user_act_now())
            except Exception:
                # One malformed legacy row must not empty the whole panel.
                logger.exception('Leave approval gate failed for approval %s', row.pk)
                continue
            if not actionable:
                continue
            decisions[request.pk] = {
                'can_act': True,
                'approval_id': row.pk,
                # The OWNING MODULE's endpoints, named rather than reimplemented,
                # in the shape `utils/approvalActions` already normalises.
                'actions': workflow.actions.serialize(
                    approval_pk=row.pk, parent_pk=request.pk,
                ),
            }
        return decisions

    def _absent_today(self, as_of):
        """
        Recorded absences dated today, scoped like everything else here.

        One indexed lookup. Deliberately ABSENT only: an owed day with no record
        at all is a sync gap, and `hr.data_quality` already counts those.
        Reporting a gap as an absence is how the dashboard this replaces turned
        an unsynced morning into a hundred no-shows.

        Employed people only, for the reason given in `build`: an attendance row
        dated today against somebody who has left is a records artefact, not a
        person who failed to come in.
        """
        records = self.scope.by_employee(
            AttendanceRecord.objects.filter(
                date=as_of, status=AttendanceStatus.ABSENT,
                employee__employee_status__in=EMPLOYED_STATUSES,
            )
        ).select_related(
            'employee', 'employee__employee_department',
            'employee__employee_designation',
        ).order_by('employee__employee_first_name')[:PEOPLE_SAMPLE]

        return [{
            'employee_id': record.employee.employee_id,
            'name': record.employee.employee_full_name(),
            'department': _label(
                getattr(record.employee.employee_department, 'name', None),
            ),
            'designation': _label(
                getattr(record.employee.employee_designation, 'title', None),
                'Unspecified',
            ),
            'date': as_of.isoformat(),
            # Not a bare path, and not the wrong one it was: the register lives
            # at `record-attendance` (the sidebar calls it "Attendance Records",
            # which is where `/attendance/attendance-records` came from and why
            # it 404'd), and it reads `status` and `date` from its own query
            # string -- so the link opens on today's absences rather than on an
            # unfiltered register the reader has to narrow again by hand.
            'deep_link': (
                f'/attendance/record-attendance'
                f'?status={AttendanceStatus.ABSENT.value}&date={as_of.isoformat()}'
            ),
        } for record in records]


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
    # `payroll` joins the list for the salary-structure check: assigning somebody
    # a structure must clear them off this list, and a domain missing here is a
    # panel still asking for a gap that has been filled.
    cache_domains = ('employee', 'hierarchy', 'payroll')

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
        # An assignment that has been ended is not an assignment. `is_active` is
        # the model's own switch and `effective_to` is its date form, and a
        # payroll run reads both -- so counting either kind as covered would
        # report somebody as payable who will produce no salary line.
        with_salary = set(
            EmployeeSalaryStructure.objects
            .filter(employee__in=employee_ids, is_active=True)
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=self.context.as_of))
            .values_list('employee_id', flat=True)
        )

        checks = [
            {'key': 'no_work_schedule',
             'label': 'No work schedule',
             'count': len(employee_ids - scheduled),
             'severity': BLOCKER,
             'why': 'Attendance cannot be scored: these people have no owed days, '
                    'so they are in the headcount and in no attendance figure.',
             'action': '/attendance/workshifts'},
            {'key': 'no_salary_structure',
             'label': 'No salary structure',
             'count': len(employee_ids - with_salary),
             'severity': BLOCKER,
             'why': 'Payroll has nothing to calculate from, so they produce no '
                    'salary line and drop out of the run without an error.',
             'action': '/employees/employee-salary-structures'},
            {'key': 'no_working_location',
             'label': 'No working location',
             'count': employees.filter(employee_working_location__isnull=True).count(),
             'severity': RISK,
             'why': 'Location-scoped reports and holiday rules cannot place them, '
                    'so their holidays and their attendance denominator are wrong.',
             'action': '/employees/employee-list'},
            {'key': 'no_department',
             'label': 'No department',
             'count': employees.filter(employee_department__isnull=True).count(),
             'severity': RISK,
             'why': 'They fall into "Unassigned" in every departmental breakdown, '
                    'which is the group that tops the weakest-first rankings.',
             'action': '/employees/employee-list'},
        ]
        checks.extend(
            {'key': f'missing_{name}',
             'label': f'Missing {name.replace("_", " ")} details',
             'count': count,
             'severity': GAP,
             'why': 'Profile section has no record.',
             'action': '/employees/employee-list'}
            # No `if count` here: `checks` reports every check that was RUN,
            # including the ones nothing failed. That is what lets the panel say
            # "six of nine clean" rather than only ever listing bad news, and it
            # is the difference between a check that passed and a check that was
            # never made.
            for name, count in missing.items()
        )
        checks.sort(key=lambda row: (SEVERITY_ORDER[row['severity']], -row['count']))

        return {
            'population': total,
            # Unchanged contract: the failing checks, worst first. Every existing
            # reader of `issues` keeps working.
            'issues': [check for check in checks if check['count']],
            'checks': checks,
            'severities': [
                {'key': key, 'label': label, 'blurb': blurb,
                 'failing': sum(1 for check in checks
                                if check['severity'] == key and check['count']),
                 'records': sum(check['count'] for check in checks
                                if check['severity'] == key)}
                for key, label, blurb in SEVERITIES
            ],
            'checks_run': len(checks),
            'checks_clean': sum(1 for check in checks if not check['count']),
            # Said on the payload rather than left for a reader to work out: one
            # person missing three profile sections is counted in three of these
            # rows, so the counts are of RECORDS TO FIX, not of people.
            'counts_are': 'records to fix; one employee can appear in several rows',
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
