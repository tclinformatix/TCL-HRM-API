"""
Payroll Comparison — one run, or one pay period, against another, and what moved.

Replaces ``_export_comparison_pdf`` / ``_export_comparison_excel``. The question it answers
is "why is this month's payroll different from last month's", so it reports movement per
component and, underneath, the employees who account for it: joiners, leavers, and the
people whose net pay changed most.

Comparing two runs from the *same* pay period is allowed and is occasionally what is
wanted — a period holds several runs — so the report does not refuse it, it only says so.

``pay_period_id`` with ``compare_period_id`` compares whole periods instead, however many runs
each holds. ``pay_period_id`` is the period being asked about and the other is the earlier one,
so every movement is this period less the earlier: the direction the dashboard's comparison and
the Payroll Records page use. From Payroll Records only periods can be compared.
"""

from django.core.exceptions import ValidationError

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BasePayrollRunReport, ZERO, breakdown_section,
    card, cards_section, chart, column, fmt_int, fmt_number, info_section,
    note_section, table_section, to_decimal,
)
from ..base import payroll_records as pr
from ...utils.utils_payroll import period_comparison, record_browser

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
        if self.ctx.restrict_records or params.get('compare_period_id'):
            return self._build_periods(params)
        return self._build_runs(params)

    def _build_periods(self, params):
        period = self.ctx.resolve_pay_period(params, required=True)
        earlier = self.ctx.resolve_pay_period(params, key='compare_period_id', required=True)
        if period.pk == earlier.pk or period.company_id != earlier.company_id:
            raise ValidationError('Choose two different pay periods of one company.')

        filters = record_browser.comparison_filters(params)
        both, labels = pr.records_for(periods=(period, earlier), params=filters, ctx=self.ctx)
        records, earlier_records = [], []
        for record in both:
            (records if record.payroll_run.pay_period_id == period.pk
             else earlier_records).append(record)
        sheets = list(pr.sheets_for(records).values())
        earlier_sheets = list(pr.sheets_for(earlier_records).values())
        net = sum(map(pr.net_payable, sheets), ZERO)
        earlier_net = sum(map(pr.net_payable, earlier_sheets), ZERO)

        def reason(employee, record, earlier_record):
            group = (period_comparison.THIS_ONLY if earlier_record is None
                     else period_comparison.EARLIER_ONLY if record is None
                     else period_comparison.CHANGED)
            moved = period_comparison.movement(employee, group, period, earlier)
            return group, (moved.title() if moved else period_comparison.GROUP_LABELS[group])

        rows = self._employee_rows(earlier_records, records, reason=reason)
        group = record_browser.choice_param(params, 'group', period_comparison.GROUP_LABELS)
        if group:
            rows = [row for row in rows if row['group'] == group]

        names = {'base_value': earlier.period_name, 'compare_value': period.period_name,
                 'base_net': f'{earlier.period_name} Net',
                 'compare_net': f'{period.period_name} Net'}

        def named(columns):
            return [{**spec, 'label': names.get(spec['key'], spec['label'])} for spec in columns]

        return {
            'company': period.company,
            'sub_title': f'{period.period_name} against {earlier.period_name}',
            'sections': [
                cards_section([
                    card(period.period_name, fmt_number(net), 'info', fmt=FMT_MONEY),
                    card(earlier.period_name, fmt_number(earlier_net), 'secondary',
                         fmt=FMT_MONEY),
                    card('Change', fmt_number(net - earlier_net),
                         'danger' if net > earlier_net else 'success', fmt=FMT_MONEY),
                    card('Headcount Change',
                         fmt_int(len({record.employee_id for record in records})
                                 - len({record.employee_id for record in earlier_records})),
                         'primary', fmt=FMT_INT),
                ]),
                info_section({
                    'company': self.ctx.company_label(period.company),
                    'this_period': period.period_name,
                    'earlier_period': earlier.period_name,
                    'department': labels['department'],
                    **self.ctx.record_filter_labels(filters),
                    **({'employees_listed': period_comparison.GROUP_LABELS[group]}
                       if group else {}),
                    'generated_by': self.ctx.generated_by(),
                }),
                breakdown_section(
                    'Change by Component', self._movement_rows(earlier_sheets, sheets),
                    named(MOVEMENT_COLUMNS),
                    chart=chart('bar', 'component', 'movement', title='Change by Component')),
                table_section(
                    'Employees Behind the Change', named(EMPLOYEE_COLUMNS), rows,
                    totals={'base_net': 'sum', 'compare_net': 'sum', 'movement': 'sum'},
                    empty_text='No employee\'s net pay differs between these periods.'),
                note_section(
                    'Every movement is this period less the earlier one. An employee with '
                    'records in several runs of a period is one line, with the runs added '
                    'together. Joined and Left go by the joining date and employment status; '
                    'anyone else paid in only one of the periods may have been transferred, '
                    'on hold or missing from a run. Cancelled runs are left out.',
                    header='Notes'),
            ],
        }

    def _build_runs(self, params):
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
    def _run_reason(employee, compare, base):
        return None, 'Joined' if base is None else 'Left' if compare is None else 'Pay changed'

    @staticmethod
    def _employee_rows(base_records, compare_records, reason=None):
        """One row per employee whose net differs, their records on each side added up."""
        reason = reason or PayrollComparisonReport._run_reason

        def by_employee(records):
            newest, net = {}, {}
            for record in records:
                newest[record.employee_id] = record
                net[record.employee_id] = (net.get(record.employee_id, ZERO)
                                           + max(to_decimal(record.net_salary), ZERO))
            return newest, net

        base_by_employee, base_nets = by_employee(base_records)
        compare_by_employee, compare_nets = by_employee(compare_records)

        rows = []
        for employee_id in set(base_by_employee) | set(compare_by_employee):
            base = base_by_employee.get(employee_id)
            compare = compare_by_employee.get(employee_id)
            record = compare or base

            base_net = base_nets.get(employee_id, ZERO)
            compare_net = compare_nets.get(employee_id, ZERO)
            movement = compare_net - base_net
            # Someone in only one of the two still matters when their net was zero.
            if movement == ZERO and base and compare:
                continue

            group, text = reason(record.employee, compare, base)
            row = pr.employee_row(record)
            row.update({
                'base_net': pr.money(base_net),
                'compare_net': pr.money(compare_net),
                'movement': pr.money(movement),
                'group': group,
                'reason': text,
            })
            rows.append(row)

        return sorted(rows, key=lambda row: -abs(row['movement']))
