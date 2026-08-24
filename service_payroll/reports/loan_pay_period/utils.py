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

from ...models import EmployeeLoan, LoanRepayment
from ..base import (
    FMT_INT, FMT_MONEY, BaseLoanReport, ZERO, breakdown_section, card,
    cards_section, chart, column, countif, fmt_int, fmt_number, info_section,
    note_section, sumif, table_section, to_decimal,
)
from ..base.filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)
from ..base.recovery import (
    LOAN_OPEN_STATUSES, loan_anchor, skipped_employee_ids_by_period,
)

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
    column('balance_after', 'Balance After', FMT_MONEY, width=1.0,
           formula='={balance_before}-{deducted}'),
    column('outcome', 'Outcome', align='center', width=0.8),
    column('remark', 'Remark', width=1.4),
]


class LoanPayPeriodReport(BaseLoanReport):
    REPORT_NAME = 'Loan Pay Period Deduction Sheet'
    SHEET_TITLE = 'Deduction Sheet'
    IS_LANDSCAPE = True

    def build(self, params):
        period = self.ctx.resolve_pay_period(params, required=True)
        company = period.company
        processed = period.payroll_processed_date is not None

        rows = (self._processed_rows(period, company, params) if processed
                else self._projected_rows(period, company, params))
        rows.sort(key=lambda row: (row['outcome'] != 'Skipped', row['employee_code']))

        deducted = sum((row['deducted'] for row in rows), ZERO)
        not_deducted = sum((row['not_deducted'] for row in rows), ZERO)
        skipped = [row for row in rows if row['outcome'] == 'Skipped']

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
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'pay_period': period.period_name,
                'period_dates': self.ctx.period_label(period.start_date, period.end_date),
                'payment_date': period.payment_date,
                'payroll_status': ('Processed on '
                                   f'{period.payroll_processed_date:%d %b %Y}'
                                   if processed else
                                   'Not processed yet — figures below are projected'),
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
            'Skipped rows are loans whose deduction payroll deliberately '
            'suspended for this run (PayrollRun.skip_loan_for_employees). The '
            'installment still appears under Not Deducted so the sheet balances '
            'against the schedule, and the loan is not treated as being in '
            'arrears for this period. '
            + ('' if processed else
               'This pay period has not been processed, so every figure is the '
               'scheduled amount rather than a recorded deduction.'),
            header='Notes'))

        return {
            'company': company,
            'sub_title': f'{period.period_name}'
                         + ('' if processed else ' (projected)'),
            'sections': sections,
        }

    # ── after the run: what was actually recorded ───────────────────────────
    def _processed_rows(self, period, company, params):
        repayments = (LoanRepayment.objects
                      .filter(pay_period=period)
                      .select_related('loan', 'loan__loan_type',
                                      *[f'loan__{rel}' for rel in EMPLOYEE_SELECT_RELATED]))
        repayments = self.ctx.scope(repayments, company)
        repayments, _ = apply_workforce_filters(repayments, params, prefix='loan__employee')

        rows = []
        recorded_loan_ids = set()
        for repayment in repayments:
            loan = repayment.loan
            recorded_loan_ids.add(loan.pk)
            amount = to_decimal(repayment.amount_paid)
            installment = to_decimal(loan.installment_amount)
            shortfall = installment - amount
            rows.append({
                **employee_facts(loan.employee),
                'loan_type': loan.loan_type.loan_name,
                'principal': to_decimal(loan.loan_amount),
                'installment': installment,
                'deducted': amount,
                'not_deducted': shortfall if shortfall > ZERO else ZERO,
                # The repayment moved the loan's balance, so "before" has to be
                # reconstructed from the current balance plus this deduction.
                'balance_before': to_decimal(loan.remaining_balance) + amount,
                'balance_after': to_decimal(loan.remaining_balance),
                'outcome': 'Deducted' if amount >= installment else 'Part Deducted',
                'remark': repayment.remarks or '',
            })

        rows += self._missing_rows(period, company, params, recorded_loan_ids)
        return rows

    def _missing_rows(self, period, company, params, recorded_loan_ids):
        """Open loans that produced no repayment on a processed run.

        These are the rows the legacy sheet dropped entirely, which is why a
        skipped loan simply vanished from it rather than being explained.
        """
        skips = skipped_employee_ids_by_period(company, periods=[period])
        skipped_ids = skips.get(period.pk, set())

        queryset = (EmployeeLoan.objects
                    .filter(status__in=LOAN_OPEN_STATUSES, remaining_balance__gt=0)
                    .exclude(pk__in=recorded_loan_ids)
                    .select_related(*EMPLOYEE_SELECT_RELATED, 'loan_type'))
        queryset = self.ctx.scope(queryset, company)
        queryset, _ = apply_workforce_filters(queryset, params)

        rows = []
        for loan in queryset:
            # A loan whose recovery had not started by this period was never due, so it was
            # not "missed". Without this gate a loan disbursed after the period closed was
            # reported as a missed deduction against it.
            if loan_anchor(loan) > period.end_date:
                continue
            was_skipped = loan.employee_id in skipped_ids
            installment = min(to_decimal(loan.installment_amount),
                              to_decimal(loan.remaining_balance))
            rows.append({
                **employee_facts(loan.employee),
                'loan_type': loan.loan_type.loan_name,
                'principal': to_decimal(loan.loan_amount),
                'installment': installment,
                'deducted': ZERO,
                'not_deducted': installment,
                'balance_before': to_decimal(loan.remaining_balance),
                'balance_after': to_decimal(loan.remaining_balance),
                'outcome': 'Skipped' if was_skipped else 'Missed',
                'remark': ('Loan deduction skipped for this employee on this '
                           'payroll run' if was_skipped else
                           'No repayment recorded against this pay period'),
            })
        return rows

    # ── before the run: what is scheduled ───────────────────────────────────
    def _projected_rows(self, period, company, params):
        skips = skipped_employee_ids_by_period(company, periods=[period])
        skipped_ids = skips.get(period.pk, set())

        queryset = (EmployeeLoan.objects
                    .filter(status__in=LOAN_OPEN_STATUSES, remaining_balance__gt=0)
                    .select_related(*EMPLOYEE_SELECT_RELATED, 'loan_type'))
        queryset = self.ctx.scope(queryset, company)
        queryset, _ = apply_workforce_filters(queryset, params)

        rows = []
        for loan in queryset:
            # Nothing is scheduled before recovery is due to start. `loan_anchor` falls back
            # to loan_date because repayment_start_date is nullable.
            if loan_anchor(loan) > period.end_date:
                continue
            balance = to_decimal(loan.remaining_balance)
            installment = min(to_decimal(loan.installment_amount), balance)
            was_skipped = loan.employee_id in skipped_ids
            rows.append({
                **employee_facts(loan.employee),
                'loan_type': loan.loan_type.loan_name,
                'principal': to_decimal(loan.loan_amount),
                'installment': installment,
                'deducted': ZERO if was_skipped else installment,
                'not_deducted': installment if was_skipped else ZERO,
                'balance_before': balance,
                'balance_after': balance if was_skipped else balance - installment,
                'outcome': 'Skipped' if was_skipped else 'Scheduled',
                'remark': ('Loan deduction is set to be skipped for this employee '
                           'on this payroll run' if was_skipped else ''),
            })
        return rows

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
