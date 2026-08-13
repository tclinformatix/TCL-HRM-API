"""
Loan Exposure & Affordability — who is over-lent.

Aggregates by *employee*, not by loan: someone holding three small loans is the
risk the per-loan reports hide. For each borrower it measures the combined
monthly installment against monthly salary, and combined outstanding as a
multiple of it.

Where an employee has no active salary assignment both ratios are reported as
blank rather than zero. A fabricated 0% reads as "comfortably within limits",
which is the opposite of what an unknown salary means.
"""

from ...models import EmployeeLoan
from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseLoanReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_int, fmt_number,
    info_section, note_section, table_section, to_decimal,
)
from ..base.filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)
from ..base.recovery import (
    EXPOSURE_MULTIPLE_THRESHOLD, INSTALLMENT_BURDEN_THRESHOLD,
    LOAN_OPEN_STATUSES, affordability, monthly_gross_map,
)

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.7),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.2),
    column('designation', 'Designation', width=1.2),
    column('loans', 'Loans', FMT_INT, width=0.55),
    column('monthly_gross', 'Monthly Salary', FMT_MONEY, width=1.0),
    column('installment', 'Monthly Installment', FMT_MONEY, width=1.05),
    column('installment_pct', '% of Salary', FMT_PERCENT, width=0.8,
           formula='=IF({monthly_gross}=0,"",{installment}/{monthly_gross}*100)'),
    column('outstanding', 'Outstanding', FMT_MONEY, width=1.0),
    column('exposure_multiple', 'Salary Multiple', FMT_NUMBER, width=0.85,
           formula='=IF({monthly_gross}=0,"",{outstanding}/{monthly_gross})'),
    column('flags', 'Flags', align='center', width=1.0),
]


class LoanExposureReport(BaseLoanReport):
    REPORT_NAME = 'Loan Exposure and Affordability'
    SHEET_TITLE = 'Loan Exposure'
    IS_LANDSCAPE = True

    def build(self, params):
        company = self.ctx.resolve_company(params, required=True)
        only_over = self.ctx.resolve_flag(params, 'only_over_threshold')

        queryset = (EmployeeLoan.objects
                    .filter(status__in=LOAN_OPEN_STATUSES, remaining_balance__gt=0)
                    .select_related(*EMPLOYEE_SELECT_RELATED, 'loan_type'))
        queryset = self.ctx.scope(queryset, company)

        loan_type = self.ctx.resolve_loan_type(params)
        if loan_type:
            queryset = queryset.filter(loan_type=loan_type)
        queryset, labels = apply_workforce_filters(queryset, params)

        loans = list(queryset)
        gross = monthly_gross_map({loan.employee_id for loan in loans})

        rows = self._by_employee(loans, gross)
        if only_over:
            rows = [row for row in rows if row['flags'] != '—']
        rows.sort(key=lambda row: row['outstanding'], reverse=True)

        outstanding = sum((row['outstanding'] for row in rows), ZERO)
        installment = sum((row['installment'] for row in rows), ZERO)
        over_installment = sum(1 for row in rows if row['over_installment'])
        over_exposure = sum(1 for row in rows if row['over_exposure'])
        unknown_salary = sum(1 for row in rows if row['monthly_gross'] is None)

        sections = [
            cards_section([
                card('Borrowers', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Outstanding', fmt_number(outstanding), 'danger',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Monthly Deduction', fmt_number(installment), 'info',
                     excel_sum='installment', fmt=FMT_MONEY),
                card(f'Installment > {int(INSTALLMENT_BURDEN_THRESHOLD * 100)}% of Salary',
                     fmt_int(over_installment), 'warning', fmt=FMT_INT),
                card(f'Outstanding > {int(EXPOSURE_MULTIPLE_THRESHOLD)}x Salary',
                     fmt_int(over_exposure), 'danger', fmt=FMT_INT),
                card('Salary Unknown', fmt_int(unknown_salary), 'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'loan_type': loan_type.loan_name if loan_type else 'All loan types',
                'department': labels['department'],
                'designation': labels['designation'],
                'shown': ('Over-threshold borrowers only' if only_over
                          else 'All borrowers with an open loan'),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._rollup(rows, 'department', 'Department', 'By Department'))
            sections.append(self._rollup(rows, 'designation', 'Designation', 'By Designation'))

        sections.append(table_section(
            'Exposure by Employee', DETAIL_COLUMNS, rows,
            totals={'outstanding': 'sum', 'installment': 'sum', 'loans': 'sum'},
            empty_text='No employee holds an open loan for the selected filters.'))

        sections.append(note_section(
            f'Monthly Salary is the employee\'s active salary assignment (custom '
            f'base salary, else the structure\'s base salary). Allowances are '
            f'excluded deliberately — they vary per payroll run, and including a '
            f'projection of them would make every ratio look safer than what '
            f'payroll actually deducts against. A row is flagged when the combined '
            f'installment exceeds {int(INSTALLMENT_BURDEN_THRESHOLD * 100)}% of '
            f'monthly salary, or combined outstanding exceeds '
            f'{int(EXPOSURE_MULTIPLE_THRESHOLD)}x it. Where no active salary '
            f'assignment exists both ratios are left blank rather than shown as '
            f'zero.',
            header='How affordability is measured'))

        return {
            'company': company,
            'sub_title': ('Over-threshold borrowers' if only_over
                          else 'All borrowers with an open loan'),
            'sections': sections,
        }

    @staticmethod
    def _by_employee(loans, gross):
        """One row per borrower — three small loans is the risk a per-loan view hides."""
        buckets = {}
        for loan in loans:
            bucket = buckets.get(loan.employee_id)
            if bucket is None:
                bucket = buckets[loan.employee_id] = {
                    **employee_facts(loan.employee),
                    'loans': 0, 'installment': ZERO, 'outstanding': ZERO,
                }
            bucket['loans'] += 1
            bucket['installment'] += to_decimal(loan.installment_amount)
            bucket['outstanding'] += to_decimal(loan.remaining_balance)

        rows = []
        for employee_id, bucket in buckets.items():
            position = affordability(bucket['installment'], bucket['outstanding'],
                                     gross.get(employee_id))
            flags = []
            if position['over_installment']:
                flags.append('Installment')
            if position['over_exposure']:
                flags.append('Exposure')
            rows.append({
                **bucket,
                'monthly_gross': position['monthly_gross'],
                'installment_pct': position['installment_pct'],
                'exposure_multiple': position['exposure_multiple'],
                'over_installment': position['over_installment'],
                'over_exposure': position['over_exposure'],
                'flags': ' + '.join(flags) if flags else '—',
            })
        return rows

    @staticmethod
    def _rollup(rows, key, label, header):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row[key], {
                key: row[key], 'people': 0, 'installment': ZERO,
                'outstanding': ZERO, 'flagged': 0})
            bucket['people'] += 1
            bucket['installment'] += row['installment']
            bucket['outstanding'] += row['outstanding']
            if row['flags'] != '—':
                bucket['flagged'] += 1
        ordered = sorted(buckets.values(), key=lambda b: b['outstanding'], reverse=True)
        if len(ordered) > 12:
            tail = ordered[12:]
            ordered = ordered[:12] + [{
                key: f'Other ({len(tail)})',
                'people': sum(b['people'] for b in tail),
                'installment': sum((b['installment'] for b in tail), ZERO),
                'outstanding': sum((b['outstanding'] for b in tail), ZERO),
                'flagged': sum(b['flagged'] for b in tail),
            }]
        # No excel_agg here: the rollup groups by employee-level rows that the
        # detail table also carries, but a folded "Other" row would break a
        # SUMIF — so this section stays literal in the workbook too.
        return breakdown_section(
            header, ordered,
            [column(key, label, width=1.4),
             column('people', 'Borrowers', FMT_INT, width=0.7),
             column('installment', 'Monthly Deduction', FMT_MONEY, width=1.0),
             column('outstanding', 'Outstanding', FMT_MONEY, width=1.0),
             column('flagged', 'Flagged', FMT_INT, width=0.6)],
            chart=chart('bar', key, 'outstanding', title=f'Outstanding by {label}'),
            share_column='outstanding',
            totals={'people': 'sum', 'installment': 'sum', 'outstanding': 'sum',
                    'flagged': 'sum'})
