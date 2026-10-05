"""
Pay Period Recovery Sheet — what payroll recovered, or is due to recover, for one
pay period.

Not a mirror of the loan deduction sheet: an advance has no per-run skip switch
(payroll always recovers one), so the whole Skipped/Missed distinction that
makes the loan sheet worth reading collapses to a single "no recovery recorded"
case here. Forcing it through the shared mirror would mean carrying three
columns that are structurally always empty.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BaseAdvanceReport, ZERO, breakdown_section, card,
    cards_section, chart, column, countif, fmt_int, fmt_number, info_section,
    note_section, sumif, table_section,
)
from ..base.flavour import ADVANCE
from ..base.pay_period_sheet import (
    NOT_DISBURSED, NOT_IN_PAYROLL, exception_rank, sheet_rows,
)
from ..base.recovery import period_run_summary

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

LABELS = {'full': 'Recovered', 'part': 'Part Recovered', 'missed': 'Not Recovered'}


class AdvancePayPeriodReport(BaseAdvanceReport):
    REPORT_NAME = 'Salary Advance Pay Period Recovery Sheet'
    SHEET_TITLE = 'Recovery Sheet'
    IS_LANDSCAPE = True

    def build(self, params):
        period = self.ctx.resolve_pay_period(params, required=True)
        company = period.company

        raw, processed = sheet_rows(self.ctx, ADVANCE, period, company, params)
        rows = [{
            **row,
            'advance_amount': row['principal'],
            'recovered': row['amount'],
            'not_recovered': row['shortfall'],
        } for row in raw]
        rows.sort(key=lambda row: exception_rank(row, LABELS))

        recovered = sum((row['recovered'] for row in rows), ZERO)
        not_recovered = sum((row['not_recovered'] for row in rows), ZERO)
        not_in_payroll = sum(1 for row in rows if row['outcome'] == NOT_IN_PAYROLL)
        undisbursed = [row for row in rows if row['outcome'] == NOT_DISBURSED]
        posted_runs, live_runs = period_run_summary(period)

        sections = [
            cards_section([
                card('Advances on Sheet', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Recovered' if processed else 'Due to Recover',
                     fmt_number(recovered), 'success', excel_sum='recovered',
                     fmt=FMT_MONEY),
                card('Not Recovered', fmt_number(not_recovered),
                     'warning' if not_recovered else 'muted',
                     excel_sum='not_recovered', fmt=FMT_MONEY),
                card('Not in Payroll', fmt_int(not_in_payroll),
                     'danger' if not_in_payroll else 'muted', fmt=FMT_INT),
                card('Not Disbursed', fmt_int(len(undisbursed)),
                     'info' if undisbursed else 'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'pay_period': period.period_name,
                'period_dates': self.ctx.period_label(period.start_date, period.end_date),
                'payment_date': period.payment_date,
                'payroll_status': (f'Approved ({posted_runs} of {live_runs} runs)'
                                   if processed and live_runs else
                                   'Processed' if processed else
                                   'Not approved yet — figures below are projected'),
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
            'Payroll always recovers a disbursed salary advance — unlike a loan, there is '
            'no per-run switch to suspend one. A recovery is recorded when the payroll run '
            'is approved. Not Recovered means the employee was in an approved run and '
            'nothing was taken; Not in Payroll means they were in no run for the period. '
            'Awaiting Approval rows sit in a run that is not approved yet, and Not '
            'Disbursed rows were approved but never paid out, so payroll cannot recover '
            'them — none of these three is counted as Not Recovered. Balances are as at the end of '
            'this pay period. '
            + ('' if processed else
               'No run for this pay period is approved yet, so every figure is the '
               'scheduled amount rather than a recorded recovery.'),
            header='Notes'))

        return {
            'company': company,
            'sub_title': period.period_name + ('' if processed else ' (projected)'),
            'sections': sections,
        }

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
