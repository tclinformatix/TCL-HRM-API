"""
Loan Statement — one loan, end to end.

Terms at the top, the repayment ledger to date, then the expected schedule for
what remains, so a borrower or an approver can see the whole agreement on one
portrait sheet.

Fixes the legacy statement's filename collision in passing: it named the file
``{employee_full_name}_Loan_Statement.pdf`` with no company and no loan id, so
two loans for the same employee overwrote each other on download. The engine's
``build_report_filename`` includes the company and a timestamp, and the loan
reference is in the sub-title.
"""

from ...models import EmployeeLoan, LoanRepayment
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseLoanReport, ZERO, card,
    cards_section, column, fmt_number, fmt_percent, info_section, note_section,
    table_section, to_decimal,
)
from ..base.recovery import (
    LOAN_OPEN_STATUSES, default_as_of, future_periods, loan_anchor, loan_arrears, periods_for_company,
    skipped_employee_ids_by_period,
)

LEDGER_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=1.0),
    column('pay_period', 'Pay Period', width=1.6),
    column('amount', 'Amount Paid', FMT_MONEY, width=1.1),
    column('principal', 'Principal', FMT_MONEY, width=1.0),
    column('interest', 'Interest', FMT_MONEY, width=1.0),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.1),
    column('remarks', 'Remarks', width=1.6),
]

SCHEDULE_COLUMNS = [
    column('pay_period', 'Pay Period', width=1.8),
    column('payment_date', 'Payment Date', FMT_DATE, width=1.1),
    column('installment', 'Installment Due', FMT_MONEY, width=1.2),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.2),
]


class LoanStatementReport(BaseLoanReport):
    REPORT_NAME = 'Loan Statement'
    SHEET_TITLE = 'Loan Statement'
    IS_LANDSCAPE = False   # a single agreement reads better in portrait

    def build(self, params):
        loan = self._resolve_loan(params)
        employee = loan.employee
        company = employee.employee_company

        principal = to_decimal(loan.loan_amount)
        paid = to_decimal(loan.total_paid)
        outstanding = to_decimal(loan.remaining_balance)

        ledger, ledger_total = self._ledger(loan)
        periods = periods_for_company(company)
        skips = skipped_employee_ids_by_period(company)
        position = loan_arrears(loan, periods,
                                default_as_of(company), skips)
        schedule, schedule_total = self._schedule(loan, company)

        installments_paid = loan.installments_paid
        sections = [
            cards_section([
                card('Principal', fmt_number(principal), 'primary', fmt=FMT_MONEY),
                card('Recovered', fmt_number(paid), 'success', fmt=FMT_MONEY),
                card('Outstanding', fmt_number(outstanding),
                     'danger' if outstanding else 'success', fmt=FMT_MONEY),
                card('% Recovered',
                     fmt_percent(float(paid / principal * 100) if principal else 0),
                     'info', fmt=FMT_PERCENT),
                card('Installments',
                     f'{installments_paid} / {loan.total_installments}', 'muted'),
                card('Status', loan.get_status_display(),
                     'danger' if position['in_arrears'] else 'info'),
            ]),
            info_section({
                'employee': self.ctx.employee_label(employee),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'designation': getattr(employee.employee_designation, 'title', '') or '—',
                'company': self.ctx.company_label(company),
                'loan_type': loan.loan_type.loan_name,
                'purpose': loan.get_purpose_display() if loan.purpose else '—',
                'loan_date': loan.loan_date,
                'recovery_from': loan_anchor(loan),
                'interest_rate': f'{loan.interest_rate}%',
                'installment_amount': fmt_number(loan.installment_amount),
                'total_installments': loan.total_installments,
                'status': loan.get_status_display(),
                'approved_by': (loan.approved_by.employee_full_name()
                                if loan.approved_by else 'Not approved'),
                'generated_by': self.ctx.generated_by(),
            }, header='Loan Terms'),
        ]

        if loan.reason:
            sections.append(note_section(loan.reason, header='Applicant\'s Stated Reason'))

        if position['in_arrears'] or position['skip_periods']:
            sections.append(info_section({
                'expected_to_date': fmt_number(position['expected']),
                'recovered_to_date': fmt_number(position['recovered']),
                'shortfall': fmt_number(position['shortfall']),
                'periods_behind': position['periods_behind'],
                'payroll_skipped_periods': position['skip_periods'],
                'genuine_periods_behind': position['genuine_periods'],
                'ageing': position['ageing_bucket'],
            }, header='Recovery Position'))

        sections.append(table_section(
            'Repayment Ledger', LEDGER_COLUMNS, ledger,
            totals={'amount': 'sum', 'principal': 'sum', 'interest': 'sum'},
            empty_text='No repayment has been recorded against this loan yet.'))

        sections.append(table_section(
            'Expected Remaining Schedule', SCHEDULE_COLUMNS, schedule,
            totals={'installment': 'sum'}, serial=True,
            empty_text=('Nothing remains to be recovered on this loan.'
                        if outstanding <= ZERO else
                        'No future pay periods are defined for this company, so the '
                        'remaining schedule cannot be projected.')))

        sections.append(note_section(
            f'Recovered to date is {fmt_number(ledger_total)} across '
            f'{len(ledger)} recorded repayment(s). The remaining schedule '
            f'projects {fmt_number(schedule_total)} across the company\'s next pay '
            f'periods, with the final period taking the remainder rather than a '
            f'full installment. It assumes no early settlement and no payroll run '
            f'that skips this deduction.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': (f'{employee.employee_full_name()} ({employee.employee_id}) — '
                          f'{loan.loan_type.loan_name} #{loan.pk}'),
            'sections': sections,
        }

    def _resolve_loan(self, params):
        from django.core.exceptions import ValidationError
        from system_manager.utils.private_user_data import PrivateUserData

        loan_id = (params.get('loan_id') or '').strip()
        if not loan_id:
            raise ValidationError("'loan_id' is required for this report.")
        loan = (EmployeeLoan.objects
                .select_related('employee', 'employee__employee_company',
                                'employee__employee_department',
                                'employee__employee_designation',
                                'loan_type', 'approved_by')
                .filter(pk=loan_id).first())
        if loan is None:
            raise ValidationError(f"Loan '{loan_id}' does not exist.")
        if loan.employee.employee_company_id:
            PrivateUserData.can_action(
                self.request, loan.employee.employee_company_id,
                message='You do not have permission to report on this loan.')
        return loan

    @staticmethod
    def _ledger(loan):
        """Repayments oldest-first, with the balance running down after each."""
        repayments = (LoanRepayment.objects.filter(loan=loan)
                      .select_related('pay_period').order_by('repayment_date', 'pk'))
        balance = to_decimal(loan.loan_amount)
        rows, total = [], ZERO
        for repayment in repayments:
            amount = to_decimal(repayment.amount_paid)
            # The balance is principal; interest paid does not reduce it.
            balance -= to_decimal(repayment.principal_amount)
            total += amount
            rows.append({
                'date': repayment.repayment_date,
                'pay_period': (repayment.pay_period.period_name
                               if repayment.pay_period
                               else 'Direct payment' if repayment.source == 'SETTLEMENT'
                               else '—'),
                'amount': amount,
                'principal': to_decimal(repayment.principal_amount),
                'interest': to_decimal(repayment.interest_amount),
                'balance_after': balance if balance > ZERO else ZERO,
                'remarks': repayment.remarks or '',
            })
        return rows, total

    @staticmethod
    def _schedule(loan, company):
        """Project the remaining installments over the company's open pay periods."""
        remaining = to_decimal(loan.remaining_balance)
        installment = to_decimal(loan.installment_amount)
        if remaining <= ZERO or installment <= ZERO or loan.status not in LOAN_OPEN_STATUSES:
            return [], ZERO

        # Cap the projection at the number of installments actually left, so a
        # company with a long pay-period calendar does not produce a schedule
        # longer than the loan.
        needed = int(-(-remaining // installment))
        periods = future_periods(company, needed)

        rows, total = [], ZERO
        balance = remaining
        for period in periods:
            if balance <= ZERO:
                break
            amount = min(installment, balance)
            balance -= amount
            total += amount
            rows.append({
                'pay_period': period.period_name,
                'payment_date': period.payment_date,
                'installment': amount,
                'balance_after': balance,
            })
        return rows, total
