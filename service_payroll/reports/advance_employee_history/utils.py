"""
Employee Advance History — every salary advance one person has taken.

The borrower's file for the advance module: lifetime total, what is still open,
and a per-advance conduct verdict computed from the same arrears maths the
Arrears report uses, so the two can never disagree about whether someone is
behind.
"""

from ...models import SalaryAdvance
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseAdvanceReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_int, fmt_number,
    fmt_percent, info_section, note_section, table_section, to_decimal,
)
from ..base.recovery import (
    ADVANCE_DISBURSED_STATUSES, ADVANCE_OPEN_STATUSES, advance_arrears,
    monthly_gross_map, periods_for_company,
)

DETAIL_COLUMNS = [
    column('purpose', 'Purpose', width=1.0),
    column('advance_date', 'Advance Date', FMT_DATE, width=1.0),
    column('recovery_from', 'Recovery From', width=1.3),
    column('principal', 'Amount', FMT_MONEY, width=1.0),
    column('installment', 'Installment', FMT_MONEY, width=1.0),
    column('terms', 'Terms', align='center', width=0.6),
    column('recovered', 'Recovered', FMT_MONEY, width=1.0),
    column('outstanding', 'Outstanding', FMT_MONEY, width=1.0),
    column('recovered_pct', '% Recovered', FMT_PERCENT, width=0.8,
           formula='=IF({principal}=0,0,{recovered}/{principal}*100)'),
    column('status', 'Status', align='center', width=0.85),
    column('conduct', 'Conduct', align='center', width=0.85),
]


class AdvanceEmployeeHistoryReport(BaseAdvanceReport):
    REPORT_NAME = 'Employee Salary Advance History'
    SHEET_TITLE = 'Advance History'
    IS_LANDSCAPE = False

    def build(self, params):
        employee = self.ctx.resolve_employee(params, required=True)
        company = employee.employee_company
        include_settled = self.ctx.resolve_flag(params, 'include_settled')

        queryset = (SalaryAdvance.objects.filter(employee=employee)
                    .select_related('recovery_start_period')
                    .order_by('-advance_date'))
        if not include_settled:
            queryset = queryset.filter(status__in=ADVANCE_DISBURSED_STATUSES)

        advances = list(queryset)
        periods = periods_for_company(company) if company else []
        as_of = periods[-1].start_date if periods else None

        rows, in_arrears = [], 0
        for advance in advances:
            position = advance_arrears(advance, periods, as_of)
            if position['in_arrears']:
                in_arrears += 1
            principal = to_decimal(advance.advance_amount)
            recovered = to_decimal(advance.total_recovered)
            rows.append({
                'purpose': (advance.get_purpose_display() if advance.purpose else '—'),
                'advance_date': advance.advance_date,
                'recovery_from': (advance.recovery_start_period.period_name
                                  if advance.recovery_start_period_id else '—'),
                'principal': principal,
                'installment': to_decimal(advance.installment_amount),
                'terms': str(advance.recovery_installments),
                'recovered': recovered,
                'outstanding': to_decimal(advance.remaining_balance),
                'recovered_pct': float(recovered / principal * 100) if principal else 0.0,
                'status': advance.get_status_display(),
                'conduct': self._conduct(advance, position),
                'reason': advance.reason or '',
            })

        taken = sum((row['principal'] for row in rows), ZERO)
        recovered = sum((row['recovered'] for row in rows), ZERO)
        outstanding = sum((row['outstanding'] for row in rows), ZERO)
        installment = sum((to_decimal(a.installment_amount) for a in advances
                           if a.status in ADVANCE_OPEN_STATUSES), ZERO)
        open_count = sum(1 for a in advances if a.status in ADVANCE_OPEN_STATUSES)

        gross = monthly_gross_map({employee.pk}).get(employee.pk)
        burden = (fmt_percent(float(installment / gross * 100))
                  if gross and gross > ZERO else 'Salary unknown')

        sections = [
            cards_section([
                card('Advances Taken', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Taken', fmt_number(taken), 'info',
                     excel_sum='principal', fmt=FMT_MONEY),
                card('Total Recovered', fmt_number(recovered), 'success',
                     excel_sum='recovered', fmt=FMT_MONEY),
                card('Currently Outstanding', fmt_number(outstanding),
                     'danger' if outstanding else 'success',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Open Advances', fmt_int(open_count), 'warning', fmt=FMT_INT),
                card('In Arrears', fmt_int(in_arrears),
                     'danger' if in_arrears else 'success', fmt=FMT_INT),
            ]),
            info_section({
                'employee': self.ctx.employee_label(employee),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'designation': getattr(employee.employee_designation, 'title', '') or '—',
                'company': self.ctx.company_label(company),
                'monthly_salary': fmt_number(gross) if gross else 'Not assigned',
                'monthly_recovery': fmt_number(installment),
                'recovery_as_share_of_salary': burden,
                'shown': ('All advances, including settled and rejected'
                          if include_settled else 'Disbursed advances only'),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_conduct(rows))

        sections.append(table_section(
            'Advance History', DETAIL_COLUMNS, rows,
            totals={'principal': 'sum', 'recovered': 'sum', 'outstanding': 'sum'},
            empty_text='This employee has never taken a salary advance.'))

        reasons = [row for row in rows if row['reason']]
        if reasons:
            sections.append(table_section(
                'Stated Reasons',
                [column('advance_date', 'Advance Date', FMT_DATE, width=0.9),
                 column('purpose', 'Purpose', width=0.9),
                 column('reason', 'Reason Given', width=3.5)],
                reasons, serial=False))

        sections.append(note_section(
            'Conduct is derived from the same arrears calculation as the Arrears '
            'report: Cleared for a fully recovered advance, In Arrears when the '
            'shortfall is at least one installment, Running otherwise.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': self.ctx.employee_label(employee),
            'sections': sections,
        }

    @staticmethod
    def _conduct(advance, position):
        if advance.status == 'RECOVERED':
            return 'Cleared'
        if advance.status in ('REJECTED', 'CANCELLED'):
            return advance.get_status_display()
        if position['in_arrears']:
            return 'In Arrears'
        if advance.status in ADVANCE_OPEN_STATUSES:
            return 'Running'
        return advance.get_status_display()

    @staticmethod
    def _by_conduct(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['conduct'], {
                'conduct': row['conduct'], 'advances': 0,
                'principal': ZERO, 'outstanding': ZERO})
            bucket['advances'] += 1
            bucket['principal'] += row['principal']
            bucket['outstanding'] += row['outstanding']
        ordered = sorted(buckets.values(), key=lambda b: b['principal'], reverse=True)
        return breakdown_section(
            'Recovery Conduct', ordered,
            [column('conduct', 'Conduct', width=1.2),
             column('advances', 'Advances', FMT_INT, width=0.7),
             column('principal', 'Taken', FMT_MONEY, width=1.0),
             column('outstanding', 'Outstanding', FMT_MONEY, width=1.0)],
            chart=chart('donut', 'conduct', 'principal', title='Advances by Conduct'),
            share_column='principal',
            totals={'advances': 'sum', 'principal': 'sum', 'outstanding': 'sum'})
