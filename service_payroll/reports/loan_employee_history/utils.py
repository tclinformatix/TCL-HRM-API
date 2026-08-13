"""
Employee Loan History — every loan one person has ever held.

The borrower's file: total lifetime borrowing, what is still open, and a
per-loan conduct verdict (Cleared / Running / In Arrears) computed from the
same arrears maths the Arrears report uses, so the two can never disagree about
whether someone is behind.

This is the view an approver wants beside a new application, and it is also what
the loan application document's prior-loan block is built from.
"""

from ...models import EmployeeLoan
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseLoanReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_int, fmt_number,
    fmt_percent, info_section, note_section, table_section, to_decimal,
)
from ..base.recovery import (
    LOAN_DISBURSED_STATUSES, LOAN_OPEN_STATUSES, loan_arrears, loan_conduct,
    monthly_gross_map, periods_for_company, skipped_employee_ids_by_period,
)

DETAIL_COLUMNS = [
    column('loan_type', 'Loan Type', width=1.3),
    column('purpose', 'Purpose', width=0.9),
    column('loan_date', 'Loan Date', FMT_DATE, width=0.9),
    column('principal', 'Principal', FMT_MONEY, width=1.0),
    column('rate', 'Rate %', FMT_PERCENT, width=0.6),
    column('installment', 'Installment', FMT_MONEY, width=0.95),
    column('terms', 'Terms', align='center', width=0.6),
    column('recovered', 'Recovered', FMT_MONEY, width=1.0),
    column('outstanding', 'Outstanding', FMT_MONEY, width=1.0),
    column('recovered_pct', '% Recovered', FMT_PERCENT, width=0.8,
           formula='=IF({principal}=0,0,{recovered}/{principal}*100)'),
    column('status', 'Status', align='center', width=0.8),
    column('conduct', 'Conduct', align='center', width=0.85),
]


class LoanEmployeeHistoryReport(BaseLoanReport):
    REPORT_NAME = 'Employee Loan History'
    SHEET_TITLE = 'Loan History'
    IS_LANDSCAPE = False

    def build(self, params):
        employee = self.ctx.resolve_employee(params, required=True)
        company = employee.employee_company
        include_settled = self.ctx.resolve_flag(params, 'include_settled')

        queryset = (EmployeeLoan.objects.filter(employee=employee)
                    .select_related('loan_type').order_by('-loan_date'))
        if not include_settled:
            queryset = queryset.filter(status__in=LOAN_DISBURSED_STATUSES)

        loans = list(queryset)
        periods = periods_for_company(company) if company else []
        skips = skipped_employee_ids_by_period(company) if company else {}
        as_of = periods[-1].start_date if periods else None

        rows = []
        in_arrears = 0
        for loan in loans:
            position = loan_arrears(loan, periods, as_of, skips)
            if position['in_arrears']:
                in_arrears += 1
            principal = to_decimal(loan.loan_amount)
            recovered = to_decimal(loan.total_paid)
            rows.append({
                'loan_type': loan.loan_type.loan_name,
                'purpose': loan.get_purpose_display() if loan.purpose else '—',
                'loan_date': loan.loan_date,
                'principal': principal,
                'rate': to_decimal(loan.interest_rate),
                'installment': to_decimal(loan.installment_amount),
                'terms': f'{loan.total_installments}',
                'recovered': recovered,
                'outstanding': to_decimal(loan.remaining_balance),
                'recovered_pct': float(recovered / principal * 100) if principal else 0.0,
                'status': loan.get_status_display(),
                'conduct': loan_conduct(loan, position),
                'reason': loan.reason or '',
            })

        borrowed = sum((row['principal'] for row in rows), ZERO)
        recovered = sum((row['recovered'] for row in rows), ZERO)
        outstanding = sum((row['outstanding'] for row in rows), ZERO)
        installment = sum((to_decimal(loan.installment_amount) for loan in loans
                           if loan.status in LOAN_OPEN_STATUSES), ZERO)
        open_count = sum(1 for loan in loans if loan.status in LOAN_OPEN_STATUSES)

        gross = monthly_gross_map({employee.pk}).get(employee.pk)
        burden = (fmt_percent(float(installment / gross * 100))
                  if gross and gross > ZERO else 'Salary unknown')

        sections = [
            cards_section([
                card('Loans Taken', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Borrowed', fmt_number(borrowed), 'info',
                     excel_sum='principal', fmt=FMT_MONEY),
                card('Total Recovered', fmt_number(recovered), 'success',
                     excel_sum='recovered', fmt=FMT_MONEY),
                card('Currently Outstanding', fmt_number(outstanding),
                     'danger' if outstanding else 'success',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Open Loans', fmt_int(open_count), 'warning', fmt=FMT_INT),
                card('In Arrears', fmt_int(in_arrears),
                     'danger' if in_arrears else 'success', fmt=FMT_INT),
            ]),
            info_section({
                'employee': self.ctx.employee_label(employee),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'designation': getattr(employee.employee_designation, 'title', '') or '—',
                'company': self.ctx.company_label(company),
                'monthly_salary': fmt_number(gross) if gross else 'Not assigned',
                'monthly_loan_deduction': fmt_number(installment),
                'deduction_as_share_of_salary': burden,
                'shown': ('All loans, including settled and rejected'
                          if include_settled else 'Disbursed loans only'),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_conduct(rows))

        sections.append(table_section(
            'Loan History', DETAIL_COLUMNS, rows,
            totals={'principal': 'sum', 'recovered': 'sum', 'outstanding': 'sum'},
            empty_text='This employee has never held a loan.'))

        reasons = [row for row in rows if row['reason']]
        if reasons:
            sections.append(table_section(
                'Stated Reasons',
                [column('loan_date', 'Loan Date', FMT_DATE, width=0.8),
                 column('loan_type', 'Loan Type', width=1.0),
                 column('reason', 'Reason Given', width=3.5)],
                reasons, serial=False))

        sections.append(note_section(
            'Conduct is derived from the same arrears calculation as the Arrears '
            'report: Cleared for a completed loan, In Arrears when the genuine '
            'shortfall is at least one installment, Running otherwise. Pay periods '
            'on which payroll deliberately skipped the deduction do not count '
            'against the borrower.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': self.ctx.employee_label(employee),
            'sections': sections,
        }

    @staticmethod
    def _by_conduct(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['conduct'], {
                'conduct': row['conduct'], 'loans': 0,
                'principal': ZERO, 'outstanding': ZERO})
            bucket['loans'] += 1
            bucket['principal'] += row['principal']
            bucket['outstanding'] += row['outstanding']
        ordered = sorted(buckets.values(), key=lambda b: b['principal'], reverse=True)
        return breakdown_section(
            'Repayment Conduct', ordered,
            [column('conduct', 'Conduct', width=1.2),
             column('loans', 'Loans', FMT_INT, width=0.6),
             column('principal', 'Borrowed', FMT_MONEY, width=1.0),
             column('outstanding', 'Outstanding', FMT_MONEY, width=1.0)],
            chart=chart('donut', 'conduct', 'principal', title='Borrowing by Conduct'),
            share_column='principal',
            totals={'loans': 'sum', 'principal': 'sum', 'outstanding': 'sum'})
