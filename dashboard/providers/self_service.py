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

from django.db.models import Count, Sum

from dashboard.core import features as F
from dashboard.core.attendance_math import build_window
from dashboard.core.errors import BadParameter
from dashboard.core.provider import AnalyticsProvider, register
from dashboard.core import params as param_utils
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import HierarchyGraphBuilder
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
from service_leave_management.utils.utils_service_leavel_management import (
    ServiceLeaveManagementUtils,
)
from service_payroll.models import EmployeeLoan, PayrollRecord, SalaryAdvance

from . import calendar_events

WORKSPACE = 'workspace'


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


def _person(employee):
    return {
        'employee_id': employee.employee_id,
        'name': employee.employee_full_name(),
        'department': getattr(employee.employee_department, 'name', None),
        'designation': getattr(employee.employee_designation, 'title', None),
        'company': getattr(employee.employee_company, 'name', None),
        'location': getattr(employee.employee_working_location, 'name', None),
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
            'employee': _person(employee),
            'period': {
                'from': self.context.date_from.isoformat(),
                'to': self.context.date_to.isoformat(),
                'label': self.context.period_label(),
            },
            'attendance': build_window(
                employee, self.context.date_from, self.context.date_to,
            ).serialize(),
            'leave': self._leave(employee),
            'pay': self._pay(employee),
            'obligations': self._obligations(employee),
        }

    def _leave(self, employee):
        """
        Balances for the current year, per policy and in total.

        `get_available_balance()` is the model's own arithmetic and differs by
        policy kind (earned, special, ordinary); reimplementing it here is how
        the dashboard and the leave module would come to disagree about how many
        days someone has left.
        """
        year = self.context.date_to.year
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
                # Evaluated once: the eligibility rule reads the employee's
                # joining date, and asking per policy repeats the same query.
                if earned_eligible is None:
                    earned_eligible = utils.employee_earned_leave_eligibility(employee)
                if not earned_eligible:
                    continue
            available = balance.get_available_balance()
            total += available
            rows.append({
                'leave_type': balance.leave_policy.leave_type,
                'available': available,
                'allocated': balance.leave_policy.leave_days_per_year,
                'used': balance.total_used_days,
                'carry_forward': balance.carry_forward_balance,
            })

        if rows:
            return {'year': year, 'total_available': total, 'policies': rows,
                    'basis': 'balances'}

        # No balance rows yet -- typically a new joiner, or a year whose
        # balances have not been opened. The entitlement is knowable from the
        # company's policies even though nothing has been allocated, and saying
        # so is more useful than a bare zero. `basis` is on the response so the
        # UI can label it rather than presenting an entitlement as a balance.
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
            'employee': _person(employee),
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
    """

    key = 'me.requests'
    widget = 'me.requests'
    cache_domains = ('leave', 'payroll', 'approval', 'employee')

    def build(self):
        employee = self.employee
        rows = []
        rows.extend(self._leave(employee))
        rows.extend(self._loans(employee))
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
            'deep_link': f'/leave-management/leave-request?id={leave.pk}',
        } for leave in LeaveRequest.objects.filter(
            employee=employee, status='Pending',
        ).select_related('leave_policy').order_by('-pk')[:50]]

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
            'deep_link': f'/payroll/employee-loan?id={loan.pk}',
        } for loan in EmployeeLoan.objects.filter(
            employee=employee, status='PENDING',
        ).select_related('loan_type').order_by('-pk')[:50]]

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
            'deep_link': f'/payroll/salary-advance?id={advance.pk}',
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
