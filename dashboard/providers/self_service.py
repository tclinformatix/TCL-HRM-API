"""
My Workspace: what the signed-in employee needs to know about themselves.

Every provider here is `per_employee = True`, which the base class enforces
means `cache_ttl = None`. The analytics cache is keyed by company and location,
not by user, so caching any of this would hand one employee another's salary.

None of it takes an `employee_id` parameter. The subject is always
`context.employee`, resolved from the authenticated user, so there is no
parameter to tamper with -- which is the difference between this and the
endpoint it replaces, whose fallback branch would serve *an arbitrary other
employee's* calendar to anyone whose own profile was missing.
"""
import datetime as dt
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from attendance.holiday_calendar import HolidayCalendar
from attendance import metrics as attendance_metrics
from attendance.metrics import ATTENDED_STATUSES
from attendance.models import AttendanceRecord
from dashboard.core import features as F
from dashboard.core.attendance_math import build_window
from dashboard.core.errors import BadParameter
from dashboard.core.provider import AIMetric, AnalyticsProvider, register
from dashboard.core import params as param_utils
from employee.models import EmployeeReportingHierarchy, EmployeeWorkSchedule
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import HierarchyGraphBuilder
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
from service_leave_management.utils.utils_service_leavel_management import (
    ServiceLeaveManagementUtils,
)
from service_payroll.models import EmployeeLoan, LoanSettlement, PayrollRecord, SalaryAdvance
from service_payroll.utils.utils_payroll.record_browser import employee_records

from . import calendar_events

WORKSPACE = 'workspace'

#: Statuses that mean the person was actually at work, for the punctuality split.
#: Taken from `attendance.metrics` rather than listed here, so "did they attend"
#: has one definition in this codebase and the workspace shares it.
_ATTENDED_STATUSES = frozenset(ATTENDED_STATUSES)


def _local_clock(value):
    """A stored datetime as `HH:MM` in the viewer's timezone, or `None`."""
    return timezone.localtime(value).strftime('%H:%M') if value else None


def _minutes_of(clock):
    """`'09:35'` -> 575. Minutes-since-midnight, so times can be averaged."""
    hours, minutes = clock.split(':')
    return int(hours) * 60 + int(minutes)


#: Half a day, in minutes. The wrap point for a clock-time average: an arrival
#: more than twelve hours after the shift starts is far better read as one that
#: came twelve hours *before* it -- which is what a night shift's punches look
#: like once the date rolls over.
_HALF_DAY_MINUTES = 12 * 60


def _clock_of(minutes, anchor=None):
    """
    The mean of a list of minute counts, back as `HH:MM`. `None` if empty.

    `anchor` is minutes-since-midnight of the shift start, and it is what makes
    this correct for a shift that crosses midnight. Without it the average is a
    plain arithmetic mean of minutes-since-midnight, so a night worker punching
    in at 23:50 one day and 00:10 the next averaged 12:00 -- an employee who has
    never once arrived at noon reading as if they always do, on the tile beside
    their punctuality dial.

    With it, each time is expressed as an offset from the shift start folded
    into (-12h, +12h] -- "twenty minutes early", "ten minutes late" -- and it is
    the OFFSETS that are averaged before being put back on the clock. Those two
    punches are then -10 and +10 minutes about a 00:00 start, averaging to 00:00.

    For an ordinary day shift the fold never triggers and the answer is
    identical to the plain mean, which is why this is not gated on a "is it a
    night shift" test that would have to be right to be worth having.
    """
    if not minutes:
        return None

    if anchor is None:
        total = round(sum(minutes) / len(minutes))
    else:
        offsets = [
            (value - anchor + _HALF_DAY_MINUTES) % (24 * 60) - _HALF_DAY_MINUTES
            for value in minutes
        ]
        total = round(anchor + sum(offsets) / len(offsets))

    total %= 24 * 60
    return f'{total // 60:02d}:{total % 60:02d}'


def _expected_hours(shift):
    """
    Contracted hours in a day, from the shift, net of the unpaid break.

    `None` when there is no shift to read, and every consumer treats that as
    "no baseline" rather than as zero -- a chart that draws an expected line at
    zero says the employee owes nothing, which is not what a missing schedule
    means.
    """
    if not shift or not shift.get('start_time') or not shift.get('end_time'):
        return None
    start, end = _minutes_of(shift['start_time']), _minutes_of(shift['end_time'])
    span = end - start
    if span <= 0:
        # A night shift crosses midnight, and a start equal to the end is the
        # model's own 24-hour case.
        span += 24 * 60
    return round((span - (shift.get('break_minutes') or 0)) / 60, 2)


class SelfServiceProvider(AnalyticsProvider):
    """Shared guards for the providers that read the caller's own record."""

    tab = WORKSPACE
    requires = ((F.ANALYTICS, F.VIEW),)
    per_employee = True
    cache_ttl = None

    @property
    def employee(self):
        employee = self.context.employee
        if employee is None:
            # 400, not 500 and not somebody else's data. A user account with no
            # employee profile is a real state -- integrations and service
            # accounts have one -- and the honest answer is that this workspace
            # has no subject, not a silently substituted one.
            raise BadParameter(
                'Your account is not linked to an employee profile, so there is '
                'nothing personal to show here.'
            )
        return employee


def _photo_url(employee, request=None):
    """
    An absolute URL for the employee's photo, or `None`.

    Absolute because the workspace is served from a different origin to the API:
    a bare `/media/...` path would resolve against the Next host and 404. The
    field is nullable and the file may be missing from storage, so `.url` is
    guarded rather than assumed.
    """
    photo = getattr(employee, 'employee_photo', None)
    if not photo:
        return None
    try:
        url = photo.url
    except (ValueError, AttributeError):
        return None
    if request is not None:
        return request.build_absolute_uri(url)
    return url


def _current_shift(employee, as_of):
    """
    The shift covering `as_of`, as a label plus its hours.

    Read from the same `EmployeeWorkSchedule` rows `attendance_math` uses for the
    denominator, so the card cannot say "General 09:00-18:00" on a day the rate
    treats as unscheduled. Nulls on either bound are unbounded, matching
    `scheduled_ranges`.
    """
    rows = (EmployeeWorkSchedule.objects
            .filter(employee=employee, workshift__isnull=False)
            .select_related('workshift')
            .order_by('-effective_from'))
    for row in rows:
        low = row.effective_from or dt.date.min
        high = row.effective_to or dt.date.max
        if low <= as_of <= high:
            shift = row.workshift
            return {
                'name': shift.name,
                'start_time': shift.start_time.strftime('%H:%M') if shift.start_time else None,
                'end_time': shift.end_time.strftime('%H:%M') if shift.end_time else None,
                'break_minutes': shift.break_duration_minutes,
                'grace_minutes': shift.grace_period_minutes,
                'is_night_shift': shift.is_night_shift,
            }
    return None


def _line_manager(employee):
    """
    The manager of record, or the lowest-level one if none is marked primary.

    `EmployeeReportingHierarchy` is deliberately multi-row -- an employee reports
    to several managers at different levels and approvals fan out to all of them
    -- so this picks the one the org chart draws as the solid edge rather than
    implying there is only ever one.
    """
    row = (EmployeeReportingHierarchy.objects
           .filter(employee=employee, is_active=True, manager__isnull=False)
           .select_related('manager', 'manager__employee_designation')
           .order_by('-is_primary', 'hierarchy_level')
           .first())
    if row is None:
        return None
    return {
        'employee_id': row.manager.employee_id,
        'name': row.manager.employee_full_name(),
        'designation': getattr(row.manager.employee_designation, 'title', None),
        'is_primary': row.is_primary,
    }


def identity(employee, request=None, as_of=None):
    """
    Who somebody is, in the fields an identity card prints.

    NO extra query beyond the employee row and its already-selected joins. That
    is the whole reason it is separate from :func:`_person`: the manifest names
    the caller on every analytics page in the app, and a shift lookup plus a
    reporting-line lookup on every one of those to render a greeting is two
    queries for a line of text.

    :func:`_person` is this plus the two lookups, for the one card that needs
    them.
    """
    as_of = as_of or dt.date.today()
    joining = employee.employee_joining_date
    return {
        'employee_id': employee.employee_id,
        'name': employee.employee_full_name(),
        'department': getattr(employee.employee_department, 'name', None),
        'designation': getattr(employee.employee_designation, 'title', None),
        'company': getattr(employee.employee_company, 'name', None),
        'location': getattr(employee.employee_working_location, 'name', None),
        'photo_url': _photo_url(employee, request),
        'employment_status': employee.employee_status,
        'joining_date': joining.isoformat() if joining else None,
        # Whole months, because "1 year 3 months" is how people describe tenure
        # and a day count invites the reader to do arithmetic to get there.
        'tenure_months': (
            (as_of.year - joining.year) * 12 + (as_of.month - joining.month)
            - (1 if as_of.day < joining.day else 0)
            if joining and joining <= as_of else None
        ),
    }


def _person(employee, request=None, as_of=None):
    """
    Who the caller is, for the workspace's identity card.

    Everything in :func:`identity` is already on the employee row or one join
    away; the two extra queries added here (shift, line manager) buy the card its
    two most useful lines and are paid once per request, not per widget --
    `me.summary` is the only provider that builds the full version.
    """
    as_of = as_of or dt.date.today()
    return {
        **identity(employee, request=request, as_of=as_of),
        'shift': _current_shift(employee, as_of),
        'line_manager': _line_manager(employee),
    }


def leave_balances(employee, year):
    """
    Balances for one year, per policy and in total.

    `get_available_balance()` is the model's own arithmetic and differs by policy
    kind (earned, special, ordinary); reimplementing it here is how the dashboard
    and the leave module would come to disagree about how many days someone has
    left.

    Module-level rather than a method because two providers need it -- the
    summary tile and the leave section -- and a second copy is how the tile and
    the section it links to start quoting different numbers.
    """
    balances = EmployeeLeaveBalance.objects.filter(
        employee=employee, year=year,
        leave_policy__is_active=True,
        leave_policy__is_special_leave=False,
    ).select_related('leave_policy')

    utils = ServiceLeaveManagementUtils()
    earned_eligible = None
    rows, total = [], 0

    for balance in balances:
        if balance.leave_policy.include_earned_leave:
            # Evaluated once: the eligibility rule reads the employee's joining
            # date, and asking per policy repeats the same query.
            if earned_eligible is None:
                earned_eligible = utils.employee_earned_leave_eligibility(employee)
            if not earned_eligible:
                continue
        available = balance.get_available_balance()
        total += available
        rows.append({
            'leave_policy_id': balance.leave_policy_id,
            'leave_type': balance.leave_policy.leave_type,
            'available': available,
            'allocated': balance.leave_policy.leave_days_per_year,
            'used': balance.total_used_days,
            'carry_forward': balance.carry_forward_balance,
            'is_paid': balance.leave_policy.is_paid,
        })

    if rows:
        return {'year': year, 'total_available': total, 'policies': rows,
                'basis': 'balances'}

    # No balance rows yet -- typically a new joiner, or a year whose balances
    # have not been opened. The entitlement is knowable from the company's
    # policies even though nothing has been allocated, and saying so is more
    # useful than a bare zero. `basis` is on the response so the UI can label it
    # rather than presenting an entitlement as a balance.
    entitlement = CompanyLeavePolicy.objects.filter(
        company=employee.employee_company, is_active=True,
    ).aggregate(total=Sum('leave_days_per_year'))['total'] or 0
    return {
        'year': year,
        'total_available': entitlement,
        'policies': [],
        'basis': 'entitlement',
        'note': 'No leave balance has been opened for you this year; this is '
                'your company\'s total annual entitlement.',
    }


@register
class MySummaryProvider(SelfServiceProvider):
    """
    The four numbers an employee opens the app to check.

    Attendance for the period, leave left, what they were last paid, and what
    they still owe. Each is computed by the module that owns it -- the rate by
    `attendance.metrics`, the leave balance by `EmployeeLeaveBalance`'s own
    method, the obligations by the loan and advance models' own status
    constants -- so none of them can disagree with that module's own reports.
    """

    key = 'me.summary'
    widget = 'me.summary'
    cache_domains = ('attendance', 'leave', 'payroll', 'employee')

    def build(self):
        employee = self.employee
        return {
            'employee': _person(
                employee, request=self.context.request, as_of=self.context.as_of,
            ),
            'period': {
                'from': self.context.date_from.isoformat(),
                'to': self.context.date_to.isoformat(),
                'label': self.context.period_label(),
            },
            'attendance': build_window(
                employee, self.context.date_from, self.context.date_to,
                as_of=self.context.as_of,
            ).serialize(),
            # Today specifically, beside the window, because the identity card
            # asks a different question from the period tiles: "am I marked in
            # right now" is not answerable from a month's counts.
            'today': self._today(employee, self.context.as_of or dt.date.today()),
            'leave': self._leave(employee),
            'pay': self._pay(employee),
            'obligations': self._obligations(employee),
        }

    @staticmethod
    def _today(employee, as_of):
        """
        The caller's attendance row for today, or `None`.

        One indexed lookup. `None` is a real answer -- before the first punch of
        the day there is nothing to report, and inventing an 'absent' for a
        morning that has not finished is the same class of mistake as counting
        next week's shifts as owed.
        """
        record = AttendanceRecord.objects.filter(employee=employee, date=as_of).first()
        if record is None:
            return {'date': as_of.isoformat(), 'status': None}
        return {
            'date': as_of.isoformat(),
            'status': record.status,
            'check_in': _local_clock(record.check_in_time),
            'check_out': _local_clock(record.check_out_time),
            'work_hours': float(record.workhours) if record.workhours is not None else None,
            'late_minutes': record.late_minutes or 0,
            'is_regularized': record.is_regularized,
        }

    def _leave(self, employee):
        # Shared with `me.leave`, so the headline tile and the leave section can
        # never quote different numbers for the same year.
        return leave_balances(employee, self.context.date_to.year)

    @staticmethod
    def _pay(employee):
        """
        The last salary actually paid.

        The endpoint this replaces reported 0.00 permanently for everybody: it
        ran this query, threw the result away, read an undated
        `EmployeeSalaryStructure` row instead, wrote it to `net_salary`, and then
        the summary block it fed read `amount`. Three separate faults in eight
        lines. This reads the paid record and reports the paid figures.
        """
        record = PayrollRecord.objects.filter(
            employee=employee, is_paid=True, payment_date__isnull=False,
        ).select_related('payroll_run', 'payroll_run__pay_period').order_by(
            '-payment_date', '-pk',
        ).first()

        if record is None:
            return {'has_record': False}

        run = record.payroll_run
        return {
            'has_record': True,
            'net_salary': float(record.net_salary),
            'gross_salary': float(record.gross_salary),
            'total_deductions': float(record.total_deductions),
            'payment_date': record.payment_date.isoformat(),
            'pay_period': run.pay_period.period_name if run and run.pay_period else None,
            'payroll_run': run.run_name if run else None,
        }

    @staticmethod
    def _obligations(employee):
        """
        Loans and advances still being recovered from this person's salary.

        `LIVE_STATUSES` on each model rather than a status literal: both models
        carry a long comment explaining that `DISBURSED` was added later and
        that every hand-written `['APPROVED', 'ACTIVE']` filter silently stopped
        matching the day it appeared.
        """
        loans = EmployeeLoan.objects.filter(
            employee=employee, status__in=EmployeeLoan.LIVE_STATUSES,
        ).aggregate(count=Count('pk'), outstanding=Sum('remaining_balance'))

        advances = SalaryAdvance.objects.filter(
            employee=employee, status__in=SalaryAdvance.LIVE_STATUSES,
        ).aggregate(count=Count('pk'), outstanding=Sum('remaining_balance'))

        return {
            'loans': {
                'count': loans['count'],
                'outstanding': float(loans['outstanding'] or 0),
            },
            'advances': {
                'count': advances['count'],
                'outstanding': float(advances['outstanding'] or 0),
            },
        }


@register
class MyCalendarProvider(SelfServiceProvider):
    """One month of the caller's own events."""

    key = 'me.calendar'
    widget = 'me.calendar'
    cache_domains = ('attendance', 'leave', 'payroll', 'holiday')

    def build(self):
        employee = self.employee
        start, end = self._range()
        types = self._event_types()

        events = calendar_events.gather(employee, start, end, types)
        return {
            'employee': _person(
                employee, request=self.context.request, as_of=self.context.as_of,
            ),
            'period': {
                'from': start.isoformat(),
                'to': end.isoformat(),
                'label': start.strftime('%B %Y') if start.month == end.month
                         else f"{start:%B %Y} - {end:%B %Y}",
                'total_days': (end - start).days + 1,
            },
            'event_types': sorted(types),
            'events': events,
            'summary': calendar_events.summarise(events),
        }

    def _range(self):
        """
        A whole month by default, because that is what a calendar renders.

        `?month=` and `?year=` are honoured for the month picker; the workspace's
        `date_from`/`date_to` are used otherwise, so the calendar follows the
        shared filter bar like every other widget.
        """
        query = self.context.request.query_params
        month = param_utils.get_int(query, 'month', minimum=1, maximum=12)
        year = param_utils.get_int(query, 'year', minimum=1900, maximum=2100)

        if month or year:
            today = self.context.as_of or dt.date.today()
            year = year or today.year
            month = month or today.month
            start = dt.date(year, month, 1)
            end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
            return start, end

        return self.context.date_from, self.context.date_to

    def _event_types(self):
        requested = param_utils.get_str(self.context.request.query_params, 'event_types')
        if not requested:
            return set(calendar_events.EVENT_TYPES)

        wanted = {part.strip().lower() for part in requested.split(',') if part.strip()}
        unknown = wanted - set(calendar_events.EVENT_TYPES)
        if unknown:
            raise BadParameter(
                f"Unknown event types: {', '.join(sorted(unknown))}. "
                f"Valid types: {', '.join(calendar_events.EVENT_TYPES)}."
            )
        return wanted

    def cache_extra(self):
        # Never reached -- this provider is uncached -- but declared because the
        # base class's contract is that anything read from the request belongs
        # here, and a future decision to cache must not silently collide.
        query = self.context.request.query_params
        return f"{query.get('month', '')}:{query.get('year', '')}:{query.get('event_types', '')}"


@register
class MyRequestsProvider(SelfServiceProvider):
    """
    Requests the caller submitted that are still with somebody else.

    The mirror image of the Approval Center: that panel is "what is waiting on
    me", this is "what am I waiting on". Both were previously invisible -- an
    employee had to open each module to find out whether their leave had been
    approved.

    Every `deep_link` here is a route that exists. The three this shipped with
    (`/leave-management/leave-request`, `/payroll/employee-loan`,
    `/payroll/salary-advance`) were all invented: the self-service pages are
    `my-leave-requests`, `loan/my-loans` and `salary/my-advances`, so the Open
    button on every row in this panel led to a 404.
    """

    key = 'me.requests'
    widget = 'me.requests'
    cache_domains = ('attendance', 'leave', 'payroll', 'approval', 'employee')

    def build(self):
        employee = self.employee
        rows = []
        rows.extend(self._leave(employee))
        rows.extend(self._regularizations(employee))
        rows.extend(self._loans(employee))
        rows.extend(self._loan_settlements(employee))
        rows.extend(self._advances(employee))
        rows.sort(key=lambda row: row['submitted_at'] or '', reverse=True)

        return {
            'total': len(rows),
            'rows': rows,
            'by_status': self._by_status(rows),
        }

    @staticmethod
    def _by_status(rows):
        counts = {}
        for row in rows:
            counts[row['state']] = counts.get(row['state'], 0) + 1
        return counts

    @staticmethod
    def _leave(employee):
        from service_leave_management.models import LeaveRequest

        return [{
            'module': 'Leave Management',
            'kind': 'leave_request',
            'label': 'Leave request',
            'record_id': leave.pk,
            'title': f"{leave.leave_policy.leave_type if leave.leave_policy else 'Leave'} "
                     f"({leave.leave_days} day{'s' if leave.leave_days != 1 else ''})",
            'subtitle': f"{leave.leave_start_date:%d %b} - {leave.leave_end_date:%d %b %Y}",
            'state': leave.status,
            'submitted_at': leave.created_at.isoformat() if getattr(leave, 'created_at', None) else None,
            'deep_link': f'/leave-management/my-leave-requests/{leave.pk}',
        } for leave in LeaveRequest.objects.filter(
            employee=employee, status='Pending',
        ).select_related('leave_policy').order_by('-pk')[:50]]

    @staticmethod
    def _regularizations(employee):
        """
        Attendance corrections the caller has submitted and not had answered.

        Missing from this panel entirely until now, which made it the one kind of
        request an employee could raise and then have no way to follow: the
        Approval Center shows it to the approver, and nothing showed it back to
        the person who asked.

        `draft` is excluded on purpose -- a draft is not waiting on anybody but
        the caller, and this panel is "what am I waiting on".
        """
        from attendance.models import AttendanceRegularizationRequest

        return [{
            'module': 'Attendance',
            'kind': 'attendance_regularization',
            'label': 'Regularization',
            'record_id': row.pk,
            'title': f"Attendance correction for {row.date:%d %b %Y}",
            'subtitle': (row.reason or '').strip()[:80] or (
                row.get_requested_status_display() if row.requested_status else ''
            ),
            'state': row.get_status_display(),
            'submitted_at': row.created_at.isoformat() if row.created_at else None,
            'deep_link': f'/attendance/my-regularization-request/{row.pk}',
        } for row in AttendanceRegularizationRequest.objects.filter(
            employee=employee, status='pending',
        ).order_by('-pk')[:50]]

    @staticmethod
    def _loans(employee):
        return [{
            'module': 'Payroll',
            'kind': 'employee_loan',
            'label': 'Loan application',
            'record_id': loan.pk,
            'title': f"{loan.loan_type.loan_name}",
            'subtitle': f"{loan.loan_amount} over {loan.total_installments} installments",
            'state': loan.get_status_display(),
            'submitted_at': loan.loan_date.isoformat() if loan.loan_date else None,
            'deep_link': f'/loan/my-loans/{loan.pk}',
        } for loan in EmployeeLoan.objects.filter(
            employee=employee, status='PENDING',
        ).select_related('loan_type').order_by('-pk')[:50]]

    @staticmethod
    def _loan_settlements(employee):
        return [{
            'module': 'Payroll',
            'kind': 'loan_settlement',
            'label': 'Loan settlement',
            'record_id': settlement.pk,
            'title': f"{settlement.get_settlement_type_display()} - {settlement.loan.loan_type.loan_name}",
            'subtitle': f"Payment of {settlement.amount} on {settlement.settlement_date:%d %b %Y}",
            'state': settlement.get_status_display(),
            'submitted_at': settlement.submitted_at.isoformat() if settlement.submitted_at else None,
            'deep_link': f'/loan/my-loans/settlements/{settlement.pk}',
        } for settlement in LoanSettlement.objects.filter(
            loan__employee=employee, status='PENDING',
        ).select_related('loan__loan_type').order_by('-pk')[:50]]

    @staticmethod
    def _advances(employee):
        return [{
            'module': 'Payroll',
            'kind': 'salary_advance',
            'label': 'Salary advance',
            'record_id': advance.pk,
            'title': f"Advance of {advance.advance_amount}",
            'subtitle': f"Recovered over {advance.recovery_installments} installments",
            'state': advance.get_status_display(),
            'submitted_at': advance.advance_date.isoformat() if advance.advance_date else None,
            'deep_link': f'/salary/my-advances/{advance.pk}',
        } for advance in SalaryAdvance.objects.filter(
            employee=employee, status='PENDING',
        ).order_by('-pk')[:50]]


@register
class MyOrgGraphProvider(SelfServiceProvider):
    """
    The caller's own place in the reporting structure.

    Delegates entirely to `HierarchyGraphBuilder`, the employee module's own
    engine: one edge query plus an in-memory traversal, cycle-safe, and correct
    for employees with more than one manager. The endpoint this replaces walked
    subordinates with an unbounded recursive query per node -- thousands of
    queries on a 500-person organisation, and no cycle guard at all.

    `employee_id` is **forced** to the caller's own and is not a parameter. An
    ordinary employee does not hold `employee-hierarchy:view`, so this is the
    only hierarchy they can reach; letting them name a subject would turn a
    self-service widget into an org-wide directory.
    """

    key = 'me.org_graph'
    widget = 'me.org_graph'
    cache_domains = ('employee', 'hierarchy')

    MAX_DEPTH = 4

    def build(self):
        employee = self.employee
        company = employee.employee_company
        if company is None:
            raise BadParameter('Your profile has no company, so no reporting line can be drawn.')

        query = self.context.request.query_params
        direction = param_utils.get_str(
            query, 'direction', default='both', choices=('both', 'up', 'down'),
        )
        depth = param_utils.get_int(query, 'depth', default=2, minimum=1, maximum=self.MAX_DEPTH)

        graph = HierarchyGraphBuilder().build_employee_graph(
            company_id=company.id,
            employee_id=employee.employee_id,
            direction=direction,
            depth=depth,
        )
        graph['focus_employee_id'] = employee.employee_id
        graph['scope'] = {'kind': 'self', 'direction': direction, 'depth': depth}
        return graph


@register
class MyAttendanceProvider(SelfServiceProvider):
    """
    The caller's attendance over ANY range, day by day.

    `attendance-records/my-{daily,weekly,monthly}-report/` already exist, are
    gated the same way and are self-scoped, so this does not replace them -- the
    monthly one still backs the detail table. What none of them can do is answer
    for an arbitrary window, because each takes a fixed period shape: a `date`,
    a week ending on a `date`, or a `YYYY-MM`. A workspace whose range control
    offers "this week", "this month" and a custom span needs one endpoint that
    takes `date_from`/`date_to`, and that is this.

    Two queries plus a holiday calendar. `build_window` supplies the totals, so
    the rate here is the same number `me.summary` shows and is produced by the
    same code -- not a second implementation that agrees today and drifts later.
    """

    key = 'me.attendance'
    widget = 'me.attendance'
    cache_domains = ('attendance', 'holiday', 'employee')

    # AI exposure: the assistant's `attendance_summary`/`attendance_series`
    # datasets are company/location-wide by design (`AttendanceSummaryProvider`'s
    # own docstring) and were never meant to answer "my attendance" -- see
    # `agent/tools/catalog/attendance.py`'s `attendance_today` in the AI repo,
    # which says as much in its own description. A real conversation asked for
    # "my attendance" and got the whole-company figure instead, because no
    # self-scoped attendance dataset existed for the assistant to prefer. This
    # is that dataset -- the same provider the workspace's own "My attendance"
    # section already reads, so the number the assistant reports is the number
    # on screen, not a second computation of it.
    ai_summary = (
        "The caller's own attendance over a period: the rate, and how many "
        'days were present, absent, late or on leave.'
    )
    ai_metrics = (
        AIMetric(name='rate', unit='percent', definition_key='attendance_rate'),
        AIMetric(name='present', unit='days'),
        AIMetric(name='absent', unit='days'),
        AIMetric(name='late', unit='days'),
        AIMetric(name='on_leave', unit='days'),
        AIMetric(name='working_days', unit='days'),
    )

    def build(self):
        employee = self.employee
        start, end = self.context.date_from, self.context.date_to
        as_of = self.context.as_of or dt.date.today()

        calendar = HolidayCalendar(
            employee.employee_company, start, end,
            locations=([employee.employee_working_location]
                       if employee.employee_working_location else None),
        ) if employee.employee_company is not None else None
        if calendar is not None:
            calendar.load_employee_specific([employee])

        window = build_window(employee, start, end, calendar=calendar, as_of=as_of)

        records = {
            record.date: record
            for record in AttendanceRecord.objects.filter(
                employee=employee, date__gte=start, date__lte=end,
            ).order_by('date')
        }

        series = self._series(employee, start, end, as_of, calendar, records)

        shift = _current_shift(employee, as_of)
        expected = _expected_hours(shift)

        return {
            'period': {
                'from': start.isoformat(),
                'to': end.isoformat(),
                'as_of': as_of.isoformat(),
                'label': self.context.period_label(),
            },
            'totals': window.serialize(),
            'today': self._day(records.get(as_of), as_of, calendar, employee, as_of),
            'shift': shift,
            'expected_hours_per_day': expected,
            'series': series,
            'punctuality': self._punctuality(series, shift),
            # Derived here rather than in the browser so every chart in the
            # section is reading the same arithmetic, and so a second consumer of
            # this endpoint cannot reach a different answer from the same rows.
            'by_status': self._by_status(series),
            'by_weekday': self._by_weekday(series),
            'late_buckets': self._late_buckets(series),
            'cumulative': self._cumulative(series, expected),
        }

    @staticmethod
    def _by_status(series):
        """
        Recorded days per status, for the split donut and the composition bar.

        Days with no record are counted under `no_record` rather than dropped:
        the whole point of showing this to an employee is that a gap in the data
        should be visible to them, not quietly rounded away.
        """
        counts = {}
        for row in series:
            if row['is_future']:
                continue
            if row['status']:
                counts[row['status']] = counts.get(row['status'], 0) + 1
            elif row['is_off']:
                counts['off'] = counts.get('off', 0) + 1
            else:
                counts['no_record'] = counts.get('no_record', 0) + 1
        return counts

    @staticmethod
    def _by_weekday(series):
        """
        Average hours and lateness per weekday, Monday first.

        The one view that shows a *habit* rather than an incident: a Monday that
        is reliably twenty minutes late is a different conversation from one late
        Monday, and neither the day table nor the trend line can show it.
        """
        order = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
        buckets = {name: {'hours': [], 'late': [], 'days': 0} for name in order}
        for row in series:
            if row['is_future'] or row['status'] is None:
                continue
            bucket = buckets.get(row['weekday'])
            if bucket is None:
                continue
            bucket['days'] += 1
            # Only a worked day contributes to the hours average. A Monday that
            # was a public holiday arrives with 0 hours and would otherwise pull
            # every Monday down, making the weekday pattern -- the whole point
            # of this chart -- a chart of where the holidays fell.
            if attendance_metrics.worked_a_day(row['status']) and row['work_hours'] is not None:
                bucket['hours'].append(row['work_hours'])
            bucket['late'].append(row['late_minutes'] or 0)
        return [{
            'weekday': name,
            'days': buckets[name]['days'],
            'avg_work_hours': (
                round(sum(buckets[name]['hours']) / len(buckets[name]['hours']), 2)
                if buckets[name]['hours'] else None
            ),
            'avg_late_minutes': (
                round(sum(buckets[name]['late']) / len(buckets[name]['late']), 1)
                if buckets[name]['late'] else None
            ),
        } for name in order]

    @staticmethod
    def _late_buckets(series):
        """
        How late, when late -- five buckets rather than a single "late days" count.

        A month with six one-minute overruns and a month with six hour-long ones
        both read as "6 late days"; they are not the same month.
        """
        edges = [(0, 0, 'On time'), (1, 15, '1-15 min'), (16, 30, '16-30 min'),
                 (31, 60, '31-60 min'), (61, None, '60+ min')]
        counts = {label: 0 for _, _, label in edges}
        for row in series:
            # Only days somebody actually turned up on. An absence has no
            # arrival time, so counting it in the zero-minutes bucket would
            # report a month of absences as a month of perfect punctuality --
            # which is what it did before this guard.
            if row['is_future'] or row['status'] not in _ATTENDED_STATUSES:
                continue
            minutes = row['late_minutes'] or 0
            for low, high, label in edges:
                if minutes >= low and (high is None or minutes <= high):
                    counts[label] += 1
                    break
        return [{'bucket': label, 'days': counts[label]} for _, _, label in edges]

    @staticmethod
    def _cumulative(series, expected_per_day):
        """
        Hours worked against hours expected, running to date.

        Answers "am I ahead or behind" in one line, which no per-day bar can:
        the reader would otherwise have to sum thirty columns by eye. Stops at
        today rather than running to the end of the range -- projecting the
        expected line into days nobody has worked would draw a deficit that has
        not happened.
        """
        rows = []
        worked = expected = 0.0
        for row in series:
            if row['is_future']:
                break
            worked += row['work_hours'] or 0
            if not row['is_off'] and expected_per_day:
                expected += expected_per_day
            rows.append({
                'date': row['date'],
                'worked': round(worked, 2),
                'expected': round(expected, 2) if expected_per_day else None,
            })
        return rows

    def _series(self, employee, start, end, as_of, calendar, records):
        rows = []
        date = start
        while date <= end:
            rows.append(self._day(records.get(date), date, calendar, employee, as_of))
            date += dt.timedelta(days=1)
        return rows

    @staticmethod
    def _day(record, date, calendar, employee, as_of):
        """
        One day, whether or not anything was recorded for it.

        A day with no row is not automatically an absence: it may be a holiday, a
        weekly off, or simply not have happened yet. Those three are distinct
        states on the wire (`is_off`, `is_future`, `status: None`) rather than
        collapsed into one, because a calendar that paints them the same colour
        is how "you were absent 19 times this month" gets shown to somebody who
        was absent none.
        """
        is_off = bool(calendar and calendar.is_off_for(employee, date, employee.employee_working_location))
        payload = {
            'date': date.isoformat(),
            'weekday': date.strftime('%a'),
            'is_off': is_off,
            'is_future': date > as_of,
            'is_today': date == as_of,
            'status': None,
            'check_in': None,
            'check_out': None,
            'work_hours': None,
            'overtime_hours': None,
            'late_minutes': 0,
            'is_regularized': False,
        }
        if record is None:
            return payload

        payload.update({
            'status': record.status,
            'check_in': _local_clock(record.check_in_time),
            'check_out': _local_clock(record.check_out_time),
            'work_hours': float(record.workhours) if record.workhours is not None else None,
            'overtime_hours': (
                float(record.overtime_hours) if record.overtime_hours is not None else None
            ),
            'late_minutes': record.late_minutes or 0,
            'is_regularized': record.is_regularized,
        })
        return payload

    @staticmethod
    def _punctuality(series, shift=None):
        """
        Average arrival, departure and hours, over days that actually have them.

        Every average here is over ATTENDED days -- present, late, half day --
        and that is the fix to "average in time looks wrong".

        The arrival average used to take any row carrying a check-in, whatever
        the day was. Punches exist on days nobody was scheduled: somebody who
        comes in on a Sunday to clear a backlog at 14:00, or taps the reader on
        a public holiday, produces a real `check_in` on a row whose status is
        `HOLIDAY` or that sits on a weekly off. One such afternoon in a month of
        08:45 starts moved the tile by a quarter of an hour, and a couple of them
        made a punctual employee read as arriving mid-morning. It also disagreed
        with the number printed beside it: `on_time_rate`, in this same method,
        has always counted only attended days, so the dial said "96% on time"
        over one population while the caption under it said "avg in 10:12" over
        another.

        A weekend or holiday shift is real work and is not being hidden -- it is
        in the hours, in the totals, in the day table and in the chart. It is
        only kept out of "what time do you normally start", which is a question
        about scheduled days.

        `avg_work_hours` goes further still and averages only days that were
        WORKED -- `metrics.average_work_hours` owns that definition, so the
        dashboard and the PDF cannot disagree about it. A holiday and an approved
        leave both arrive from the sync as a row carrying 0 hours, and counting
        those made a full-time employee's average working day read as five hours.

        `shift` anchors the two clock averages so a night shift does not average
        to noon; see `_clock_of`.
        """
        check_ins, check_outs, worked, overtime = [], [], [], []
        late_days = punctual_days = 0

        for row in series:
            # A day that has not happened cannot contribute anything. Records do
            # not exist for future dates, so this only ever mattered for a range
            # ending in the future -- but every other derived block in this
            # provider guards it, and an average is the one place a stray row
            # would be silently absorbed rather than visibly wrong.
            if row['is_future']:
                continue
            attended = row['status'] in _ATTENDED_STATUSES
            if attended and row['check_in']:
                check_ins.append(_minutes_of(row['check_in']))
            if attended and row['check_out']:
                check_outs.append(_minutes_of(row['check_out']))
            worked.append((row['status'], row['work_hours']))
            if row['overtime_hours']:
                overtime.append(row['overtime_hours'])
            if row['status'] is None:
                continue
            if row['late_minutes']:
                late_days += 1
            elif attended:
                punctual_days += 1

        judged = late_days + punctual_days
        average = attendance_metrics.average_work_hours(worked)
        # The total is every hour recorded in the range, worked day or not: it
        # answers "how much time is on the books", where the average answers
        # "how long is a working day". Filtering the total would quietly lose
        # hours somebody really did put in.
        total = sum(value for _, value in worked if value is not None)
        start = (shift or {}).get('start_time')
        end = (shift or {}).get('end_time')
        return {
            'avg_check_in': _clock_of(check_ins, _minutes_of(start) if start else None),
            'avg_check_out': _clock_of(check_outs, _minutes_of(end) if end else None),
            'avg_work_hours': round(average, 2) if average is not None else None,
            'avg_work_hours_label': attendance_metrics.AVERAGE_WORK_HOURS_LABEL,
            'total_work_hours': round(total, 2),
            'total_overtime_hours': round(sum(overtime), 2) if overtime else 0,
            'late_days': late_days,
            'on_time_days': punctual_days,
            # `None`, not 0, when nobody turned up in either column: a range with
            # no attended day has no punctuality, and 0% reads as "always late".
            'on_time_rate': round(punctual_days / judged * 100, 1) if judged else None,
        }


@register
class MyLeaveProvider(SelfServiceProvider):
    """
    The caller's leave: balances, how they were spent, and what is booked next.

    Balances come from `leave_balances`, the same function `me.summary` uses, so
    the tile and this section cannot disagree. Everything else is one
    `LeaveRequest` query over the year.
    """

    key = 'me.leave'
    widget = 'me.leave'
    cache_domains = ('leave', 'employee')

    def build(self):
        from service_leave_management.models import LeaveRequest

        employee = self.employee
        as_of = self.context.as_of or dt.date.today()
        year = self.context.date_to.year

        requests = list(
            LeaveRequest.objects.filter(
                employee=employee, leave_start_date__year=year,
            ).select_related('leave_policy').order_by('leave_start_date')
        )

        by_status = {}
        by_month = [0] * 12
        by_policy = {}
        for row in requests:
            by_status[row.status] = by_status.get(row.status, 0) + 1
            if row.status in ('Approved', 'Pending'):
                by_month[row.leave_start_date.month - 1] += float(row.leave_days or 0)
                name = row.leave_policy.leave_type if row.leave_policy else 'Other'
                by_policy[name] = by_policy.get(name, 0) + float(row.leave_days or 0)

        upcoming = [{
            'record_id': row.pk,
            'leave_type': row.leave_policy.leave_type if row.leave_policy else 'Leave',
            'from': row.leave_start_date.isoformat(),
            'to': row.leave_end_date.isoformat(),
            'days': float(row.leave_days or 0),
            'status': row.status,
            'starts_in_days': (row.leave_start_date - as_of).days,
            'deep_link': f'/leave-management/my-leave-requests/{row.pk}',
        } for row in requests
            if row.leave_end_date >= as_of and row.status in ('Approved', 'Pending')][:10]

        return {
            'balances': leave_balances(employee, year),
            'year': year,
            'by_status': by_status,
            'usage_by_month': [
                {'month': dt.date(year, index + 1, 1).strftime('%b'), 'days': round(value, 2)}
                for index, value in enumerate(by_month)
            ],
            'usage_by_policy': [
                {'leave_type': name, 'days': round(value, 2)}
                for name, value in sorted(by_policy.items(), key=lambda pair: -pair[1])
            ],
            'upcoming': upcoming,
            'apply_link': '/leave-management/my-leave-requests',
        }


@register
class MyPayForecastProvider(SelfServiceProvider):
    """
    What this period's attendance is on course to be worth, and what will be
    recovered from it.

    The self-service twin of HR's `payroll-settings/attendance-rules/preview/`.
    That endpoint could not simply be reused: it is gated on `payroll-settings`,
    which an ordinary employee does not hold, and it takes an `employee_id`,
    which an employee-facing endpoint must not accept. This one is gated
    `analytics:view` and forces the subject to `self.employee` -- the same
    reasoning that already lets `me.summary` return the caller's own net salary.

    What it does NOT do is recompute anything. Every number below comes from the
    functions the real payroll run calls:

      * `PayrollUtils._calculate_working_data`          -- the day counts
      * `attendance_rules.resolve_rules`                -- which rules are in force
      * `attendance_rules.build_attendance_line_items`  -- what they cost
      * `attendance_rules.daily_rate`                   -- the divisor
      * `PayrollUtils._calculate_{loan,advance}_deductions` -- the recoveries

    so a figure shown here and the figure the run produces can only differ if the
    inputs changed, never because the workspace holds its own opinion.

    It is deliberately incomplete, and says so on the wire. `excludes` names what
    is missing -- tax, statutory deductions, allowances, bonuses -- because a
    number labelled "your pay" that quietly omits tax is worse than no number.
    """

    # AI exposure: a live audit of the assistant found this refused every
    # "what will my pay be" / "what's my expected pay" question outright
    # ("I can't access individual payslips with the available tools") because
    # no self-scoped payroll dataset had ever been declared -- the same class
    # of gap `me.attendance` had before its own fix. `ai_params` is
    # deliberately empty: this always answers for the pay period covering
    # `context.as_of` (today, absent an explicit `?as_of=`), the same
    # "snapshot, not a caller-chosen period" shape `payroll.forecast` already
    # has on the AI side -- `date_from`/`date_to` a model sends are resolved
    # and ignored, exactly as that dataset's own formatter documents. Only
    # the top-level scalars are exposed as metrics; `rules_in_force` and
    # `attendance_deductions` are nested detail the AI-side formatter reads
    # from `values` directly and turns into prose, not a number a person
    # would read as a standalone fact.
    ai_summary = (
        "The caller's own projected pay for the pay period covering today, from "
        'the payroll calculation itself: gross, attendance deductions, regular '
        'deductions (incl. mess fooding), tax, loan/advance recoveries and the '
        'projected net, with the assumptions it rests on (pending leave counted '
        'as approved, remaining days worked, estimated mess fooding).'
    )
    ai_metrics = (
        AIMetric(name='gross', unit='currency'),
        AIMetric(name='daily_wage', unit='currency'),
        AIMetric(name='attendance_deduction_total', unit='currency'),
        AIMetric(name='projected_before_tax', unit='currency'),
        AIMetric(name='net', unit='currency'),
    )

    key = 'me.pay_forecast'
    widget = 'me.pay_forecast'
    cache_domains = ('attendance', 'payroll', 'employee')

    def build(self):
        from service_payroll.models import PayPeriod

        employee = self.employee
        company = employee.employee_company
        if company is None:
            raise BadParameter('Your profile has no company, so no pay can be forecast.')

        pay_period = self._pay_period(PayPeriod, company)
        payload = self._build_for(employee, company, pay_period)
        payload.setdefault('mode', 'FORECAST')
        payload['periods'] = self._periods(PayPeriod, company, employee, pay_period)
        return payload

    def _build_for(self, employee, company, pay_period):
        from service_payroll.utils.utils_payroll import attendance_rules
        from service_payroll.utils.utils_payroll.employment_period import (
            get_salary_structure_for_period,
        )
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
        from service_payroll.utils.utils_payroll import net_pay_projection

        if pay_period is None:
            return self._nothing_to_forecast(
                'No pay period covers this date yet, so there is nothing to '
                'forecast against. Your payroll team opens these in advance.'
            )

        # Approved or paid: the period's figures are facts now, so show the payslip itself
        # rather than a forecast of it — or, as this used to, nothing at all.
        statement = net_pay_projection.PayrollStatement(employee, pay_period).run()
        if statement is not None:
            return self._actual(statement, employee, pay_period)

        structure = get_salary_structure_for_period(employee, pay_period)
        if structure is None:
            # The same condition HR's preview raises 400 on. Here it is a state,
            # not an error: an employee with no salary structure has done nothing
            # wrong, and a red box tells them nothing they can act on.
            return self._nothing_to_forecast(
                'You have no salary structure covering this pay period, so there '
                'is no daily wage to price your attendance against.',
                pay_period=pay_period,
            )

        working_data = PayrollUtils._calculate_working_data(employee, pay_period)
        location, department = attendance_rules.scope_for_employee(employee)
        rules = attendance_rules.resolve_rules(
            company, location, department, pay_period.start_date,
        )
        rate = attendance_rules.daily_rate(employee, structure, pay_period)
        # Priced as payroll prices it: the daily rate for each paid day, with only the
        # penalties (late) deducted. Unpaid days are reported, not deducted - they were
        # never earned - so a forecast cannot disagree with the payslip it predicts.
        earned = attendance_rules.earned_pay(
            Decimal(structure.salary_amount or 0), rate, working_data, rules, pay_period,
            unpaid_days=working_data.get('unpaid_days', 0),
        )
        line_items = earned['penalty_items']
        attendance_total = sum((item['amount'] for item in line_items), Decimal('0'))

        projection = net_pay_projection.NetPayProjection(employee, pay_period).run()
        scenario = projection.get('scenario')
        if scenario in (net_pay_projection.EARLY_PAYOUT, net_pay_projection.BLOCKED):
            # The salary is calculated (or paid): there is nothing left to forecast, and
            # the figure that matters is on the payslip / early payout.
            return {
                **self._nothing_to_forecast(projection.get('reason'), pay_period=pay_period),
                'scenario': scenario,
                'net': projection.get('net'),
                'early_payout_link': projection.get('early_payout_link'),
            }

        if scenario in net_pay_projection.FORECAST_SCENARIOS:
            return self._projected(projection, pay_period, Decimal(structure.salary_amount or 0),
                                   rate, location, department, working_data, rules)

        # The projection could not run (it logged why). Fall back to the attendance-only
        # estimate this widget always showed, rather than to nothing.
        recoveries = self._recoveries(PayrollUtils, employee, pay_period)
        gross = Decimal(earned['earned_base'])

        return {
            'pay_period': {
                'id': pay_period.pk,
                'name': pay_period.period_name,
                'from': pay_period.start_date.isoformat(),
                'to': pay_period.end_date.isoformat(),
                'payment_date': (
                    pay_period.payment_date.isoformat() if pay_period.payment_date else None
                ),
                'status': pay_period.status,
            },
            'has_forecast': True,
            'gross': float(gross),
            'daily_wage': float(rate),
            'scope': {
                'location': location.name if location else None,
                'department': department.name if department else None,
            },
            'day_counts': attendance_rules.counts_for_rules(working_data),
            'rules_in_force': [
                {
                    'status': status,
                    'summary': getattr(rule, 'summary', None) or str(rule),
                    'mode': rule.mode,
                    'is_active': rule.is_active,
                }
                for status, rule in rules.items()
            ],
            # Each line item keeps the engine's own `explanation` and `formula`,
            # so the employee can see WHY a deduction exists rather than only
            # that it does. That text is written by the pricing engine, not here.
            'attendance_deductions': [
                {**item,
                 'amount': float(item['amount']),
                 'created_at': item['created_at'].isoformat()}
                for item in line_items
            ],
            'attendance_deduction_total': float(attendance_total),
            # Days not paid this period (absence and the like): already left out of
            # `gross`, listed so the gap to the full salary is explained.
            'unpaid_days': [
                {**item, 'amount': float(item['amount'])}
                for item in earned['unpaid_items']
            ],
            'salary': float(structure.salary_amount or 0),
            'upcoming_recoveries': recoveries,
            'projected_before_tax': float(
                gross - attendance_total - Decimal(str(recoveries['total']))
            ),
            'excludes': ['tax', 'statutory_deductions', 'allowances', 'bonuses'],
            'disclaimer': (
                'An estimate from your attendance and current salary structure. '
                'It does not include tax, statutory deductions, allowances or '
                'bonuses, and your payslip is the final figure.'
            ),
        }

    @staticmethod
    def _period_payload(pay_period):
        return {
            'id': pay_period.pk,
            'name': pay_period.period_name,
            'from': pay_period.start_date.isoformat(),
            'to': pay_period.end_date.isoformat(),
            'payment_date': (
                pay_period.payment_date.isoformat() if pay_period.payment_date else None
            ),
            'status': pay_period.status,
        }

    def _projected(self, projection, pay_period, salary, rate, location, department,
                   working_data, rules):
        """The full forecast: the payroll engine's own figure for this employee.

        Every key the attendance-only version returned is still here, with the same shape,
        so an older client keeps working; ``net``, ``tax``, ``deductions``, ``breakdown``
        and ``assumptions`` are what it adds. ``salary`` is the contract salary; ``gross``
        is what the engine says was earned of it (rate x paid days on an EARNED record).
        """
        from service_payroll.models import EmployeeLoan, SalaryAdvance
        from service_payroll.utils.utils_payroll import attendance_rules
        from service_payroll.utils.utils_payroll.deductions import ordering

        def amount(value):
            return float(value or 0)

        deductions = projection.get('deductions') or []
        attendance = [row for row in deductions if row['family'] == ordering.ATTENDANCE_FAMILY]

        loan_ids = [row['loan_id'] for row in deductions if row.get('loan_id')]
        advance_ids = [row['advance_id'] for row in deductions if row.get('advance_id')]
        balances = {
            ('loan', pk): balance for pk, balance in
            EmployeeLoan.objects.filter(pk__in=loan_ids).values_list('pk', 'remaining_balance')
        }
        balances.update({
            ('advance', pk): balance for pk, balance in
            SalaryAdvance.objects.filter(pk__in=advance_ids).values_list('pk', 'remaining_balance')
        })

        def recovery_rows(family, kind, id_key, base_link):
            rows = []
            for row in deductions:
                if row['family'] != family:
                    continue
                record_id = row.get(id_key)
                balance = balances.get((kind, record_id))
                rows.append({
                    'kind': kind,
                    'description': row['label'],
                    'amount': amount(row['amount']),
                    'record_id': record_id,
                    'remaining_balance': float(balance) if balance is not None else None,
                    'deep_link': f'{base_link}/{record_id}' if record_id else base_link,
                })
            return rows

        loans = recovery_rows(ordering.LOAN_FAMILY, 'loan', 'loan_id', '/loan/my-loans')
        advances = recovery_rows(ordering.ADVANCE_FAMILY, 'advance', 'advance_id',
                                 '/salary/my-advances')
        totals = projection.get('totals') or {}
        tax = projection.get('tax') or {}
        net = amount(projection.get('net'))

        return {
            'pay_period': self._period_payload(pay_period),
            'has_forecast': True,
            'scenario': projection.get('scenario'),
            # Earned of the contract salary: unpaid days were never earned, so they are
            # left out here and listed under `unpaid_days`, not deducted below.
            'gross': amount(projection.get('earned_base', salary)),
            'gross_pay': amount(projection.get('gross_pay')),
            'daily_wage': float(rate),
            'scope': {
                'location': location.name if location else None,
                'department': department.name if department else None,
            },
            'day_counts': (attendance_rules.counts_for_rules(working_data)
                           if working_data is not None else {}),
            'rules_in_force': [
                {
                    'status': status,
                    'summary': getattr(rule, 'summary', None) or str(rule),
                    'mode': rule.mode,
                    'is_active': rule.is_active,
                }
                for status, rule in rules.items()
            ],
            'attendance_deductions': [
                {
                    'description': row['label'],
                    'explanation': row.get('explanation'),
                    'formula': row.get('formula'),
                    'amount': amount(row['amount']),
                    'line_item_type': row.get('line_item_type'),
                }
                for row in attendance
            ],
            'attendance_deduction_total': amount(totals.get('attendance')),
            'unpaid_days': [
                {
                    'description': row['label'],
                    'explanation': row.get('explanation'),
                    'formula': row.get('formula'),
                    'amount': amount(row['amount']),
                    'line_item_type': row.get('line_item_type'),
                }
                for row in projection.get('unpaid') or []
            ],
            'salary': float(salary),
            'upcoming_recoveries': {
                'loans': loans,
                'advances': advances,
                'loan_total': amount(totals.get('loan')),
                'advance_total': amount(totals.get('advance')),
                'total': amount(totals.get('loan')) + amount(totals.get('advance')),
            },
            'projected_before_tax': net + amount(tax.get('paid')),
            'net': net,
            'tax': {
                'due': amount(tax.get('due')),
                'paid': amount(tax.get('paid')),
                'unavailable': bool(tax.get('unavailable')),
            },
            'regular_deduction_total': amount(totals.get('regular')),
            'arrears_total': amount(totals.get('arrears')),
            'carried_forward_total': amount(projection.get('carried_forward_total')),
            'deductions': [
                {**row, 'amount': amount(row['amount'])} for row in deductions
            ],
            'earnings': [
                {**row, 'amount': amount(row['amount'])} for row in projection.get('earnings') or []
            ],
            'breakdown': projection.get('breakdown'),
            'assumptions': projection.get('assumptions') or [],
            'warnings': projection.get('warnings') or [],
            'excludes': ['tax'] if tax.get('unavailable') else [],
            'disclaimer': (
                'An estimate from the payroll calculation as things stand today, on the '
                'assumptions listed. Your payslip is the final figure.'
            ),
        }

    def _pay_period(self, PayPeriod, company):
        """
        The period being forecast: the one asked for, else the one we are in.

        `?pay_period_id=` is validated against the caller's own company rather
        than trusted -- it is the only parameter this provider takes, and a bare
        pk is exactly the kind of thing that turns a self-service endpoint into
        somebody else's payroll calendar.
        """
        as_of = self.context.as_of or dt.date.today()
        requested = param_utils.get_int(self.context.request.query_params, 'pay_period_id')
        if requested is not None:
            period = PayPeriod.objects.filter(pk=requested, company=company).first()
            if period is None:
                raise BadParameter('That pay period does not exist for your company.')
            if period.start_date > as_of:
                # Not one day of it has been worked: there is no attendance to project.
                raise BadParameter('That pay period has not started yet.')
            return period

        return (
            PayPeriod.objects.filter(
                company=company, start_date__lte=as_of, end_date__gte=as_of,
            ).order_by('-start_date').first()
            # Nothing covers today -- a gap between periods. Fall back to the most
            # recent one that has started, so the section shows the last thing that
            # WAS true rather than an empty card -- never one not begun yet.
            or PayPeriod.objects.filter(company=company, start_date__lte=as_of)
            .order_by('-start_date').first()
        )

    #: How far back the period switcher reaches.
    PERIOD_HISTORY = 12

    def _periods(self, PayPeriod, company, employee, selected):
        """
        The periods the switcher offers, newest first, each with where its payroll is.

        Only periods that have started: a month not begun has no attendance to
        project from, and would show the full salary as if it had been earned. Nor
        anything that ended before the employee joined. ``state`` is the same one
        the section renders by -- PAID / APPROVED / ON_HOLD are payslips,
        CALCULATED and FORECAST are projections.
        """
        from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils

        as_of = self.context.as_of or dt.date.today()
        queryset = PayPeriod.objects.filter(company=company, start_date__lte=as_of)
        if employee.employee_joining_date:
            queryset = queryset.filter(end_date__gte=employee.employee_joining_date)
        periods = list(queryset.order_by('-start_date')[:self.PERIOD_HISTORY])
        if selected is not None and selected not in periods:
            periods.append(selected)

        # The latest live run's record per period -- the one the payroll answers with.
        records = {}
        for record in (
            PayrollRecord.objects
            .filter(employee=employee, payroll_run__pay_period__in=periods)
            .exclude(payroll_run__status='CANCELLED')
            .select_related('payroll_run')
            .order_by('payroll_run__created_at')
        ):
            records[record.payroll_run.pay_period_id] = record

        rows = []
        for period in periods:
            record = records.get(period.pk)
            run = record.payroll_run if record else None
            if record is not None and (record.is_paid or run.status == 'PAID'):
                state = 'PAID'
            elif run is not None and run.status == 'APPROVED':
                state = ('ON_HOLD' if employee.pk in PayrollHoldUtils.active_hold_employee_ids(run)
                         else 'APPROVED')
            elif run is not None and run.status in ('CALCULATED', 'FINALIZED'):
                state = 'CALCULATED'
            else:
                state = 'FORECAST'
            actual = state in ('PAID', 'APPROVED', 'ON_HOLD')
            rows.append({
                'id': period.pk,
                'name': period.period_name,
                'from': period.start_date.isoformat(),
                'to': period.end_date.isoformat(),
                'state': state,
                'is_current': period.start_date <= as_of <= period.end_date,
                'is_selected': selected is not None and period.pk == selected.pk,
                'net': float(record.net_salary) if actual else None,
            })
        return rows

    def _actual(self, statement, employee, pay_period):
        """The payslip of an approved or paid period, in the forecast's shape.

        Built by the same ``_projected`` so every key the section reads is there,
        then marked ``mode='ACTUAL'``: the day counts are the record's own (what the
        run saw), not today's attendance, and nothing is assumed or excluded.
        """
        from service_payroll.utils.utils_payroll import attendance_rules
        from service_payroll.utils.utils_payroll.employment_period import (
            get_salary_structure_for_period,
        )

        location, department = attendance_rules.scope_for_employee(employee)
        rules = attendance_rules.resolve_rules(
            employee.employee_company, location, department, pay_period.start_date,
        )
        structure = get_salary_structure_for_period(employee, pay_period)
        rate = (attendance_rules.daily_rate(employee, structure, pay_period)
                if structure is not None else Decimal('0'))
        payload = self._projected(
            statement, pay_period, Decimal(str(statement.get('basic') or 0)), rate,
            location, department, None, rules,
        )
        statement_info = statement.get('statement') or {}
        state = statement_info.get('state')
        payload.update({
            'mode': 'ACTUAL',
            'day_counts': statement.get('day_counts') or {},
            'statement': statement_info,
            'early_payout_link': statement.get('early_payout_link'),
            'assumptions': [],
            'warnings': [],
            'excludes': [],
            'disclaimer': None if state == 'PAID' else (
                'Approved and waiting for payday. These are the final figures unless HR '
                'reopens the payroll.'
            ),
        })
        return payload

    @staticmethod
    def _recoveries(PayrollUtils, employee, pay_period):
        """
        Loan and advance instalments due out of this run.

        Read-only: both helpers compute the instalment and return line items.
        Neither writes a repayment row -- that happens in the run, through
        `_create_loan_repayment_record`, which is not on this path.
        """
        loans = PayrollUtils._calculate_loan_deductions(employee, pay_period)
        advances = PayrollUtils._calculate_advance_deductions(employee, pay_period)

        def rows(result, kind, base_link):
            out = []
            for item in result.get('line_items', []):
                record = item.get('loan') or item.get('advance')
                out.append({
                    'kind': kind,
                    'description': item.get('description') or kind.title(),
                    'amount': float(item['amount']),
                    'record_id': getattr(record, 'pk', None),
                    'remaining_balance': (
                        float(record.remaining_balance)
                        if record is not None and record.remaining_balance is not None
                        else None
                    ),
                    'deep_link': (
                        f'{base_link}/{record.pk}' if record is not None else base_link
                    ),
                })
            return out

        loan_rows = rows(loans, 'loan', '/loan/my-loans')
        advance_rows = rows(advances, 'advance', '/salary/my-advances')
        total = (
            Decimal(loans.get('loan_deductions') or 0)
            + Decimal(advances.get('advance_deductions') or 0)
        )
        return {
            'loans': loan_rows,
            'advances': advance_rows,
            'loan_total': float(loans.get('loan_deductions') or 0),
            'advance_total': float(advances.get('advance_deductions') or 0),
            'total': float(total),
        }

    @staticmethod
    def _nothing_to_forecast(reason, pay_period=None):
        return {
            'has_forecast': False,
            'reason': reason,
            'pay_period': {
                'id': pay_period.pk,
                'name': pay_period.period_name,
                'from': pay_period.start_date.isoformat(),
                'to': pay_period.end_date.isoformat(),
                'status': pay_period.status,
            } if pay_period is not None else None,
        }


@register
class MyPayslipsProvider(SelfServiceProvider):
    """
    The pay periods this employee actually has a statement for.

    Exists so the statement download can offer a *choice*. Before it, the
    workspace read the period off `me.pay_forecast`, which resolves to the
    period containing today -- the one still being worked. A payroll run for
    that period does not exist yet, so the download endpoint answered
    "No payroll records found" every single time it was clicked, and there was
    no way at all to reach last month's statement.

    Listing what exists rather than offering a free month/year picker is the
    point: every row here is a period the caller can successfully download, so
    the control cannot produce a 404.

    Unpaid-but-calculated periods are included and flagged. A run that has been
    calculated but not yet disbursed is a real statement an employee is entitled
    to see -- `MySummaryProvider._pay` filters to `is_paid=True` because it
    answers a different question ("what was I last *paid*").
    """

    # AI exposure: same live-audit finding as `me.pay_forecast` above --
    # "what is my payslip" was refused outright. `ai_list_field = 'periods'`
    # so `?limit=` truncates it the same way every other ranked-list dataset
    # is capped; the AI-side formatter (`agent/tools/catalog/datasets.py`,
    # AI repo) reads `periods[0]` as "the most recent payslip" rather than
    # trying to match the model's `period` argument against a period name --
    # this provider does not accept a date range (see `build()`), so there is
    # nothing for `date_from`/`date_to` to select between; asking about a
    # specific past period is a known, deliberately unbuilt gap (see that
    # formatter's own docstring).
    ai_summary = (
        "The pay periods the caller has an actual payroll statement for, "
        'most recent first: net pay and whether each was paid or only '
        'calculated. Not the pay forecast for the period still in progress '
        '-- use me.pay_forecast for that.'
    )
    ai_metrics = (AIMetric(name='count', unit='periods'),)
    ai_list_field = 'periods'

    key = 'me.payslips'
    widget = 'me.payslips'
    cache_domains = ('payroll', 'employee')

    @classmethod
    def ai_strip(cls, data):
        """`download_path` is this provider's own API route, meant for the
        workspace's download control -- not a frontend page, and not
        something the assistant should ever retype into a reply or let a
        `facts` chip surface verbatim (see `agent.evidence.facts`: any
        top-level string survives its scalar check). The assistant already
        has its own, separate way to point at a report
        (`agent.reporting`/`export_report`); this is not that.
        """
        data = dict(data)
        data.pop('download_path', None)
        return data

    #: Enough to fill a picker several years deep without an unbounded read.
    LIMIT = 60

    def build(self):
        records = (
            employee_records(self.employee)
            .select_related('payroll_run', 'payroll_run__pay_period')
            .order_by('-payroll_run__pay_period__start_date', '-pk')[:self.LIMIT]
        )

        periods = []
        seen = set()
        for record in records:
            run = record.payroll_run
            period = run.pay_period if run else None
            if period is None or period.pk in seen:
                # A period legitimately holds several runs, and an employee can
                # appear in more than one of them. The picker names periods, so
                # the newest run for a period is the one it offers.
                continue
            seen.add(period.pk)
            periods.append({
                'pay_period_id': period.pk,
                'payroll_run_id': run.pk,
                'period_name': period.period_name,
                'from': period.start_date.isoformat(),
                'to': period.end_date.isoformat(),
                'payment_date': (
                    record.payment_date.isoformat() if record.payment_date
                    else period.payment_date.isoformat() if period.payment_date
                    else None
                ),
                'net_salary': float(record.net_salary),
                'is_paid': bool(record.is_paid),
                'status': period.status,
                'run_status': run.status,
            })

        return {
            'periods': periods,
            'count': len(periods),
            # The endpoint the picker posts to, named here rather than hardcoded
            # in the browser, so the manifest stays the one place a URL is
            # declared.
            'download_path': '/api/service_payroll/payroll-runs/export-my-payroll-doc/',
        }
