"""
Leave Register — every leave request touching the period.

**Touching**, not falling inside it. A request is included when its dates
*overlap* the reporting window: ``leave_start_date <= to AND leave_end_date >=
from``. Containment would drop the leave somebody is on right now — it started
last month and ends next month — which is precisely the request an HR manager
opens the register to find. The HR dashboard this workspace replaces used
containment for "currently on leave" and reported nobody on leave during the
longest absences it had.

``leave_days`` is the model's own figure, recomputed on every save by
``LeaveRequest._calculate_working_days(policy.include_holidays)``. It is not the
span between the two dates and must not be re-derived here: whether weekends and
holidays count is a per-policy flag, and a report that divided one by the other
would disagree with the balance the same request deducted.

The days shown are the whole request's, including any part of it outside the
window. Splitting a request across a period boundary would need a per-day
working-day calculation the model does not expose, and half of a leave request
is not a thing the leave module has an opinion about — so the register reports
whole requests and says so.
"""

from django.db.models import Count, Q, Sum

from hr_reports import (
    FMT_DATE, FMT_INT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card,
    cards_section, chart, column, countif, info_section, note_section, sumif,
    table_section,
)
from service_leave_management.models import LeaveRequest

STATUSES = tuple(value for value, _ in LeaveRequest.STATUS_CHOICES)

#: Statuses that still commit the organisation to an absence.
OPEN_STATUSES = ('Pending', 'Approved')


class LeaveRegisterReport(BaseWorkforceReport):
    REPORT_NAME = 'Leave Register'
    SHEET_TITLE = 'Leave Register'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = self.ctx.employees(params, active_only=False)
        start, end = self.ctx.date_from, self.ctx.date_to

        requests = (
            LeaveRequest.objects
            .filter(employee__in=employees)
            .filter(leave_start_date__lte=end, leave_end_date__gte=start)
            .select_related('employee', 'employee__employee_department',
                            'employee__employee_working_location',
                            'leave_policy', 'replacement_employee')
            .order_by('-leave_start_date', 'employee_id')
        )

        status = self.ctx._str(params, 'leave_status')
        if status:
            if status not in STATUSES:
                from django.core.exceptions import ValidationError
                raise ValidationError(f"'{status}' is not a leave status.")
            requests = requests.filter(status=status)

        policy_id = self.ctx._int(params, 'leave_policy')
        if policy_id is not None:
            requests = requests.filter(leave_policy_id=policy_id)

        requests = list(requests)
        rows = [self._row(request) for request in requests]

        sections = [
            cards_section(self._cards(rows)),
            info_section(self.ctx.info(params, extra={
                'Leave Type': self._policy_label(policy_id),
                'Status': status or 'All statuses',
            })),
            self._by('Leave Type', 'leave_type', rows, 'donut'),
            self._by('Status', 'status', rows, 'donut'),
            self._by('Department', 'department', rows, 'bar'),
            table_section(
                header='Leave Requests',
                columns=self._columns(),
                rows=rows,
                totals={'days': 'sum'},
                empty_text='No leave request overlaps this period.',
            ),
            note_section(
                'A request is listed when its dates overlap the period, not only when '
                'they fall inside it — otherwise the leave somebody is on right now, '
                'which started before the window and ends after it, would be missing.\n\n'
                'Days are the whole request\'s, including any part outside the window, '
                'and are the figure the leave module itself computed when the request '
                'was saved: whether weekends and holidays count is a per-leave-type '
                'setting, so the number is not the span between the two dates.\n\n'
                'Pending and Approved both commit the organisation to an absence; only '
                'Approved has deducted from a balance.',
                header='How to read this',
            ),
        ]
        return {
            'company': company,
            'sub_title': self.ctx.info(params)['Period'],
            'sections': sections,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows):
        by_status = {}
        for row in rows:
            by_status[row['status']] = by_status.get(row['status'], 0) + 1
        days = sum(row['days'] for row in rows)
        open_days = sum(row['days'] for row in rows if row['status'] in OPEN_STATUSES)
        return [
            card('Requests', len(rows), fmt=FMT_INT, color='primary',
                 excel_formula='=COUNTA({employee_code})'),
            card('Leave Days', days, fmt=FMT_INT, excel_sum='days'),
            card('Days Committed', open_days, fmt=FMT_INT, color='info'),
            card('Pending', by_status.get('Pending', 0), fmt=FMT_INT,
                 color='warning' if by_status.get('Pending') else None),
            card('Approved', by_status.get('Approved', 0), fmt=FMT_INT, color='success'),
            card('Rejected', by_status.get('Rejected', 0), fmt=FMT_INT),
            card('Cancelled', by_status.get('Cancelled', 0), fmt=FMT_INT),
        ]

    @staticmethod
    def _columns():
        return [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
            column('employee_name', 'Employee', FMT_TEXT, width=1.7),
            column('department', 'Department', FMT_TEXT, width=1.3),
            column('leave_type', 'Leave Type', FMT_TEXT, width=1.2),
            column('start', 'From', FMT_DATE, width=0.9),
            column('end', 'To', FMT_DATE, width=0.9),
            column('days', 'Days', FMT_INT, width=0.5),
            column('status', 'Status', FMT_TEXT, width=0.8),
            column('applied_on', 'Applied', FMT_DATE, width=0.9),
            column('return_date', 'Returns', FMT_DATE, width=0.9),
            column('replacement', 'Replacement', FMT_TEXT, width=1.4),
            column('reason', 'Reason', FMT_TEXT, width=2.0),
        ]

    @staticmethod
    def _row(request):
        employee = request.employee
        replacement = request.replacement_employee
        return {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'location': getattr(employee.employee_working_location, 'name', '') or '—',
            'leave_type': request.leave_policy.leave_type,
            'paid': 'Paid' if request.leave_policy.is_paid else 'Unpaid',
            'start': request.leave_start_date,
            'end': request.leave_end_date,
            'days': request.leave_days or 0,
            'status': request.status,
            'applied_on': request.created_at.date() if request.created_at else None,
            'return_date': request.return_date,
            'replacement': (replacement.employee_full_name() if replacement else ''),
            'reason': (request.leave_reason or '').strip(),
        }

    @staticmethod
    def _by(label, key, rows, kind):
        groups = {}
        for row in rows:
            entry = groups.setdefault(row[key], {'name': row[key], 'requests': 0, 'days': 0})
            entry['requests'] += 1
            entry['days'] += row['days']
        ordered = sorted(groups.values(), key=lambda entry: -entry['days'])[:15]
        return breakdown_section(
            header=f'By {label}',
            rows=ordered,
            columns=[
                column('name', label, FMT_TEXT, width=1.8),
                column('requests', 'Requests', FMT_INT,
                       excel_agg=countif('name', key)),
                column('days', 'Days', FMT_INT, excel_agg=sumif('name', key, 'days')),
            ],
            chart=chart(kind, 'name', 'days', title=f'Leave days by {label.lower()}'),
            share_column='days',
            empty_text='No leave request overlaps this period.',
        )

    def _policy_label(self, policy_id):
        if policy_id is None:
            return 'All leave types'
        from service_leave_management.models import CompanyLeavePolicy
        policy = CompanyLeavePolicy.objects.filter(pk=policy_id).first()
        return policy.leave_type if policy else str(policy_id)
