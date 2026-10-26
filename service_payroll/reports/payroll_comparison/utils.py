"""
Payroll Comparison — one run against another, and what moved between them.

Replaces ``_export_comparison_pdf`` / ``_export_comparison_excel``. The question it answers
is "why is this month's payroll different from last month's", so it reports movement per
component and, underneath, the employees who account for it: joiners, leavers, and the
people whose net pay changed most.

Comparing two runs from the *same* pay period is allowed and is occasionally what is
wanted — a period holds several runs — so the report does not refuse it, it only says so.
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BasePayrollRunReport, ZERO, breakdown_section,
    card, cards_section, chart, column, fmt_int, fmt_number, info_section,
    note_section, table_section, to_decimal,
)
from ..base import payroll_records as pr

MOVEMENT_COLUMNS = [
    column('component', 'Component', width=1.8),
    column('base_value', 'Baseline', FMT_MONEY, width=1.2),
    column('compare_value', 'Comparison', FMT_MONEY, width=1.2),
    column('movement', 'Movement', FMT_MONEY, width=1.2,
           formula='={compare_value}-{base_value}'),
    column('movement_pct', 'Change', FMT_PERCENT, width=0.9),
]

EMPLOYEE_COLUMNS = [
    column('employee', 'Employee', width=1.7),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.2),
    column('base_net', 'Baseline Net', FMT_MONEY, width=1.1),
    column('compare_net', 'Comparison Net', FMT_MONEY, width=1.2),
    column('movement', 'Movement', FMT_MONEY, width=1.1,
           formula='={compare_net}-{base_net}'),
    column('reason', 'Reason', width=1.2),
]


class PayrollComparisonReport(BasePayrollRunReport):
    REPORT_NAME = 'Payroll Comparison'
    SHEET_TITLE = 'Comparison'

    def build(self, params):
        base_run = self.ctx.resolve_payroll_run(params, key='payroll_run_id',
                                                required=True)
        compare_run = self.ctx.resolve_payroll_run(params, key='compare_run_id',
                                                   required=True)

        base_records = list(pr.records_for(run=base_run, params=params)[0])
        compare_records, labels = pr.records_for(run=compare_run, params=params)
        compare_records = list(compare_records)

        base_totals = pr.totals_for(base_records)
        compare_totals = pr.totals_for(compare_records)

        movement_rows = self._movement_rows(pr.sheets_for(base_records).values(),
                                            pr.sheets_for(compare_records).values())
        employee_rows = self._employee_rows(base_records, compare_records)

        net_movement = (to_decimal(compare_totals['total_net_pay'])
                        - to_decimal(base_totals['total_net_pay']))

        sections = [
            cards_section([
                card('Baseline Net', fmt_number(base_totals['total_net_pay']),
                     'secondary', fmt=FMT_MONEY),
                card('Comparison Net', fmt_number(compare_totals['total_net_pay']),
                     'info', fmt=FMT_MONEY),
                card('Movement', fmt_number(net_movement),
                     'danger' if net_movement > ZERO else 'success', fmt=FMT_MONEY),
                card('Headcount Change',
                     fmt_int(len(compare_records) - len(base_records)),
                     'primary', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(base_run.company),
                'baseline_run': f'{base_run.run_name} ({base_run.pay_period.period_name})',
                'comparison_run': (f'{compare_run.run_name} '
                                   f'({compare_run.pay_period.period_name})'),
                'same_pay_period': (
                    'Yes — both runs belong to the same pay period'
                    if base_run.pay_period_id == compare_run.pay_period_id else 'No'),
                'department': labels['department'],
                'generated_by': self.ctx.generated_by(),
            }),
            breakdown_section(
                'Movement by Component', movement_rows, MOVEMENT_COLUMNS,
                chart=chart('bar', 'component', 'movement',
                            title='Movement by Component'),
                totals={'base_value': 'sum', 'compare_value': 'sum',
                        'movement': 'sum'}),
            table_section(
                'Employees Driving the Movement', EMPLOYEE_COLUMNS, employee_rows,
                totals={'base_net': 'sum', 'compare_net': 'sum', 'movement': 'sum'},
                empty_text='Net pay is identical for every employee in both runs.'),
            note_section(
                'Joined and Left are employees present in only one of the two runs; their '
                'whole net pay is the movement. Everyone else is compared line for line. '
                'Comparing two runs from the same pay period is permitted — a period may '
                'hold several runs — and the parameters above say when that is the case, '
                'because the comparison then reads as "these two groups" rather than '
                '"this month versus last".',
                header='Notes'),
        ]

        return {
            'company': base_run.company,
            'sub_title': f'{base_run.run_name} → {compare_run.run_name}',
            'sections': sections,
        }

    @staticmethod
    def _movement_rows(base_sheets, compare_sheets):
        """Movement per payroll-sheet line: earnings, each deduction line in the sheet's
        order (Advance carrying the arrears), then Total Deductions and Net Payable."""
        base_sheets, compare_sheets = list(base_sheets), list(compare_sheets)

        components = [
            ('Monthly Salary', lambda sheet: sheet['monthly_salary']),
            ('Total Benefits', lambda sheet: sheet['total_benefits']),
            ('Total Monthly Salary', pr.monthly_total),
        ]
        # Lines from both runs, so one present in only one of them still shows.
        components += [(label, value) for _key, _group, label, value
                       in pr.deduction_lines(base_sheets + compare_sheets)]
        components += [
            ('Total Deductions', pr.deductions_total),
            ('Net Payable', pr.net_payable),
        ]

        rows = []
        for label, value in components:
            base_value = sum(map(value, base_sheets), ZERO)
            compare_value = sum(map(value, compare_sheets), ZERO)
            movement = compare_value - base_value
            if base_value == ZERO and compare_value == ZERO:
                continue
            rows.append({
                'component': label,
                'base_value': pr.money(base_value),
                'compare_value': pr.money(compare_value),
                'movement': pr.money(movement),
                'movement_pct': (float(movement / base_value * 100)
                                 if base_value > ZERO else 0.0),
            })
        return rows

    @staticmethod
    def _employee_rows(base_records, compare_records):
        base_by_employee = {record.employee_id: record for record in base_records}
        compare_by_employee = {record.employee_id: record for record in compare_records}

        rows = []
        for employee_id in set(base_by_employee) | set(compare_by_employee):
            base = base_by_employee.get(employee_id)
            compare = compare_by_employee.get(employee_id)
            record = compare or base

            base_net = to_decimal(base.net_salary) if base else ZERO
            compare_net = to_decimal(compare.net_salary) if compare else ZERO
            movement = compare_net - base_net
            if movement == ZERO:
                continue

            row = pr.employee_row(record)
            row.update({
                'base_net': pr.money(base_net),
                'compare_net': pr.money(compare_net),
                'movement': pr.money(movement),
                'reason': ('Joined' if base is None
                           else 'Left' if compare is None
                           else 'Pay changed'),
            })
            rows.append(row)

        return sorted(rows, key=lambda row: -abs(row['movement']))
