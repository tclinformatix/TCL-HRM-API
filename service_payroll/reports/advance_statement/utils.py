"""
Salary Advance Statement — one advance, end to end.

Terms, the recovery ledger to date, and the expected schedule for what remains.
Kept separate from the loan statement rather than mirrored: an advance has no
loan type, no interest split on its ledger rows (``AdvanceRecovery`` records a
single ``amount_recovered`` where ``LoanRepayment`` splits principal from
interest), and its recovery anchor is a pay period rather than a date — three
differences across a short report, which is more than a shared body would
usefully absorb.
"""

from django.core.exceptions import ValidationError

from system_manager.utils.private_user_data import PrivateUserData

from ...models import AdvanceRecovery, PayPeriod, SalaryAdvance
from ..base import (
    FMT_DATE, FMT_MONEY, FMT_PERCENT, BaseAdvanceReport, ZERO, card,
    cards_section, column, fmt_number, fmt_percent, info_section, note_section,
    table_section, to_decimal,
)
from ..base.recovery import (
    ADVANCE_OPEN_STATUSES, advance_anchor, advance_arrears, periods_for_company,
)

LEDGER_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=1.0),
    column('pay_period', 'Pay Period', width=1.8),
    column('amount', 'Amount Recovered', FMT_MONEY, width=1.2),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.2),
    column('remarks', 'Remarks', width=1.8),
]

SCHEDULE_COLUMNS = [
    column('pay_period', 'Pay Period', width=1.8),
    column('payment_date', 'Payment Date', FMT_DATE, width=1.1),
    column('installment', 'Recovery Due', FMT_MONEY, width=1.2),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.2),
]


class AdvanceStatementReport(BaseAdvanceReport):
    REPORT_NAME = 'Salary Advance Statement'
    SHEET_TITLE = 'Advance Statement'
    IS_LANDSCAPE = False

    def build(self, params):
        advance = self._resolve_advance(params)
        employee = advance.employee
        company = employee.employee_company

        principal = to_decimal(advance.advance_amount)
        recovered = to_decimal(advance.total_recovered)
        outstanding = to_decimal(advance.remaining_balance)

        ledger, ledger_total = self._ledger(advance)
        periods = periods_for_company(company) if company else []
        position = advance_arrears(advance, periods,
                                   periods[-1].start_date if periods else None)
        schedule, schedule_total = self._schedule(advance, company)

        sections = [
            cards_section([
                card('Advance Amount', fmt_number(principal), 'primary', fmt=FMT_MONEY),
                card('Recovered', fmt_number(recovered), 'success', fmt=FMT_MONEY),
                card('Outstanding', fmt_number(outstanding),
                     'danger' if outstanding else 'success', fmt=FMT_MONEY),
                card('% Recovered',
                     fmt_percent(float(recovered / principal * 100) if principal else 0),
                     'info', fmt=FMT_PERCENT),
                card('Installments',
                     f'{len(ledger)} / {advance.recovery_installments}', 'muted'),
                card('Status', advance.get_status_display(),
                     'danger' if position['in_arrears'] else 'info'),
            ]),
            info_section({
                'employee': self.ctx.employee_label(employee),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'designation': getattr(employee.employee_designation, 'title', '') or '—',
                'company': self.ctx.company_label(company),
                'purpose': (advance.get_purpose_display() if advance.purpose else '—'),
                'advance_date': advance.advance_date,
                'recovery_starts': (advance.recovery_start_period.period_name
                                    if advance.recovery_start_period_id else '—'),
                'recovery_from': advance_anchor(advance),
                'installment_amount': fmt_number(advance.installment_amount),
                'recovery_installments': advance.recovery_installments,
                'status': advance.get_status_display(),
                'approved_by': (advance.approved_by.employee_full_name()
                                if advance.approved_by else 'Not approved'),
                'generated_by': self.ctx.generated_by(),
            }, header='Advance Terms'),
        ]

        if advance.reason:
            sections.append(note_section(advance.reason,
                                         header="Applicant's Stated Reason"))

        if position['in_arrears']:
            sections.append(info_section({
                'expected_to_date': fmt_number(position['expected']),
                'recovered_to_date': fmt_number(position['recovered']),
                'shortfall': fmt_number(position['shortfall']),
                'periods_behind': position['periods_behind'],
                'ageing': position['ageing_bucket'],
            }, header='Recovery Position'))

        sections.append(table_section(
            'Recovery Ledger', LEDGER_COLUMNS, ledger, totals={'amount': 'sum'},
            empty_text='No recovery has been recorded against this advance yet.'))

        sections.append(table_section(
            'Expected Remaining Schedule', SCHEDULE_COLUMNS, schedule,
            totals={'installment': 'sum'},
            empty_text=('Nothing remains to be recovered on this advance.'
                        if outstanding <= ZERO else
                        'No future pay periods are defined for this company, so the '
                        'remaining schedule cannot be projected.')))

        sections.append(note_section(
            f'Recovered to date is {fmt_number(ledger_total)} across '
            f'{len(ledger)} recorded recovery(ies). The remaining schedule projects '
            f'{fmt_number(schedule_total)} across the company\'s next pay periods, '
            f'with the final period taking the remainder rather than a full '
            f'installment. Payroll always recovers a salary advance, so there is no '
            f'skip allowance in this projection.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': (f'{employee.employee_full_name()} ({employee.employee_id}) — '
                          f'Advance #{advance.pk}'),
            'sections': sections,
        }

    def _resolve_advance(self, params):
        advance_id = (params.get('advance_id') or '').strip()
        if not advance_id:
            raise ValidationError("'advance_id' is required for this report.")
        advance = (SalaryAdvance.objects
                   .select_related('employee', 'employee__employee_company',
                                   'employee__employee_department',
                                   'employee__employee_designation',
                                   'recovery_start_period', 'approved_by')
                   .filter(pk=advance_id).first())
        if advance is None:
            raise ValidationError(f"Salary advance '{advance_id}' does not exist.")
        if advance.employee.employee_company_id:
            PrivateUserData.can_action(
                self.request, advance.employee.employee_company_id,
                message='You do not have permission to report on this advance.')
        return advance

    @staticmethod
    def _ledger(advance):
        recoveries = (AdvanceRecovery.objects.filter(advance=advance)
                      .select_related('pay_period').order_by('recovery_date', 'pk'))
        balance = to_decimal(advance.advance_amount)
        rows, total = [], ZERO
        for recovery in recoveries:
            amount = to_decimal(recovery.amount_recovered)
            balance -= amount
            total += amount
            rows.append({
                'date': recovery.recovery_date,
                'pay_period': (recovery.pay_period.period_name
                               if recovery.pay_period else '—'),
                'amount': amount,
                'balance_after': balance if balance > ZERO else ZERO,
                'remarks': recovery.remarks or '',
            })
        return rows, total

    @staticmethod
    def _schedule(advance, company):
        remaining = to_decimal(advance.remaining_balance)
        installment = to_decimal(advance.installment_amount)
        if (remaining <= ZERO or installment <= ZERO or not company
                or advance.status not in ADVANCE_OPEN_STATUSES):
            return [], ZERO

        # Cap at the installments actually left, so a company with a long
        # pay-period calendar cannot produce a schedule longer than the advance.
        needed = int(-(-remaining // installment))
        periods = list(PayPeriod.objects.filter(company=company)
                       .exclude(status='CLOSED').order_by('start_date')[:needed])

        rows, total = [], ZERO
        balance = remaining
        for period in periods:
            if balance <= ZERO:
                break
            amount = min(installment, balance)
            balance -= amount
            total += amount
            rows.append({'pay_period': period.period_name,
                         'payment_date': period.payment_date,
                         'installment': amount, 'balance_after': balance})
        return rows, total
