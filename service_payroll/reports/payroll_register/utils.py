"""
Payroll Register — every employee in one run, earnings and deductions, end to end.

The definitive record of what a payroll run paid. It replaces the hand-rolled reportlab
export that sent its PDF as an attachment, so the register is now previewed on screen
before it is downloaded, and its Excel twin is generated from the same section list rather
than from a second layout that could drift from it.

**The figures and deduction columns are the payroll sheet's** (``sheet_layout``, through
``pr.sheets_for``): Total Monthly Salary is Monthly Salary + Total Benefits, the deduction
columns are the sheet's attendance and Other Deductions columns in the order payroll
applies them, Advance carrying every family's arrears, and each row adds across to Net
Payable — the same lines the payroll export's Summary of Salary prints.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BasePayrollRunReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, info_section, note_section,
    table_section, to_decimal,
)
from ..base import payroll_records as pr

#: Identity columns, before the money.
BASE_COLUMNS = [
    column('employee', 'Employee', width=1.6),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.1),
    column('location', 'Location', align='center', width=0.7),
]

#: The earnings side. Tax Top-up is added only when some row has one.
EARNING_COLUMNS = [
    column('base_salary', 'Monthly Salary', FMT_MONEY, width=1.0),
    column('allowances', 'Allowances', FMT_MONEY, width=0.95),
    column('overtime', 'Overtime', FMT_MONEY, width=0.9),
    column('bonuses', 'Bonuses', FMT_MONEY, width=0.9),
]
TAX_TOP_UP_COLUMN = column('tax_top_up', 'Tax Top-up', FMT_MONEY, width=0.9)
GROSS_COLUMNS = [
    # Monthly Salary + Total Benefits: the figure Total Deductions and Net Payable
    # reconcile against.
    column('gross_salary', 'Total Monthly Salary', FMT_MONEY, width=1.0),
    # Gross less the unearned attendance deductions (absence, half days, unpaid leave,
    # unrecorded and not-employed days - not the late penalty). Informational.
    column('earned_gross', 'Gross Salary', FMT_MONEY, width=1.0),
]

TRAILING_COLUMNS = [
    column('total_deductions', 'Total Deductions', FMT_MONEY, width=1.1),
    column('net_salary', 'Net Payable', FMT_MONEY, width=1.0),
    column('status', 'Paid', align='center', width=0.6),
]


class PayrollRegisterReport(BasePayrollRunReport):
    REPORT_NAME = 'Payroll Register'
    SHEET_TITLE = 'Register'

    def build(self, params):
        run = self.ctx.resolve_payroll_run(params, required=True)
        records, labels = pr.records_for(run=run, params=params, ctx=self.ctx)
        records = list(records)

        sheets = pr.sheets_for(records)
        lines = pr.deduction_lines(sheets.values())
        rows = [self._row(record, sheets[record.pk], lines) for record in records]

        paid = [record for record in records if record.is_paid]

        earning_columns = list(EARNING_COLUMNS)
        if any(row['tax_top_up'] for row in rows):
            earning_columns.append(TAX_TOP_UP_COLUMN)
        columns = (BASE_COLUMNS + earning_columns + GROSS_COLUMNS
                   + [column(f'ded_{index}', label, FMT_MONEY, width=0.95)
                      for index, (_key, _group, label, _value) in enumerate(lines)]
                   + TRAILING_COLUMNS)

        sum_totals = {key: 'sum' for key in
                      ['base_salary', 'allowances', 'overtime', 'bonuses', 'tax_top_up',
                       'gross_salary', 'earned_gross', 'total_deductions', 'net_salary']
                      + [f'ded_{index}' for index in range(len(lines))]}

        def total(key):
            return sum((row[key] for row in rows), ZERO)

        sections = [
            cards_section([
                card('Employees', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Monthly Salary', fmt_number(total('gross_salary')), 'info',
                     excel_sum='gross_salary', fmt=FMT_MONEY),
                card('Gross Salary', fmt_number(total('earned_gross')), 'info',
                     excel_sum='earned_gross', fmt=FMT_MONEY),
                card('Total Deductions', fmt_number(total('total_deductions')), 'danger',
                     excel_sum='total_deductions', fmt=FMT_MONEY),
                card('Net Payable', fmt_number(total('net_salary')), 'success',
                     excel_sum='net_salary', fmt=FMT_MONEY),
                card('Disbursed', fmt_int(len(paid)),
                     'success' if len(paid) == len(rows) else 'warning', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(run.company),
                'payroll_run': run.run_name,
                'pay_period': run.pay_period.period_name,
                'period_dates': self.ctx.period_label(
                    run.pay_period.start_date, run.pay_period.end_date),
                'run_status': run.status,
                'locations': ', '.join(loc.name for loc in run.location.all()) or '—',
                'department': labels['department'],
                'designation': labels['designation'],
                **self.ctx.record_filter_labels(params),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_location(rows))

        sections.append(table_section(
            'Payroll Detail', columns, rows, totals=sum_totals,
            empty_text='No payroll record matches these filters for this run.'))

        sections.append(note_section(
            'Figures are the payroll sheet\'s. Total Monthly Salary is Monthly Salary plus '
            'every benefit; the deduction columns follow it in the order payroll applies '
            'them — attendance (absent, late, unrecorded), then TDS, Mess Fooding, other '
            'regular deductions, Loan and Advance — and add up to Total Deductions, so '
            'each row reads Total Monthly Salary less Total Deductions equals Net Payable. '
            'TDS, Mess Fooding and Loan show this month\'s amount; arrears carried in from '
            'earlier periods, of any kind, are recovered within the Advance column, as on '
            'the payroll sheet. When a salary cannot cover everything, the deductions that '
            'run last go short and are carried forward. '
            'Gross Salary is Total Monthly Salary less the salary the attendance did not earn (absence, '
            'half days, unpaid leave, unrecorded and not-employed days); the late penalty '
            'is a deduction from earned pay, so it is not taken off Gross Salary.',
            header='Notes'))

        return {
            'company': run.company,
            'sub_title': f'{run.run_name} — {run.pay_period.period_name}',
            'sections': sections,
        }

    def _row(self, record, sheet, lines):
        row = pr.employee_row(record)
        row.update({
            'base_salary': pr.money(sheet['monthly_salary']),
            'allowances': self._sum_blob(record.allowances),
            'overtime': self._sum_blob(record.overtime),
            'bonuses': self._sum_blob(record.bonuses),
            'tax_top_up': self._sum_blob(record.remaining_amount_after_company_tax_policy),
            'gross_salary': pr.money(pr.monthly_total(sheet)),
            'earned_gross': pr.money(record.earned_gross),
            'total_deductions': pr.money(pr.deductions_total(sheet)),
            'net_salary': pr.money(pr.net_payable(sheet)),
            'status': 'Yes' if record.is_paid else 'No',
        })
        for index, (_key, _group, _label, value) in enumerate(lines):
            row[f'ded_{index}'] = pr.money(value(sheet))
        return row

    @staticmethod
    def _sum_blob(blob):
        return pr.money(sum((to_decimal(value) for value in (blob or {}).values()), ZERO))

    @staticmethod
    def _by_location(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(
                row['location'], {'location': row['location'], 'headcount': 0,
                                  'gross': ZERO, 'earned_gross': ZERO,
                                  'deductions': ZERO, 'net': ZERO})
            bucket['headcount'] += 1
            bucket['gross'] += row['gross_salary']
            bucket['earned_gross'] += row['earned_gross']
            bucket['deductions'] += row['total_deductions']
            bucket['net'] += row['net_salary']

        return breakdown_section(
            'By Location',
            sorted(buckets.values(), key=lambda bucket: -bucket['net']),
            [column('location', 'Location', width=1.4),
             column('headcount', 'Employees', FMT_INT, width=0.8),
             column('gross', 'Total Monthly Salary', FMT_MONEY, width=1.0),
             column('earned_gross', 'Gross Salary', FMT_MONEY, width=1.0),
             column('deductions', 'Total Deductions', FMT_MONEY, width=1.0),
             column('net', 'Net Payable', FMT_MONEY, width=1.0)],
            chart=chart('bar', 'location', 'net', title='Net Payable by Location'),
            share_column='net',
            totals={'headcount': 'sum', 'gross': 'sum', 'earned_gross': 'sum',
                    'deductions': 'sum', 'net': 'sum'})
