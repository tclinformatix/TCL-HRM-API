"""
Leave Balance — entitlement, carry-forward, used and available, per employee
per leave type, for one year.

``Available`` is ``EmployeeLeaveBalance.get_available_balance()``, called on the
model. It is not recomputed here, and that matters: the rule is different for
three families of policy and only the model knows which a given row belongs to.

    earned leave   the stored ``leave_balance``, which a Celery task accrues
    special leave  ``entitlement - used``, with no carry-forward
    everything else ``entitlement + carry_forward - used``

Reimplementing the third and applying it to all three — the obvious mistake —
would overstate every earned-leave balance by the whole annual entitlement.

**A missing row is not a zero balance.** ``EmployeeLeaveBalance`` rows are
created on demand: the first time an employee applies for a leave type, or when
the year rolls over for someone who had a row last year. So an employee with no
row for a policy has simply never touched it, and what that is worth depends on
the policy family — full entitlement for an ordinary or special leave type,
nothing at all for earned leave, which starts at zero and accrues. Rather than
guess, the report counts those pairs, names them, and says which of the two they
are.
"""

from django.core.exceptions import ValidationError

from hr_reports import (
    FMT_INT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card, cards_section,
    chart, column, info_section, note_section, table_section,
)
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance


def _family(policy):
    if policy.include_earned_leave:
        return 'Earned'
    if policy.is_special_leave:
        return 'Special'
    return 'Standard'


class LeaveBalanceReport(BaseWorkforceReport):
    REPORT_NAME = 'Leave Balance'
    SHEET_TITLE = 'Leave Balance'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        year = self.ctx.year(params)

        policies = list(CompanyLeavePolicy.objects.filter(
            company__in=self.ctx.analytics.scoped_company_ids, is_active=True,
        ).order_by('company_id', 'leave_type'))

        policy_id = self.ctx._int(params, 'leave_policy')
        if policy_id is not None:
            policies = [policy for policy in policies if policy.pk == policy_id]
            if not policies:
                raise ValidationError('That leave type is not available for this company.')

        balances = (
            EmployeeLeaveBalance.objects
            .filter(employee__in=employees, year=year,
                    leave_policy__in=policies)
            .select_related('employee', 'employee__employee_department',
                            'employee__employee_working_location', 'leave_policy')
            .order_by('employee_id', 'leave_policy__leave_type')
        )

        rows = [self._row(balance) for balance in balances]
        rows.sort(key=lambda row: (row['employee_code'], row['leave_type']))

        unopened = self._unopened(employees, policies, balances)

        sections = [
            cards_section(self._cards(rows, unopened)),
            info_section(self.ctx.info(params, period=False, extra={
                'Year': str(year),
                'Leave Type': (policies[0].leave_type if policy_id is not None
                               else 'All active leave types'),
            })),
            self._by_type(rows),
            table_section(
                header=f'Balances for {year}',
                columns=self._columns(),
                rows=rows,
                totals={'entitlement': 'sum', 'carry_forward': 'sum',
                        'used': 'sum', 'available': 'sum'},
                empty_text=f'No leave balance has been opened for {year} '
                           'for these employees.',
            ),
            breakdown_section(
                header='Balances Not Yet Opened',
                rows=unopened['rows'],
                columns=[
                    column('leave_type', 'Leave Type', FMT_TEXT, width=1.6),
                    column('family', 'Policy Family', FMT_TEXT, width=1.0),
                    column('employees', 'Employees With No Row', FMT_INT),
                    column('meaning', 'What that means', FMT_TEXT, width=2.6),
                ],
                empty_text='Every employee has a row for every active leave type.',
            ),
            note_section(self._note(year), header='How to read this'),
        ]
        return {
            'company': company,
            'sub_title': f'As at year {year}',
            'sections': sections,
            'is_landscape': True,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows, unopened):
        return [
            card('Balance Records', len(rows), fmt=FMT_INT, color='primary'),
            card('Employees', len({row['employee_code'] for row in rows}), fmt=FMT_INT),
            card('Days Entitled', sum(row['entitlement'] for row in rows), fmt=FMT_INT),
            card('Days Carried Forward', sum(row['carry_forward'] for row in rows),
                 fmt=FMT_INT),
            card('Days Used', sum(row['used'] for row in rows), fmt=FMT_INT,
                 color='info', excel_sum='used'),
            card('Days Available', sum(row['available'] for row in rows), fmt=FMT_INT,
                 color='success', excel_sum='available'),
            card('Rows Not Yet Opened', unopened['total'], fmt=FMT_INT,
                 color='warning' if unopened['total'] else None),
        ]

    @staticmethod
    def _columns():
        return [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
            column('employee_name', 'Employee', FMT_TEXT, width=1.8),
            column('department', 'Department', FMT_TEXT, width=1.3),
            column('leave_type', 'Leave Type', FMT_TEXT, width=1.4),
            column('family', 'Family', FMT_TEXT, width=0.8),
            column('paid', 'Paid', FMT_TEXT, width=0.7),
            column('entitlement', 'Entitled', FMT_INT, width=0.7),
            column('carry_forward', 'Carried Fwd', FMT_INT, width=0.8),
            column('used', 'Used', FMT_INT, width=0.6),
            column('available', 'Available', FMT_INT, width=0.8),
        ]

    @staticmethod
    def _row(balance):
        employee = balance.employee
        policy = balance.leave_policy
        return {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'leave_type': policy.leave_type,
            'family': _family(policy),
            'paid': 'Paid' if policy.is_paid else 'Unpaid',
            'entitlement': policy.leave_days_per_year or 0,
            # The carry-forward the balance rule actually applies, not the stored
            # column: special leave keeps a value there but never spends it, so the
            # raw figure would not reconcile against Available in that row.
            'carry_forward': balance.get_applied_carry_forward(),
            'used': balance.total_used_days or 0,
            # The model's own rule, per policy family. Never re-derived.
            'available': balance.get_available_balance(),
        }

    @staticmethod
    def _by_type(rows):
        groups = {}
        for row in rows:
            entry = groups.setdefault(row['leave_type'], {
                'leave_type': row['leave_type'], 'family': row['family'],
                'employees': 0, 'used': 0, 'available': 0,
            })
            entry['employees'] += 1
            entry['used'] += row['used']
            entry['available'] += row['available']
        ordered = sorted(groups.values(), key=lambda entry: -entry['available'])
        return breakdown_section(
            header='By Leave Type',
            rows=ordered,
            columns=[
                column('leave_type', 'Leave Type', FMT_TEXT, width=1.6),
                column('family', 'Family', FMT_TEXT, width=0.9),
                column('employees', 'Employees', FMT_INT),
                column('used', 'Days Used', FMT_INT),
                column('available', 'Days Available', FMT_INT),
            ],
            chart=chart('bar', 'leave_type', 'available',
                        title='Days available by leave type'),
            empty_text='No balances to summarise.',
        )

    @staticmethod
    def _unopened(employees, policies, balances):
        """
        (employee, policy) pairs with no row for the year.

        Counted rather than invented. What an absent row is worth depends on the
        policy family, and the two answers are opposite ends of the range.
        """
        held = {(balance.employee_id, balance.leave_policy_id) for balance in balances}
        by_company = {}
        for employee in employees:
            by_company.setdefault(employee.employee_company_id, []).append(employee)

        rows = []
        total = 0
        for policy in policies:
            members = by_company.get(policy.company_id, [])
            missing = sum(1 for employee in members
                          if (employee.pk, policy.pk) not in held)
            if not missing:
                continue
            total += missing
            family = _family(policy)
            if family == 'Earned':
                meaning = ('Nothing accrued yet — earned leave starts at zero and is '
                           'accrued by a scheduled task.')
            else:
                meaning = (f'Never used — the full {policy.leave_days_per_year}-day '
                           'entitlement is untouched.')
            rows.append({'leave_type': policy.leave_type, 'family': family,
                         'employees': missing, 'meaning': meaning})
        rows.sort(key=lambda row: -row['employees'])
        return {'rows': rows, 'total': total}

    @staticmethod
    def _note(year):
        return (
            'Available is the leave module\'s own figure, taken from the balance '
            'record rather than recomputed. The rule differs by policy family: '
            'earned leave carries an accrued balance, special leave is entitlement '
            'less used with no carry-forward, and every other type is entitlement '
            'plus carry-forward less used.\n\n'
            f'A balance record is created the first time an employee touches a leave '
            f'type, so an employee with no row for {year} has not used that type this '
            'year. That is not a zero balance, and the table above it says what each '
            'absent row is actually worth.\n\n'
            'Days are whole days throughout: the leave module stores entitlement, '
            'usage and balance as integers.'
        )
