"""
Bank Advice Register — every salary instruction a company has given its bank.

The counterpart to the Disbursement Report from the bank's side of the counter.
The disbursement report says what payroll paid and what the ledger recorded;
this says what the company *told the bank to do*, which is the document the bank
holds and the one a query at the branch is about.

The register is what makes a gap visible. An advice that is still Issued weeks
after its pay period is either a letter nobody delivered or a payment nobody
recorded, and neither shows up anywhere else: the payroll run looks unpaid and
the ledger looks empty, both of which are also what a run that was never worked
on looks like. Ageing an unsettled advice against its own date is the whole
point of the report.
"""

from django.db.models import Count

from ...models import BankAdvice
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BasePayrollRunReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_int, fmt_number,
    info_section, note_section, table_section, to_decimal,
)

DETAIL_COLUMNS = [
    column('reference_no', 'Reference', width=1.5),
    column('advice_date', 'Date', FMT_DATE, align='center', width=0.8),
    column('bank', 'Bank', width=1.3),
    column('branch', 'Branch', width=1.1),
    column('locations', 'Covers', width=1.4),
    column('pay_period', 'Pay Period', align='center', width=0.9),
    column('purpose', 'Purpose', align='center', width=0.7),
    column('employees', 'Employees', FMT_INT, width=0.7),
    column('amount', 'Amount', FMT_MONEY, width=1.1),
    column('status', 'Status', align='center', width=0.8),
    column('batch', 'Payment Batch', align='center', width=1.0),
]

#: An advice that has been issued but not settled. Cancelled ones are excluded —
#: they were withdrawn deliberately, so ageing them would report a decision as a
#: problem.
OUTSTANDING_STATUSES = (BankAdvice.STATUS_DRAFT, BankAdvice.STATUS_ISSUED)


class BankAdviceRegisterReport(BasePayrollRunReport):
    REPORT_NAME = 'Bank Advice Register'
    SHEET_TITLE = 'Bank Advices'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, status, date_from, date_to = self._queryset(params, company)

        advices = list(queryset)
        rows = [self._row(advice) for advice in advices]

        total = sum((row['amount'] for row in rows), ZERO)
        settled = sum((row['amount'] for row in rows
                       if row['status_code'] == BankAdvice.STATUS_DISBURSED), ZERO)
        outstanding = sum((row['amount'] for row in rows
                           if row['status_code'] in OUTSTANDING_STATUSES), ZERO)
        employees = sum(row['employees'] for row in rows)

        sections = [
            cards_section([
                card('Advices', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Advised', fmt_number(total), 'info',
                     excel_sum='amount', fmt=FMT_MONEY),
                card('Settled', fmt_number(settled), 'success', fmt=FMT_MONEY),
                card('Awaiting Payment', fmt_number(outstanding),
                     'warning' if outstanding else 'muted', fmt=FMT_MONEY),
                card('Employees Covered', fmt_int(employees), 'secondary', fmt=FMT_INT),
                card('Settled %',
                     f'{(settled / total * 100):.1f}%' if total else '—',
                     'info', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'period': self.ctx.period_label(date_from, date_to),
                'status': status.title() if status else 'All statuses',
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_bank(rows))
            sections.append(self._by_status(rows))

        sections.append(table_section(
            'Advice Register', DETAIL_COLUMNS, rows,
            totals={'employees': 'sum', 'amount': 'sum'},
            empty_text='No bank advice matches these filters.'))

        stale = [row for row in rows if row['status_code'] in OUTSTANDING_STATUSES]
        if stale:
            sections.append(note_section(
                f"{len(stale)} advice(s) totalling {fmt_number(outstanding)} have been "
                f"raised but not paid against. An advice that stays unsettled is either a "
                f"letter that never reached the bank or a payment nobody recorded in "
                f"payroll — the two look identical from here, and identical to a run "
                f"nobody has worked on, which is why they are listed rather than summed "
                f"away.",
                header='Awaiting settlement'))

        sections.append(note_section(
            'An advice is Issued once it has been handed to the bank, which freezes its '
            'figures, and Disbursed once a payroll batch has been paid against it. '
            'Amounts are what the letter instructed, taken from the stored schedule — the '
            'PDF is regenerated from the same rows, so the register and the letter cannot '
            'disagree. Cancelled advices keep their reference number so the sequence stays '
            'auditable.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': self.ctx.period_label(date_from, date_to),
            'sections': sections,
        }

    # ── data ────────────────────────────────────────────────────────────────
    def _queryset(self, params, company):
        queryset = (BankAdvice.objects
                    .select_related('payroll_run', 'payroll_run__pay_period')
                    .prefetch_related('locations')
                    # One query for the headcounts rather than one per advice: the
                    # register is the one place that lists every advice a company
                    # has ever raised.
                    .annotate(line_count=Count('lines'))
                    .order_by('-advice_date', '-pk'))
        queryset = self.ctx.scope(queryset, company)

        status = (params.get('status') or '').strip().upper()
        if status:
            valid = {value for value, _ in BankAdvice.STATUS_CHOICES}
            if status not in valid:
                status = ''
            else:
                queryset = queryset.filter(status=status)

        pay_period = self.ctx.resolve_pay_period(params)
        if pay_period:
            queryset = queryset.filter(payroll_run__pay_period=pay_period)

        date_from, date_to = self.ctx.resolve_period(params)
        if date_from:
            queryset = queryset.filter(advice_date__gte=date_from)
        if date_to:
            queryset = queryset.filter(advice_date__lte=date_to)

        return queryset, status, date_from, date_to

    @staticmethod
    def _row(advice):
        period = getattr(advice.payroll_run, 'pay_period', None)
        return {
            'reference_no': advice.reference_no,
            'advice_date': advice.advice_date,
            'bank': advice.bank_name or '—',
            'branch': advice.branch_name or '—',
            'locations': ', '.join(advice.location_names()) or 'Selected employees',
            'pay_period': getattr(period, 'period_name', '') or '—',
            'purpose': advice.purpose or 'Salary',
            'employees': advice.line_count,
            'amount': to_decimal(advice.total_amount),
            'status': advice.get_status_display(),
            # The display string is what prints; the code is what the maths groups
            # on, so a relabelled choice cannot quietly change a total.
            'status_code': advice.status,
            'batch': advice.disbursement_batch_seq or '—',
        }

    @staticmethod
    def _by_bank(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(
                row['bank'],
                {'bank': row['bank'], 'advices': 0, 'employees': 0, 'amount': ZERO})
            bucket['advices'] += 1
            bucket['employees'] += row['employees']
            bucket['amount'] += row['amount']

        return breakdown_section(
            'By Bank', sorted(buckets.values(), key=lambda b: -b['amount']),
            [column('bank', 'Bank', width=1.6),
             column('advices', 'Advices', FMT_INT, width=0.7),
             column('employees', 'Employees', FMT_INT, width=0.8),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'bank', 'amount', title='Salary Advised by Bank'),
            share_column='amount',
            totals={'advices': 'sum', 'employees': 'sum', 'amount': 'sum'})

    @staticmethod
    def _by_status(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(
                row['status'],
                {'status': row['status'], 'advices': 0, 'amount': ZERO})
            bucket['advices'] += 1
            bucket['amount'] += row['amount']

        return breakdown_section(
            'By Status', sorted(buckets.values(), key=lambda b: -b['amount']),
            [column('status', 'Status', width=1.4),
             column('advices', 'Advices', FMT_INT, width=0.8),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('bar', 'status', 'amount', title='Advised by Status'),
            totals={'advices': 'sum', 'amount': 'sum'})
