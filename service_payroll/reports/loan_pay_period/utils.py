"""
Pay Period Deduction Sheet — what payroll deducted, or is due to deduct, for one
pay period.

Rebuilt from the legacy report with two things it was missing:

* **Skip attribution.** The old sheet emitted an empty remark for a skipped loan
  (``f''``, with the useful string commented out at
  ``utils_loan_reports.py:659-660``), so a short sheet looked like a data problem
  rather than a decision payroll had made. Skipped rows now say so, carry the
  amount that was *not* deducted, and are summarised on their own card.
* **A projected view for a period payroll has not run yet**, so the sheet is
  usable before the run as a "what will be deducted" worksheet, not only after
  it as a receipt.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BaseLoanReport, ZERO, breakdown_section, card,
    cards_section, chart, column, countif, fmt_int, fmt_number, info_section,
    note_section, sumif, table_section,
)
from ..base.flavour import LOAN
from ..base.pay_period_sheet import (
    NOT_DISBURSED, NOT_IN_PAYROLL, SKIPPED, exception_rank, sheet_rows,
)
from ..base.recovery import period_run_summary

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.7),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.2),
    column('loan_type', 'Loan Type', width=1.1),
    column('principal', 'Principal', FMT_MONEY, width=0.9),
    column('installment', 'Installment', FMT_MONEY, width=0.9),
    column('deducted', 'Deducted', FMT_MONEY, width=0.9),
    column('not_deducted', 'Not Deducted', FMT_MONEY, width=0.95),
    column('balance_before', 'Balance Before', FMT_MONEY, width=1.0),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.0),
    column('outcome', 'Outcome', align='center', width=0.8),
    column('remark', 'Remark', width=1.4),
]

LABELS = {'full': 'Deducted', 'part': 'Part Deducted', 'missed': 'Missed'}


class LoanPayPeriodReport(BaseLoanReport):
    REPORT_NAME = 'Loan Pay Period Deduction Sheet'
    SHEET_TITLE = 'Deduction Sheet'
    IS_LANDSCAPE = True

    def build(self, params):
        period = self.ctx.resolve_pay_period(params, required=True)
        company = period.company

        raw, processed = sheet_rows(self.ctx, LOAN, period, company, params)
        rows = [{
            **row,
            'loan_type': row['record_type'],
            'deducted': row['amount'],
            'not_deducted': row['shortfall'],
        } for row in raw]
        rows.sort(key=lambda row: exception_rank(row, LABELS))

        deducted = sum((row['deducted'] for row in rows), ZERO)
        not_deducted = sum((row['not_deducted'] for row in rows), ZERO)
        skipped = [row for row in rows if row['outcome'] == SKIPPED]
        undisbursed = [row for row in rows if row['outcome'] == NOT_DISBURSED]
        not_in_payroll = sum(1 for row in rows if row['outcome'] == NOT_IN_PAYROLL)
        posted_runs, live_runs = period_run_summary(period)

        sections = [
            cards_section([
                card('Loans on Sheet', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Deducted' if processed else 'Due to Deduct',
                     fmt_number(deducted), 'success', excel_sum='deducted',
                     fmt=FMT_MONEY),
                card('Not Deducted', fmt_number(not_deducted),
                     'warning' if not_deducted else 'muted',
                     excel_sum='not_deducted', fmt=FMT_MONEY),
                card('Skipped by Payroll', fmt_int(len(skipped)),
                     'danger' if skipped else 'muted', fmt=FMT_INT),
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
            'Deduction Detail', DETAIL_COLUMNS, rows,
            totals={'installment': 'sum', 'deducted': 'sum', 'not_deducted': 'sum',
                    'balance_before': 'sum', 'balance_after': 'sum'},
            empty_text='No loan is scheduled for deduction in this pay period.'))

        sections.append(note_section(
            'A deduction is recorded when the payroll run is approved. Skipped rows are '
            'loans whose deduction payroll deliberately suspended for this run '
            '(PayrollRun.skip_loan_for_employees): the installment still appears under '
            'Not Deducted so the sheet balances against the schedule, and the loan is not '
            'treated as being in arrears for this period. Missed means the employee was in '
            'an approved run and nothing was deducted; Not in Payroll means they were in no '
            'run for the period. Awaiting Approval rows sit in a run that is not approved '
            'yet, and Not Disbursed rows were approved but never paid out — none of these '
            'three is counted as Not Deducted. Balances are principal outstanding as at the end of '
            'this pay period, so interest deducted does not reduce them. '
            + ('' if processed else
               'No run for this pay period is approved yet, so every figure is the '
               'scheduled amount rather than a recorded deduction.'),
            header='Notes'))

        return {
            'company': company,
            'sub_title': f'{period.period_name}'
                         + ('' if processed else ' (projected)'),
            'sections': sections,
        }

    # ── breakdowns ──────────────────────────────────────────────────────────
    @staticmethod
    def _roll(rows, key):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row[key], {
                key: row[key], 'loans': 0, 'deducted': ZERO, 'not_deducted': ZERO})
            bucket['loans'] += 1
            bucket['deducted'] += row['deducted']
            bucket['not_deducted'] += row['not_deducted']
        return buckets

    def _by_outcome(self, rows):
        ordered = sorted(self._roll(rows, 'outcome').values(),
                         key=lambda b: b['deducted'], reverse=True)
        return breakdown_section(
            'By Outcome', ordered,
            [column('outcome', 'Outcome', width=1.0),
             column('loans', 'Loans', FMT_INT, width=0.6,
                    excel_agg=countif('outcome', 'outcome')),
             column('deducted', 'Deducted', FMT_MONEY, width=0.9,
                    excel_agg=sumif('outcome', 'outcome', 'deducted')),
             column('not_deducted', 'Not Deducted', FMT_MONEY, width=0.95,
                    excel_agg=sumif('outcome', 'outcome', 'not_deducted'))],
            chart=chart('donut', 'outcome', 'loans', title='Loans by Outcome'),
            share_column='deducted',
            totals={'loans': 'sum', 'deducted': 'sum', 'not_deducted': 'sum'})

    def _by_department(self, rows):
        ordered = sorted(self._roll(rows, 'department').values(),
                         key=lambda b: b['deducted'], reverse=True)
        capped = len(ordered) > 12
        if capped:
            tail = ordered[12:]
            ordered = ordered[:12] + [{
                'department': f'Other ({len(tail)})',
                'loans': sum(b['loans'] for b in tail),
                'deducted': sum((b['deducted'] for b in tail), ZERO),
                'not_deducted': sum((b['not_deducted'] for b in tail), ZERO)}]

        def agg(builder):
            return None if capped else builder

        return breakdown_section(
            'By Department', ordered,
            [column('department', 'Department', width=1.4),
             column('loans', 'Loans', FMT_INT, width=0.6,
                    excel_agg=agg(countif('department', 'department'))),
             column('deducted', 'Deducted', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif('department', 'department', 'deducted'))),
             column('not_deducted', 'Not Deducted', FMT_MONEY, width=0.95,
                    excel_agg=agg(sumif('department', 'department', 'not_deducted')))],
            chart=chart('bar', 'department', 'deducted', title='Deducted by Department'),
            share_column='deducted',
            totals={'loans': 'sum', 'deducted': 'sum', 'not_deducted': 'sum'})
