"""
Deduction Summary — what came out of payroll, by family and by description.

Driven entirely by ``DEDUCTION_FAMILY_ORDER``, so the families appear in the order the
waterfall applies them rather than alphabetically or by size. That order is the business
rule and not a presentation choice: when a salary cannot cover everything, the family that
runs last is the one that goes short and gets carried into next month. A summary that
reorders them describes a payroll nobody ran.

Reports both halves of the arrears position separately — what this period *recovered*
against earlier shortfalls, and what it *raised* because this period could not collect in
full. A single "outstanding" figure conflates two opposite movements.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BasePayrollRunReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, info_section, note_section,
    table_section,
)
from ..base import payroll_records as pr
from ...utils.utils_payroll import summary
from ...utils.utils_payroll.deductions.ordering import DEDUCTION_FAMILY_ORDER

FAMILY_LABELS = {
    'attendance_deductions': 'Attendance',
    'regular_deductions': 'Regular Deductions',
    'tax_deductions': 'Tax',
    'loan_deductions': 'Loan Recovery',
    'advance_deductions': 'Advance Recovery',
    'outstanding_deductions': 'Arrears Recovered',
}

DETAIL_COLUMNS = [
    column('family', 'Family', width=1.3),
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

        family_totals = summary.deduction_totals(records)
        rows = self._rows(records, family_totals)
        total = sum(family_totals.values(), ZERO)

        recovered = summary.sum_json_field(records, 'outstanding_deductions')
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
            sections.append(self._by_family(family_totals))

        sections.append(table_section(
            'Deduction Detail', DETAIL_COLUMNS, rows,
            totals={'amount': 'sum'},
            empty_text='Nothing was deducted for these filters.'))

        sections.append(note_section(
            'Families are listed in the order payroll applies them. When a salary cannot '
            'cover every deduction, the families that run last are short-paid and the '
            'remainder is carried into the next period — so this order determines who goes '
            'short, not merely how the page reads. '
            '"Arrears Recovered" is money collected in this period against earlier '
            'shortfalls; "Arrears Raised" is what this period could not collect and pushed '
            'forward. They move in opposite directions and are never netted here.',
            header='Notes'))

        return {
            'company': run.company if run else period.company,
            'sub_title': (run.run_name if run else period.period_name),
            'sections': sections,
        }

    def _rows(self, records, family_totals):
        rows = []
        for family in DEDUCTION_FAMILY_ORDER:
            field = summary.DEDUCTION_FIELD_BY_FAMILY[family]
            breakdown = summary.breakdown_json_field(records, field)
            for description, amount in breakdown.items():
                if amount == ZERO:
                    continue
                headcount = sum(
                    1 for record in records
                    if description in (getattr(record, field, None) or {})
                )
                rows.append({
                    'family': FAMILY_LABELS.get(family, family),
                    'description': description,
                    'employees': headcount,
                    'amount': pr.money(amount),
                    'average': pr.money(amount / headcount) if headcount else ZERO,
                })
        return rows

    @staticmethod
    def _by_family(family_totals):
        rows = [{'family': FAMILY_LABELS.get(family, family),
                 'amount': pr.money(amount)}
                for family, amount in family_totals.items() if amount != ZERO]
        return breakdown_section(
            'By Family (in the order payroll applies them)', rows,
            [column('family', 'Family', width=1.6),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'family', 'amount', title='Deductions by Family'),
            share_column='amount',
            totals={'amount': 'sum'})
