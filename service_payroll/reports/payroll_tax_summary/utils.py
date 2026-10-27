"""
Tax Summary — tax withheld per employee, and the rolled-up position.

Replaces ``_export_tax_report_pdf`` / ``_export_tax_report_excel``. Reports the effective
rate against **Total Income** rather than gross, because attendance deductions come off
before tax is applied — comparing tax to gross would understate every rate on the page and
would not reconcile against the record sheet.

Tax may legitimately be zero for an employee: the run may have tax calculation disabled, or
the employee may fall under the first bracket. Those rows are kept and shown as zero rather
than filtered out, so the headcount here matches the register's.
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BasePayrollRunReport, ZERO, breakdown_section,
    card, cards_section, chart, column, fmt_int, fmt_number, info_section,
    note_section, table_section, to_decimal,
)
from ..base import payroll_records as pr
from ...utils.utils_payroll import summary
from ...utils.utils_payroll.deductions.ordering import TAX_FAMILY

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.7),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.2),
    column('location', 'Location', align='center', width=0.8),
    column('gross_salary', 'Total Monthly Salary', FMT_MONEY, width=1.0),
    column('total_income', 'Total Income', FMT_MONEY, width=1.1),
    column('tax', 'Tax Withheld', FMT_MONEY, width=1.1),
    column('effective_rate', 'Effective Rate', FMT_PERCENT, width=1.0),
]


class PayrollTaxSummaryReport(BasePayrollRunReport):
    REPORT_NAME = 'Payroll Tax Summary'
    SHEET_TITLE = 'Tax'

    def build(self, params):
        run = self.ctx.resolve_payroll_run(params, required=False)
        period = None if run else self.ctx.resolve_pay_period(params, required=True)

        records, labels = pr.records_for(run=run, period=period, params=params)
        records = list(records)

        sheets = pr.sheets_for(records)
        rows = [self._row(record, sheets[record.pk]) for record in records]
        total_tax = sum((row['tax'] for row in rows), ZERO)
        total_income = sum((row['total_income'] for row in rows), ZERO)
        taxed = [row for row in rows if row['tax'] > ZERO]

        sections = [
            cards_section([
                card('Employees', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Employees Taxed', fmt_int(len(taxed)), 'info', fmt=FMT_INT),
                card('Tax Withheld', fmt_number(total_tax), 'danger',
                     excel_sum='tax', fmt=FMT_MONEY),
                card('Effective Rate',
                     f'{(total_tax / total_income * 100):.2f}%' if total_income else '—',
                     'warning', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': self.ctx.company_label(
                    run.company if run else period.company),
                'scope': (f'Payroll run: {run.run_name}' if run
                          else f'Pay period: {period.period_name} (all runs)'),
                'pay_period': (run.pay_period if run else period).period_name,
                'department': labels['department'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_component(records))
            sections.append(self._by_department(rows))

        sections.append(table_section(
            'Tax Detail', DETAIL_COLUMNS, rows,
            totals={'gross_salary': 'sum', 'total_income': 'sum', 'tax': 'sum'},
            empty_text='No payroll record matches these filters.'))

        sections.append(note_section(
            'The effective rate is tax over Total Income, not over Total Monthly Salary: attendance '
            'deductions come off before tax is applied, so measuring against that would '
            'understate every rate here and would not reconcile against the record sheet. '
            'A zero-tax row is kept rather than dropped — the run may have tax calculation '
            'disabled, or the employee may fall inside the first bracket — so this report '
            'and the register always agree on headcount.',
            header='Notes'))

        return {
            'company': run.company if run else period.company,
            'sub_title': (run.run_name if run else period.period_name),
            'sections': sections,
        }

    @staticmethod
    def _row(record, sheet):
        row = pr.employee_row(record)
        income = pr.total_income(record)
        tax = sum((to_decimal(value)
                   for value in (record.tax_deductions or {}).values()), ZERO)
        row.update({
            'gross_salary': pr.money(pr.monthly_total(sheet)),
            'total_income': pr.money(income),
            'tax': pr.money(tax),
            'effective_rate': (float(tax / income * 100) if income > ZERO else 0.0),
        })
        return row

    @staticmethod
    def _by_component(records):
        """Each tax line the engine wrote, in case a company runs more than one."""
        breakdown = summary.breakdown_json_field(
            records, summary.DEDUCTION_FIELD_BY_FAMILY[TAX_FAMILY])
        rows = [{'component': description, 'amount': pr.money(amount)}
                for description, amount in breakdown.items() if amount != ZERO]
        return breakdown_section(
            'By Tax Component', sorted(rows, key=lambda row: -row['amount']),
            [column('component', 'Component', width=1.8),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'component', 'amount', title='Tax by Component'),
            share_column='amount', totals={'amount': 'sum'},
            empty_text='No tax was withheld for these filters.')

    @staticmethod
    def _by_department(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(
                row['department'],
                {'department': row['department'], 'headcount': 0,
                 'income': ZERO, 'tax': ZERO})
            bucket['headcount'] += 1
            bucket['income'] += row['total_income']
            bucket['tax'] += row['tax']

        return breakdown_section(
            'By Department', sorted(buckets.values(), key=lambda b: -b['tax']),
            [column('department', 'Department', width=1.6),
             column('headcount', 'Employees', FMT_INT, width=0.8),
             column('income', 'Total Income', FMT_MONEY, width=1.1),
             column('tax', 'Tax Withheld', FMT_MONEY, width=1.1)],
            chart=chart('bar', 'department', 'tax', title='Tax by Department'),
            share_column='tax',
            totals={'headcount': 'sum', 'income': 'sum', 'tax': 'sum'})
