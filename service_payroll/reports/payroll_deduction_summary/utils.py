"""
Deduction Summary — what came out of payroll, by family and by description.

The lines are the payroll sheet's (``pr.deduction_lines``): attendance, then TDS, Mess
Fooding, each other regular deduction, Loan and Advance, in the order payroll applies them,
with every family's carried arrears recovered within Advance — the same lines as the
payroll export's Summary of Salary. That order is the business rule and not a presentation
choice: when a salary cannot cover everything, the deduction that runs last is the one that
goes short and gets carried into next month.

Both halves of the arrears position are also shown separately — what this period
*recovered* against earlier shortfalls, and what it *raised* because this period could not
collect in full.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BasePayrollRunReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, info_section, note_section,
    table_section,
)
from ..base import payroll_records as pr
from ...utils.utils_payroll import summary

DETAIL_COLUMNS = [
    column('family', 'Group', width=1.3),
    column('description', 'Deduction', width=2.0),
    column('employees', 'Employees', FMT_INT, align='center', width=0.9),
    column('amount', 'Amount', FMT_MONEY, width=1.2),
    column('average', 'Average', FMT_MONEY, width=1.1),
]


class PayrollDeductionSummaryReport(BasePayrollRunReport):
    REPORT_NAME = 'Payroll Deduction Summary'
    SHEET_TITLE = 'Deductions'

    def build(self, params):
        run = self.ctx.resolve_payroll_run(params, required=False)
        period = None if run else self.ctx.resolve_pay_period(params, required=True)
        scope = run or period

        records, labels = pr.records_for(run=run, period=period, params=params)
        records = list(records)

        sheets = list(pr.sheets_for(records).values())
        rows = self._rows(sheets)
        total = sum(map(pr.deductions_total, sheets), ZERO)

        recovered = sum(map(pr.carried_total, sheets), ZERO)
        raised = summary.sum_json_field(
            records, 'outstanding_deductions_for_current_month')

        sections = [
            cards_section([
                card('Employees', fmt_int(len(records)), 'primary', fmt=FMT_INT),
                card('Total Deducted', fmt_number(total), 'danger',
                     excel_sum='amount', fmt=FMT_MONEY),
                card('Arrears Recovered', fmt_number(recovered), 'success', fmt=FMT_MONEY),
                card('Arrears Raised', fmt_number(raised),
                     'warning' if raised else 'muted', fmt=FMT_MONEY),
            ]),
            info_section({
                'company': self.ctx.company_label(
                    run.company if run else period.company),
                'scope': (f'Payroll run: {run.run_name}' if run
                          else f'Pay period: {period.period_name} (all runs)'),
                'pay_period': (run.pay_period if run else period).period_name,
                'department': labels['department'],
                'designation': labels['designation'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_family(rows))

        sections.append(table_section(
            'Deduction Detail', DETAIL_COLUMNS, rows,
            totals={'amount': 'sum'},
            empty_text='Nothing was deducted for these filters.'))

        sections.append(note_section(
            'Deductions are listed as on the payroll sheet, in the order payroll applies '
            'them. When a salary cannot cover every deduction, the ones that run last are '
            'short-paid and the remainder is carried into the next period — so this order '
            'determines who goes short, not merely how the page reads. '
            'TDS, Mess Fooding and Loan show this month\'s amount; arrears carried in from '
            'earlier periods, of any kind, are recovered within Advance, as on the sheet. '
            '"Arrears Recovered" is that carried part — already inside Advance, not on top '
            'of it; "Arrears Raised" is what this period could not collect and pushed '
            'forward. They move in opposite directions and are never netted here.',
            header='Notes'))

        return {
            'company': run.company if run else period.company,
            'sub_title': (run.run_name if run else period.period_name),
            'sections': sections,
        }

    @staticmethod
    def _rows(sheets):
        rows = []
        for _key, group, label, value in pr.deduction_lines(sheets):
            amounts = [value(sheet) for sheet in sheets]
            amount = sum(amounts, ZERO)
            if amount == ZERO:
                continue
            headcount = sum(1 for each in amounts if each != ZERO)
            rows.append({
                'family': group,
                'description': label,
                'employees': headcount,
                'amount': pr.money(amount),
                'average': pr.money(amount / headcount) if headcount else ZERO,
            })
        return rows

    @staticmethod
    def _by_family(detail_rows):
        rows = [{'family': row['description'], 'amount': row['amount']}
                for row in detail_rows]
        return breakdown_section(
            'By Deduction (in the order payroll applies them)', rows,
            [column('family', 'Deduction', width=1.6),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'family', 'amount', title='Deductions by Type'),
            share_column='amount',
            totals={'amount': 'sum'})
