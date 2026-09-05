"""
Leave Liability — what the unused leave on the books would cost to pay out.

Two rules decide this report, and neither of them was invented for it.

**Only earned leave is encashable.** ``CompanyLeavePolicy`` has exactly one
policy per company with ``include_earned_leave=True`` (the model's own ``clean``
enforces the uniqueness), and ``EncashmentRequest`` can only ever be raised
against it. No other leave type in this system converts to money on any path —
not on resignation, not at year end. So the liability of a standard or special
leave balance is not "small" or "unmodelled": it is zero, and the report says so
rather than quietly valuing every leave type and inflating the number.

**The per-day rate is the company's own.** It comes from
``EncashmentUtils.fetch_employee_salary_per_day`` — the same helper that decides
what an approved encashment actually pays. Its rule is the employee's salary
amount divided by 30 where ``PayrollSettings.use_fixed_30_days`` is set (Bangladesh
labour practice), otherwise by the number of days in the *current calendar
month*, rounded half-up to a whole unit. Deriving a rate here instead — gross
over 30, say — would produce a liability that disagreed with the cheque.

Three limitations follow from reusing that helper rather than replacing it, and
all three are printed on the report:

* the rate is computed against **today's** month, so a run in a 31-day month and
  a run in a 28-day month value the same balance differently where the fixed-30
  setting is off;
* an employee with no salary structure has no rate at all, and is listed
  unvalued rather than valued at zero;
* ``encashment_policy`` caps the **share of a balance** one request may encash
  (it is a percentage, despite the name reading like a rate). The report shows
  the full balance's value, which is the accounting liability, and the capped
  amount beside it, which is what could actually be claimed today.
"""

from decimal import Decimal

from hr_reports import (
    FMT_INT, FMT_MONEY, FMT_TEXT, BaseWorkforceReport, breakdown_section, card,
    cards_section, chart, column, info_section, note_section, table_section,
)
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
from service_leave_management.utils.utils_encashment_funcs import EncashmentUtils

ZERO = Decimal('0')


class LeaveLiabilityReport(BaseWorkforceReport):
    REPORT_NAME = 'Leave Liability'
    SHEET_TITLE = 'Leave Liability'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        year = self.ctx.year(params)

        policies = {
            policy.company_id: policy
            for policy in CompanyLeavePolicy.objects.filter(
                company__in=self.ctx.analytics.scoped_company_ids,
                is_active=True, include_earned_leave=True,
            )
        }
        if not policies:
            return self._no_policy(company, params, year)

        balances = list(
            EmployeeLeaveBalance.objects
            .filter(employee__in=employees, year=year,
                    leave_policy__in=policies.values())
            .select_related('employee', 'employee__employee_department',
                            'employee__employee_working_location', 'leave_policy')
        )

        encashment = EncashmentUtils(self.ctx.request)
        rows = [self._row(balance, encashment) for balance in balances]
        rows = [row for row in rows if row['days'] > 0]
        rows.sort(key=lambda row: -(row['value'] or ZERO))

        valued = [row for row in rows if row['value'] is not None]
        unvalued = [row for row in rows if row['value'] is None]

        sections = [
            cards_section(self._cards(rows, valued, unvalued)),
            info_section(self.ctx.info(params, period=False, extra={
                'Year': str(year),
                'Leave Type': ', '.join(sorted(
                    {policy.leave_type for policy in policies.values()})),
                'Rate Basis': self._rate_basis(policies),
            })),
            self._by_department(valued),
            table_section(
                header='Encashable Balance by Employee',
                columns=self._columns(),
                rows=rows,
                totals={'days': 'sum', 'value': 'sum', 'claimable_value': 'sum'},
                empty_text='No employee holds an encashable leave balance.',
            ),
            note_section(self._note(policies, unvalued), header='How this is valued'),
        ]
        return {
            'company': company,
            'sub_title': f'Encashable leave as at year {year}',
            'sections': sections,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows, valued, unvalued):
        total = sum((row['value'] for row in valued), ZERO)
        claimable = sum((row['claimable_value'] for row in valued
                         if row['claimable_value'] is not None), ZERO)
        return [
            card('Employees With a Balance', len(rows), fmt=FMT_INT, color='primary'),
            card('Encashable Days', sum(row['days'] for row in rows), fmt=FMT_INT,
                 excel_sum='days'),
            card('Liability', total, fmt=FMT_MONEY, color='danger', excel_sum='value'),
            card('Claimable Today', claimable, fmt=FMT_MONEY, color='warning',
                 excel_sum='claimable_value'),
            card('Employees Without a Rate', len(unvalued), fmt=FMT_INT,
                 color='warning' if unvalued else None),
        ]

    @staticmethod
    def _columns():
        return [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
            column('employee_name', 'Employee', FMT_TEXT, width=1.8),
            column('department', 'Department', FMT_TEXT, width=1.4),
            column('leave_type', 'Leave Type', FMT_TEXT, width=1.2),
            column('days', 'Days', FMT_INT, width=0.6),
            column('rate', 'Per Day', FMT_MONEY, width=1.0),
            column('value', 'Liability', FMT_MONEY, width=1.2,
                   formula='={days}*{rate}'),
            column('claimable_days', 'Claimable Days', FMT_INT, width=0.9),
            column('claimable_value', 'Claimable Value', FMT_MONEY, width=1.2,
                   formula='={claimable_days}*{rate}'),
            column('note', 'Note', FMT_TEXT, width=1.8),
        ]

    def _row(self, balance, encashment):
        employee = balance.employee
        policy = balance.leave_policy
        days = balance.leave_balance or 0
        rate = self._rate(encashment, employee)

        # `encashment_policy` is a percentage cap on how much of the balance one
        # request may encash, despite the field name. Floored to whole days,
        # which is what the serializer's own eligibility check does.
        cap = policy.encashment_policy or ZERO
        claimable_days = int((Decimal(days) * cap) / Decimal(100)) if cap else 0
        claimable_days = min(claimable_days, days)

        return {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'location': getattr(employee.employee_working_location, 'name', '') or '—',
            'leave_type': policy.leave_type,
            'days': days,
            'rate': rate,
            'value': None if rate is None else Decimal(days) * rate,
            'claimable_days': claimable_days,
            'claimable_value': None if rate is None else Decimal(claimable_days) * rate,
            'note': ('No salary structure — cannot be valued' if rate is None
                     else f'Up to {cap:g}% of the balance per request'),
        }

    @staticmethod
    def _rate(encashment, employee):
        """
        The company's own per-day rate, or ``None``.

        ``fetch_employee_salary_per_day`` swallows every failure into a bare
        ``except`` and returns a DRF ``Response`` object from it — so an employee
        with no salary structure, or one whose structure resolves to a null
        amount, comes back as something that is not a number at all. Multiplying
        that by a day count would raise; treating it as zero would report a real
        liability as nil. It is reported as unvalued instead.
        """
        try:
            rate = encashment.fetch_employee_salary_per_day(employee)
        except Exception:
            return None
        if isinstance(rate, Decimal):
            return rate if rate > 0 else None
        if isinstance(rate, (int, float)) and not isinstance(rate, bool):
            return Decimal(str(rate)) if rate > 0 else None
        return None

    @staticmethod
    def _by_department(rows):
        groups = {}
        for row in rows:
            entry = groups.setdefault(row['department'], {
                'department': row['department'], 'employees': 0,
                'days': 0, 'value': ZERO,
            })
            entry['employees'] += 1
            entry['days'] += row['days']
            entry['value'] += row['value']
        ordered = sorted(groups.values(), key=lambda entry: -entry['value'])[:15]
        return breakdown_section(
            header='By Department',
            rows=ordered,
            columns=[
                column('department', 'Department', FMT_TEXT, width=1.8),
                column('employees', 'Employees', FMT_INT),
                column('days', 'Days', FMT_INT),
                column('value', 'Liability', FMT_MONEY),
            ],
            chart=chart('bar', 'department', 'value', title='Liability by department'),
            share_column='value',
            empty_text='Nothing could be valued.',
        )

    @staticmethod
    def _rate_basis(policies):
        from service_payroll.models import PayrollSettings

        settings = PayrollSettings.objects.filter(
            company__in=[policy.company_id for policy in policies.values()],
        )
        fixed = [s.use_fixed_30_days for s in settings]
        if fixed and all(fixed):
            return 'Salary ÷ 30 days'
        if fixed and not any(fixed):
            return 'Salary ÷ days in the current calendar month'
        return 'Mixed across companies — see the note'

    def _no_policy(self, company, params, year):
        """No encashable policy configured. Say that, rather than reporting nil."""
        return {
            'company': company,
            'sub_title': f'Encashable leave as at year {year}',
            'sections': [
                info_section(self.ctx.info(params, period=False,
                                           extra={'Year': str(year)})),
                note_section(
                    'No active leave type in this scope is marked as earned leave, and '
                    'earned leave is the only type this system can encash. There is '
                    'therefore no leave liability to report — not an unmeasured one, '
                    'and not a nil one: no leave balance here converts to money on any '
                    'path the system implements.\n\n'
                    'If that is wrong, the leave type that should be encashable needs '
                    '"include earned leave" set on its company leave policy.',
                    header='Nothing to value',
                ),
            ],
        }

    @staticmethod
    def _note(policies, unvalued):
        unvalued_note = (
            '' if not unvalued else
            f'\n\n{len(unvalued)} employee(s) hold a balance but have no salary '
            'structure assigned, so no per-day rate exists for them. They are listed '
            'with a blank value rather than a zero — their liability is unknown, not nil.'
        )
        caps = sorted({f'{policy.encashment_policy:g}%' for policy in policies.values()})
        return (
            'Only earned leave is encashable in this system, so only earned-leave '
            'balances carry a liability. Standard and special leave do not convert to '
            'money on any path the leave module implements.\n\n'
            'The per-day rate is the one an approved encashment is actually paid at: '
            'the employee\'s salary amount divided by 30 where the company uses the '
            'fixed 30-day month, otherwise by the number of days in the current '
            'calendar month. Because that divisor follows today\'s month rather than '
            'the reporting date, the same balance can value differently in a 28-day '
            'month than in a 31-day one wherever the fixed-30 setting is off.\n\n'
            f'Claimable Value applies the policy cap ({", ".join(caps)} of the balance '
            'per request) and is what an employee could ask for today. Liability is the '
            'whole balance and is the figure that belongs in the accounts.'
            + unvalued_note
        )
