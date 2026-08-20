"""
Pay Period Recovery Sheet — what payroll recovered, or is due to recover, for one
pay period.

Not a mirror of the loan deduction sheet: an advance has no per-run skip switch
(payroll always recovers one), so the whole Skipped/Missed distinction that
makes the loan sheet worth reading collapses to a single "no recovery recorded"
case here. Forcing it through the shared mirror would mean carrying three
columns that are structurally always empty.
"""

from ...models import AdvanceRecovery, SalaryAdvance
from ..base import (
    FMT_INT, FMT_MONEY, BaseAdvanceReport, ZERO, breakdown_section, card,
    cards_section, chart, column, countif, fmt_int, fmt_number, info_section,
    note_section, sumif, table_section, to_decimal,
)
from ..base.filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)
from ..base.recovery import ADVANCE_OPEN_STATUSES, advance_anchor

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.8),
    column('employee_code', 'Emp ID', align='center', width=0.8),
    column('department', 'Department', width=1.3),
    column('advance_amount', 'Advance', FMT_MONEY, width=1.0),
    column('installment', 'Installment', FMT_MONEY, width=1.0),
    column('recovered', 'Recovered', FMT_MONEY, width=1.0),
    column('not_recovered', 'Not Recovered', FMT_MONEY, width=1.05),
    column('balance_before', 'Balance Before', FMT_MONEY, width=1.05),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.05,
           formula='={balance_before}-{recovered}'),
    column('outcome', 'Outcome', align='center', width=0.9),
    column('remark', 'Remark', width=1.4),
]


class AdvancePayPeriodReport(BaseAdvanceReport):
    REPORT_NAME = 'Salary Advance Pay Period Recovery Sheet'
    SHEET_TITLE = 'Recovery Sheet'
    IS_LANDSCAPE = True

    def build(self, params):
        period = self.ctx.resolve_pay_period(params, required=True)
        company = period.company
        processed = period.payroll_processed_date is not None

        rows = (self._processed_rows(period, company, params) if processed
                else self._projected_rows(period, company, params))
        rows.sort(key=lambda row: (row['outcome'] != 'Not Recovered',
                                   row['employee_code']))

        recovered = sum((row['recovered'] for row in rows), ZERO)
        not_recovered = sum((row['not_recovered'] for row in rows), ZERO)
        missed = sum(1 for row in rows if row['outcome'] == 'Not Recovered')

        sections = [
            cards_section([
                card('Advances on Sheet', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Recovered' if processed else 'Due to Recover',
                     fmt_number(recovered), 'success', excel_sum='recovered',
                     fmt=FMT_MONEY),
                card('Not Recovered', fmt_number(not_recovered),
                     'warning' if not_recovered else 'muted',
                     excel_sum='not_recovered', fmt=FMT_MONEY),
                card('Nothing Recorded', fmt_int(missed),
                     'danger' if missed else 'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'pay_period': period.period_name,
                'period_dates': self.ctx.period_label(period.start_date, period.end_date),
                'payment_date': period.payment_date,
                'payroll_status': (f'Processed on {period.payroll_processed_date:%d %b %Y}'
                                   if processed else
                                   'Not processed yet — figures below are projected'),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_outcome(rows))
            sections.append(self._by_department(rows))

        sections.append(table_section(
            'Recovery Detail', DETAIL_COLUMNS, rows,
            totals={'installment': 'sum', 'recovered': 'sum', 'not_recovered': 'sum',
                    'balance_before': 'sum', 'balance_after': 'sum'},
            empty_text='No salary advance is scheduled for recovery in this pay period.'))

        sections.append(note_section(
            'Payroll always recovers a salary advance — unlike a loan, there is no '
            'per-run switch to suspend one — so a row showing nothing recovered '
            'means the recovery did not happen, not that it was waived. '
            + ('' if processed else
               'This pay period has not been processed, so every figure is the '
               'scheduled amount rather than a recorded recovery.'),
            header='Notes'))

        return {
            'company': company,
            'sub_title': period.period_name + ('' if processed else ' (projected)'),
            'sections': sections,
        }

    def _processed_rows(self, period, company, params):
        recoveries = (AdvanceRecovery.objects
                      .filter(pay_period=period)
                      .select_related('advance',
                                      *[f'advance__{rel}' for rel in EMPLOYEE_SELECT_RELATED]))
        recoveries = self.ctx.scope(recoveries, company)
        recoveries, _ = apply_workforce_filters(recoveries, params,
                                                prefix='advance__employee')

        rows, recorded = [], set()
        for recovery in recoveries:
            advance = recovery.advance
            recorded.add(advance.pk)
            amount = to_decimal(recovery.amount_recovered)
            installment = to_decimal(advance.installment_amount)
            shortfall = installment - amount
            rows.append({
                **employee_facts(advance.employee),
                'advance_amount': to_decimal(advance.advance_amount),
                'installment': installment,
                'recovered': amount,
                'not_recovered': shortfall if shortfall > ZERO else ZERO,
                # The recovery already moved the balance, so "before" has to be
                # reconstructed from the current balance plus this recovery.
                'balance_before': to_decimal(advance.remaining_balance) + amount,
                'balance_after': to_decimal(advance.remaining_balance),
                'outcome': 'Recovered' if amount >= installment else 'Part Recovered',
                'remark': recovery.remarks or '',
            })

        queryset = (SalaryAdvance.objects
                    .filter(status__in=ADVANCE_OPEN_STATUSES, remaining_balance__gt=0)
                    .exclude(pk__in=recorded)
                    .select_related(*EMPLOYEE_SELECT_RELATED))
        queryset = self.ctx.scope(queryset, company)
        queryset, _ = apply_workforce_filters(queryset, params)
        for advance in queryset:
            # An advance whose recovery starts after this period was never due in it, so it
            # is not an un-recovered one. Without this gate an advance approved today, with
            # recovery starting three months out, was reported as due now.
            if advance_anchor(advance) > period.end_date:
                continue
            installment = min(to_decimal(advance.installment_amount),
                              to_decimal(advance.remaining_balance))
            rows.append({
                **employee_facts(advance.employee),
                'advance_amount': to_decimal(advance.advance_amount),
                'installment': installment,
                'recovered': ZERO,
                'not_recovered': installment,
                'balance_before': to_decimal(advance.remaining_balance),
                'balance_after': to_decimal(advance.remaining_balance),
                'outcome': 'Not Recovered',
                'remark': 'No recovery recorded against this pay period',
            })
        return rows

    def _projected_rows(self, period, company, params):
        queryset = (SalaryAdvance.objects
                    .filter(status__in=ADVANCE_OPEN_STATUSES, remaining_balance__gt=0)
                    .select_related(*EMPLOYEE_SELECT_RELATED))
        queryset = self.ctx.scope(queryset, company)
        queryset, _ = apply_workforce_filters(queryset, params)

        rows = []
        for advance in queryset:
            # Nothing is scheduled before recovery_start_period. This is the gate the legacy
            # builder had (via compute_advance_breakdown's due_amount) and this one dropped.
            if advance_anchor(advance) > period.end_date:
                continue
            balance = to_decimal(advance.remaining_balance)
            installment = min(to_decimal(advance.installment_amount), balance)
            rows.append({
                **employee_facts(advance.employee),
                'advance_amount': to_decimal(advance.advance_amount),
                'installment': installment,
                'recovered': installment,
                'not_recovered': ZERO,
                'balance_before': balance,
                'balance_after': balance - installment,
                'outcome': 'Scheduled',
                'remark': '',
            })
        return rows

    @staticmethod
    def _roll(rows, key):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row[key], {
                key: row[key], 'advances': 0, 'recovered': ZERO,
                'not_recovered': ZERO})
            bucket['advances'] += 1
            bucket['recovered'] += row['recovered']
            bucket['not_recovered'] += row['not_recovered']
        return sorted(buckets.values(), key=lambda b: b['recovered'], reverse=True)

    def _by_outcome(self, rows):
        return breakdown_section(
            'By Outcome', self._roll(rows, 'outcome'),
            [column('outcome', 'Outcome', width=1.0),
             column('advances', 'Advances', FMT_INT, width=0.7,
                    excel_agg=countif('outcome', 'outcome')),
             column('recovered', 'Recovered', FMT_MONEY, width=1.0,
                    excel_agg=sumif('outcome', 'outcome', 'recovered')),
             column('not_recovered', 'Not Recovered', FMT_MONEY, width=1.05,
                    excel_agg=sumif('outcome', 'outcome', 'not_recovered'))],
            chart=chart('donut', 'outcome', 'advances', title='Advances by Outcome'),
            share_column='recovered',
            totals={'advances': 'sum', 'recovered': 'sum', 'not_recovered': 'sum'})

    def _by_department(self, rows):
        ordered = self._roll(rows, 'department')
        capped = len(ordered) > 12
        if capped:
            tail = ordered[12:]
            ordered = ordered[:12] + [{
                'department': f'Other ({len(tail)})',
                'advances': sum(b['advances'] for b in tail),
                'recovered': sum((b['recovered'] for b in tail), ZERO),
                'not_recovered': sum((b['not_recovered'] for b in tail), ZERO)}]

        def agg(builder):
            return None if capped else builder

        return breakdown_section(
            'By Department', ordered,
            [column('department', 'Department', width=1.4),
             column('advances', 'Advances', FMT_INT, width=0.7,
                    excel_agg=agg(countif('department', 'department'))),
             column('recovered', 'Recovered', FMT_MONEY, width=1.0,
                    excel_agg=agg(sumif('department', 'department', 'recovered'))),
             column('not_recovered', 'Not Recovered', FMT_MONEY, width=1.05,
                    excel_agg=agg(sumif('department', 'department', 'not_recovered')))],
            chart=chart('bar', 'department', 'recovered',
                        title='Recovered by Department'),
            share_column='recovered',
            totals={'advances': 'sum', 'recovered': 'sum', 'not_recovered': 'sum'})
