"""
Payroll Register — every employee in one run, earnings and deductions, end to end.

The definitive record of what a payroll run paid. It replaces the hand-rolled reportlab
export that sent its PDF as an attachment, so the register is now previewed on screen
before it is downloaded, and its Excel twin is generated from the same section list rather
than from a second layout that could drift from it.

**The deduction columns are in the order the engine applied them** — recovered from the
line items, because ``jsonb`` does not preserve key order. The previous export sorted them
alphabetically, so the printed register and the record sheet it came from disagreed column
for column, and reconciling one against the other meant hunting for each column by name.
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

#: The earnings side, which is fixed — unlike deductions, whose columns are configuration.
EARNING_COLUMNS = [
    column('base_salary', 'Base Salary', FMT_MONEY, width=1.0),
    column('allowances', 'Allowances', FMT_MONEY, width=0.95),
    column('overtime', 'Overtime', FMT_MONEY, width=0.9),
    column('bonuses', 'Bonuses', FMT_MONEY, width=0.9),
    column('gross_salary', 'Total Monthly Salary', FMT_MONEY, width=1.0),
    # Gross less the unearned attendance deductions (absence, half days, unpaid leave,
    # unrecorded and not-employed days - not the late penalty). Informational: Gross stays
    # the figure Total Deductions and Net Pay reconcile against.
    column('earned_gross', 'Earned Gross', FMT_MONEY, width=1.0),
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
        records, labels = pr.records_for(run=run, params=params)
        records = list(records)

        deduction_keys = pr.deduction_columns(run=run)
        rows = [self._row(record, deduction_keys) for record in records]
        totals = pr.totals_for(records)

        paid = [record for record in records if record.is_paid]

        columns = (BASE_COLUMNS + EARNING_COLUMNS
                   + [column(f'ded_{index}', key, FMT_MONEY, width=0.95)
                      for index, key in enumerate(deduction_keys)]
                   + TRAILING_COLUMNS)

        sum_totals = {key: 'sum' for key in
                      ['base_salary', 'allowances', 'overtime', 'bonuses', 'gross_salary',
                       'earned_gross', 'total_deductions', 'net_salary']
                      + [f'ded_{index}' for index in range(len(deduction_keys))]}

        sections = [
            cards_section([
                card('Employees', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Monthly Salary', fmt_number(totals['total_gross_pay']), 'info',
                     excel_sum='gross_salary', fmt=FMT_MONEY),
                card('Earned Gross', fmt_number(totals['total_earned_gross']), 'info',
                     excel_sum='earned_gross', fmt=FMT_MONEY),
                card('Total Deductions', fmt_number(totals['total_deductions']), 'danger',
                     excel_sum='total_deductions', fmt=FMT_MONEY),
                card('Net Payable', fmt_number(totals['total_net_pay']), 'success',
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
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_location(rows))

        sections.append(table_section(
            'Payroll Detail', columns, rows, totals=sum_totals,
            empty_text='No payroll record matches these filters for this run.'))

        sections.append(note_section(
            'Deduction columns appear in the order payroll applies them — attendance, '
            'regular deductions, tax, loan recovery, advance recovery, then the recovery '
            'of arrears carried in from earlier periods. That order is the business rule: '
            'when a salary cannot cover everything, the deductions that run last are the '
            'ones that go short and are carried forward. '
            'Total Deductions includes attendance; the record sheet\'s "Total" column '
            'deliberately does not, because attendance nets into Total Income instead. '
            'Earned Gross is Total Monthly Salary less the salary the attendance did not earn (absence, '
            'half days, unpaid leave, unrecorded and not-employed days); the late penalty '
            'is a deduction from earned pay, so it is not taken off Earned Gross.',
            header='Notes'))

        return {
            'company': run.company,
            'sub_title': f'{run.run_name} — {run.pay_period.period_name}',
            'sections': sections,
        }

    def _row(self, record, deduction_keys):
        row = pr.employee_row(record)
        row.update({
            'base_salary': pr.money(record.base_salary),
            'allowances': self._sum_blob(record.allowances),
            'overtime': self._sum_blob(record.overtime),
            'bonuses': self._sum_blob(record.bonuses),
            'gross_salary': pr.money(record.gross_salary),
            'earned_gross': pr.money(record.earned_gross),
            'total_deductions': pr.money(record.total_deductions),
            'net_salary': pr.money(record.net_salary),
            'status': 'Yes' if record.is_paid else 'No',
        })
        for index, key in enumerate(deduction_keys):
            row[f'ded_{index}'] = pr.money(pr.deduction_amount(record, key))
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
             column('earned_gross', 'Earned Gross', FMT_MONEY, width=1.0),
             column('deductions', 'Total Deductions', FMT_MONEY, width=1.0),
             column('net', 'Net Payable', FMT_MONEY, width=1.0)],
            chart=chart('bar', 'location', 'net', title='Net Payable by Location'),
            share_column='net',
            totals={'headcount': 'sum', 'gross': 'sum', 'earned_gross': 'sum',
                    'deductions': 'sum', 'net': 'sum'})
