"""
Loan Arrears & Defaulters.

The report that does not exist today in any form. Every current loan report
prints what *has* been recovered; none answers "who is behind, and by how much".

For each open loan it compares what should have been recovered by now —
elapsed pay periods x installment, capped at principal — against what actually
was, then ages the shortfall in whole installments.

The column that makes it usable is **Skipped**. ``PayrollRun.skip_loan_for_employees``
lets payroll deliberately suspend a deduction for named employees on a run.
Those periods are the company's own decision, not a borrower defaulting, so
they are attributed separately and only the genuine remainder drives the ageing
bucket and the defaulter count. Without that split this report would name a
dozen people as defaulters for a decision payroll made about them.
"""

from ...models import EmployeeLoan
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseLoanReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif, fmt_int,
    fmt_date, fmt_number, info_section, note_section, sumif, table_section, to_decimal,
)
from ..base.filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)
from ..base.recovery import (
    AGEING_BUCKETS, AGEING_OVERFLOW, LOAN_OPEN_STATUSES, default_as_of, loan_anchor,
    loan_arrears, periods_for_company, skipped_employee_ids_by_period,
)

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.6),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.1),
    column('loan_type', 'Loan Type', width=1.0),
    column('recovery_from', 'Recovery From', FMT_DATE, width=0.85),
    column('installment', 'Installment', FMT_MONEY, width=0.85),
    column('periods_elapsed', 'Periods Due', FMT_INT, width=0.7),
    column('expected', 'Expected to Date', FMT_MONEY, width=1.0),
    column('recovered', 'Recovered', FMT_MONEY, width=0.9),
    column('shortfall', 'Shortfall', FMT_MONEY, width=0.9,
           formula='=MAX(0,{expected}-{recovered})'),
    column('periods_behind', 'Behind', FMT_INT, width=0.6),
    column('skip_periods', 'Skipped', FMT_INT, width=0.6),
    column('genuine_periods', 'Genuine', FMT_INT, width=0.6),
    column('ageing_bucket', 'Ageing', align='center', width=0.85),
    column('outstanding', 'Outstanding', FMT_MONEY, width=0.9),
]

#: Bucket display order — ageing is ordinal, so sorting it alphabetically
#: ("1 period" before "Current") would make the section unreadable.
BUCKET_ORDER = [label for _, label in AGEING_BUCKETS] + [AGEING_OVERFLOW]


class LoanArrearsReport(BaseLoanReport):
    REPORT_NAME = 'Loan Arrears and Defaulters'
    SHEET_TITLE = 'Loan Arrears'
    IS_LANDSCAPE = True

    def build(self, params):
        company = self.ctx.resolve_company(params, required=True)
        as_of = self.ctx.resolve_period({'date_from': params.get('as_of_date')})[0]
        count_skips_as_arrears = self.ctx.resolve_flag(params, 'include_skipped')
        bucket_filter = (params.get('ageing_bucket') or '').strip()

        queryset = (EmployeeLoan.objects
                    .filter(status__in=LOAN_OPEN_STATUSES, remaining_balance__gt=0)
                    .select_related(*EMPLOYEE_SELECT_RELATED, 'loan_type'))
        queryset = self.ctx.scope(queryset, company)

        loan_type = self.ctx.resolve_loan_type(params)
        if loan_type:
            queryset = queryset.filter(loan_type=loan_type)
        queryset, labels = apply_workforce_filters(queryset, params)

        # One query for the whole period calendar and one for the skip map,
        # then every loan is scored in memory — the alternative is two queries
        # per loan, which on a 500-loan book is 1000 round trips per render.
        as_of_date = as_of or None
        periods = periods_for_company(company, upto=as_of_date)
        skips = skipped_employee_ids_by_period(company)
        # Measured at the last period payroll has posted, not the last one generated —
        # periods are created a year ahead, and counting those made everyone look behind.
        effective_as_of = as_of_date or default_as_of(company)

        rows = []
        for loan in queryset:
            position = loan_arrears(loan, periods, effective_as_of, skips)
            behind = (position['periods_behind'] if count_skips_as_arrears
                      else position['genuine_periods'])
            if behind <= 0:
                continue
            bucket = (position['ageing_bucket'] if not count_skips_as_arrears
                      else self._bucket_for(position['periods_behind']))
            if bucket_filter and bucket != bucket_filter:
                continue
            rows.append({
                **employee_facts(loan.employee),
                'loan_type': loan.loan_type.loan_name,
                'recovery_from': loan_anchor(loan),
                'installment': to_decimal(loan.installment_amount),
                'periods_elapsed': position['periods_elapsed'],
                'expected': position['expected'],
                'recovered': position['recovered'],
                'shortfall': position['shortfall'],
                'periods_behind': position['periods_behind'],
                'skip_periods': position['skip_periods'],
                'genuine_periods': position['genuine_periods'],
                'ageing_bucket': bucket,
                'outstanding': to_decimal(loan.remaining_balance),
            })

        rows.sort(key=lambda row: (-row['genuine_periods'], -row['shortfall']))

        shortfall = sum((row['shortfall'] for row in rows), ZERO)
        exposure = sum((row['outstanding'] for row in rows), ZERO)
        skip_only = sum(1 for row in rows if row['genuine_periods'] == 0)
        worst = max((row['genuine_periods'] for row in rows), default=0)

        sections = [
            cards_section([
                card('Loans in Arrears', fmt_int(len(rows)), 'danger', fmt=FMT_INT),
                card('Total Shortfall', fmt_number(shortfall), 'danger',
                     excel_sum='shortfall', fmt=FMT_MONEY),
                card('Exposure at Risk', fmt_number(exposure), 'warning',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Worst Ageing', f'{worst} period{"" if worst == 1 else "s"}',
                     'danger'),
                card('Payroll-Skipped Only', fmt_int(skip_only), 'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'as_at': (fmt_date(effective_as_of) if effective_as_of
                          else 'Latest pay period'),
                'loan_type': loan_type.loan_name if loan_type else 'All loan types',
                'department': labels['department'],
                'designation': labels['designation'],
                'skipped_periods': ('Counted as arrears' if count_skips_as_arrears
                                    else 'Attributed to payroll, not the borrower'),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_ageing(rows))
            sections.append(self._by_department(rows))

        sections.append(table_section(
            'Loans in Arrears', DETAIL_COLUMNS, rows,
            totals={'expected': 'sum', 'recovered': 'sum', 'shortfall': 'sum',
                    'outstanding': 'sum', 'installment': 'sum'},
            empty_text=('No loan is behind on repayment for the selected filters. '
                        'Every open loan has recovered at least what its schedule '
                        'expects by now.')))

        sections.append(note_section(
            'Expected to Date = elapsed pay periods x installment, capped at the '
            'principal. Behind = shortfall divided by one installment, so an '
            'employee who paid a double installment is not counted as behind for '
            'the period they skipped. Skipped counts the pay periods on which '
            'payroll deliberately suspended this loan\'s deduction '
            '(PayrollRun.skip_loan_for_employees); Genuine is the remainder and is '
            'what drives the ageing bucket and the defaulter count.',
            header='How arrears are measured'))

        return {
            'company': company,
            'sub_title': (f'As at {fmt_date(effective_as_of)}' if effective_as_of
                          else 'As at latest pay period'),
            'sections': sections,
        }

    @staticmethod
    def _bucket_for(periods_behind):
        for bound, label in AGEING_BUCKETS:
            if periods_behind <= bound:
                return label
        return AGEING_OVERFLOW

    @staticmethod
    def _by_ageing(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['ageing_bucket'], {
                'ageing_bucket': row['ageing_bucket'], 'loans': 0,
                'shortfall': ZERO, 'outstanding': ZERO})
            bucket['loans'] += 1
            bucket['shortfall'] += row['shortfall']
            bucket['outstanding'] += row['outstanding']
        ordered = sorted(buckets.values(),
                         key=lambda b: BUCKET_ORDER.index(b['ageing_bucket'])
                         if b['ageing_bucket'] in BUCKET_ORDER else len(BUCKET_ORDER))
        return breakdown_section(
            'By Ageing', ordered,
            [column('ageing_bucket', 'Ageing', width=1.0),
             column('loans', 'Loans', FMT_INT, width=0.6,
                    excel_agg=countif('ageing_bucket', 'ageing_bucket')),
             column('shortfall', 'Shortfall', FMT_MONEY, width=0.9,
                    excel_agg=sumif('ageing_bucket', 'ageing_bucket', 'shortfall')),
             column('outstanding', 'Exposure', FMT_MONEY, width=0.9,
                    excel_agg=sumif('ageing_bucket', 'ageing_bucket', 'outstanding'))],
            chart=chart('bar', 'ageing_bucket', 'shortfall', title='Shortfall by Ageing'),
            share_column='shortfall',
            totals={'loans': 'sum', 'shortfall': 'sum', 'outstanding': 'sum'})

    @staticmethod
    def _by_department(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['department'], {
                'department': row['department'], 'loans': 0,
                'shortfall': ZERO, 'outstanding': ZERO})
            bucket['loans'] += 1
            bucket['shortfall'] += row['shortfall']
            bucket['outstanding'] += row['outstanding']
        ordered = sorted(buckets.values(), key=lambda b: b['shortfall'], reverse=True)
        capped = len(ordered) > 12
        head = ordered[:12]
        if capped:
            tail = ordered[12:]
            head = head + [{
                'department': f'Other ({len(tail)})',
                'loans': sum(b['loans'] for b in tail),
                'shortfall': sum((b['shortfall'] for b in tail), ZERO),
                'outstanding': sum((b['outstanding'] for b in tail), ZERO),
            }]

        def agg(builder):
            # A folded "Other" row has no matching detail value, so its SUMIF
            # would resolve to zero and contradict the PDF beside it.
            return None if capped else builder

        return breakdown_section(
            'By Department', head,
            [column('department', 'Department', width=1.4),
             column('loans', 'Loans', FMT_INT, width=0.6,
                    excel_agg=agg(countif('department', 'department'))),
             column('shortfall', 'Shortfall', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif('department', 'department', 'shortfall'))),
             column('outstanding', 'Exposure', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif('department', 'department', 'outstanding')))],
            chart=chart('bar', 'department', 'shortfall', title='Shortfall by Department'),
            share_column='shortfall',
            totals={'loans': 'sum', 'shortfall': 'sum', 'outstanding': 'sum'})
