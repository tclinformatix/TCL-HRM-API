"""
Pay Period Payroll Summary — every run in one period, consolidated.

A pay period legitimately holds several payroll runs; the engine says so itself in
``_validate_no_duplicate_employees_in_pay_period``. Until now nothing added them up, so the
only way to see what a period cost was to open each run and total it by hand — which is
also how a run got missed.

Cancelled runs are listed but excluded from every total: their records are not money that
moved, and counting them overstates the period.

The period's only notion of payment used to be the ``is_paid`` boolean, which answers
"has this been paid" and not "out of what". A period paid partly by bank transfer, partly
in cash at the sites and partly by cheque reconciles against three different things, and
the split is now reported so a treasurer can see which of the three they are chasing.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BasePayrollRunReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, info_section, note_section,
    table_section,
)
from ..base import payroll_records as pr
from ...models import PayrollRun

#: What a disbursed record says when it was paid before payroll recorded the method.
#: Its own bucket rather than folded into Bank — the whole point of the split is that
#: each rail reconciles against something different, and a guess in one of them is
#: worse than an honest gap.
UNRECORDED_METHOD = 'Not recorded'

RUN_COLUMNS = [
    column('run_name', 'Payroll Run', width=1.8),
    column('status', 'Status', align='center', width=0.9),
    column('locations', 'Locations', width=1.6),
    column('headcount', 'Employees', FMT_INT, align='center', width=0.9),
    column('gross', 'Total Monthly Salary', FMT_MONEY, width=1.1),
    column('deductions', 'Total Deductions', FMT_MONEY, width=1.1),
    column('net', 'Net Payable', FMT_MONEY, width=1.1),
    column('paid', 'Disbursed', FMT_MONEY, width=1.1),
]


class PayrollPayPeriodReport(BasePayrollRunReport):
    REPORT_NAME = 'Pay Period Payroll Summary'
    SHEET_TITLE = 'Pay Period'

    def build(self, params):
        period = self.ctx.resolve_pay_period(params, required=True)
        company = period.company

        runs = list(PayrollRun.objects
                    .filter(pay_period=period)
                    .prefetch_related('location')
                    .order_by('created_at'))

        records, labels = pr.records_for(
            period=period, params=params, ctx=self.ctx)
        records = list(records)
        if self.ctx.restrict_records:
            # A run with nothing this reader may see is not theirs to know about either.
            readable = {record.payroll_run_id for record in records}
            runs = [run for run in runs if run.pk in readable]
        sheets = pr.sheets_for(records)

        rows = [self._run_row(run, records, sheets) for run in runs]
        paid = [record for record in records if record.is_paid]

        sections = [
            cards_section([
                card('Payroll Runs', fmt_int(len(runs)), 'primary', fmt=FMT_INT),
                card('Employees Paid', fmt_int(len(records)), 'info', fmt=FMT_INT),
                card('Total Monthly Salary',
                     fmt_number(sum(map(pr.monthly_total, sheets.values()), ZERO)), 'info',
                     excel_sum='gross', fmt=FMT_MONEY),
                card('Total Deductions',
                     fmt_number(sum(map(pr.deductions_total, sheets.values()), ZERO)),
                     'danger', excel_sum='deductions', fmt=FMT_MONEY),
                card('Net Payable',
                     fmt_number(sum(map(pr.net_payable, sheets.values()), ZERO)), 'success',
                     excel_sum='net', fmt=FMT_MONEY),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'pay_period': period.period_name,
                'period_dates': self.ctx.period_label(period.start_date, period.end_date),
                'payment_date': period.payment_date,
                'period_status': period.status,
                'payroll_processed': (
                    f'{period.payroll_processed_date:%d %b %Y}'
                    if period.payroll_processed_date else 'Not processed yet'),
                'disbursed': f'{len(paid)} of {len(records)} employees',
                'department': labels['department'],
                **self.ctx.record_filter_labels(params),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if records:
            sections.append(self._by_family(sheets))
            sections.append(self._by_location(records, sheets))
        if paid:
            sections.append(self._by_method(paid))

        sections.append(table_section(
            'Runs in This Pay Period', RUN_COLUMNS, rows,
            totals={'headcount': 'sum', 'gross': 'sum', 'deductions': 'sum',
                    'net': 'sum', 'paid': 'sum'},
            empty_text='No payroll run has been created for this pay period.'))

        sections.append(note_section(
            'A pay period may legitimately hold several payroll runs — typically one per '
            'location or employee group — and no employee may appear in more than one of '
            'them. Cancelled runs are listed for completeness but excluded from every '
            'total, because their records are not money that moved. '
            'The payment split covers disbursed records only, and reports the method the '
            'batch actually paid by rather than the employee\'s standing preference; '
            'records paid before payroll recorded that are grouped as unrecorded.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': period.period_name,
            'sections': sections,
        }

    @staticmethod
    def _run_row(run, records, sheets):
        own = [record for record in records if record.payroll_run_id == run.pk]
        own_sheets = [sheets[record.pk] for record in own]
        cancelled = run.status == 'CANCELLED'
        return {
            'run_name': run.run_name + (' (cancelled)' if cancelled else ''),
            'status': run.status,
            'locations': ', '.join(loc.short_name or loc.name
                                   for loc in run.location.all()) or '—',
            'headcount': 0 if cancelled else len(own),
            'gross': ZERO if cancelled else pr.money(
                sum(map(pr.monthly_total, own_sheets), ZERO)),
            'deductions': ZERO if cancelled else pr.money(
                sum(map(pr.deductions_total, own_sheets), ZERO)),
            'net': ZERO if cancelled else pr.money(
                sum(map(pr.net_payable, own_sheets), ZERO)),
            'paid': ZERO if cancelled else pr.money(
                sum((record.paid_to_date for record in own), ZERO)),
        }

    @staticmethod
    def _by_method(paid_records):
        """How the period's money actually left, by rail.

        Bank, cash and cheque reconcile against three different things — a bank
        statement, a cash count and a cheque register — so a period reported as one
        number leaves whoever is doing the reconciliation to split it by hand.
        """
        buckets = {}
        for record in paid_records:
            method = record.payment_method or UNRECORDED_METHOD
            bucket = buckets.setdefault(
                method, {'method': method, 'headcount': 0, 'amount': ZERO})
            bucket['headcount'] += 1
            bucket['amount'] += pr.money(record.net_salary)

        return breakdown_section(
            'By Payment Method', sorted(buckets.values(), key=lambda b: -b['amount']),
            [column('method', 'Method', width=1.4),
             column('headcount', 'Employees', FMT_INT, width=0.8),
             column('amount', 'Disbursed', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'method', 'amount', title='Disbursed by Method'),
            share_column='amount',
            totals={'headcount': 'sum', 'amount': 'sum'})

    @staticmethod
    def _by_family(sheets):
        """The payroll sheet's deduction lines, in its order (Advance carries the arrears)."""
        sheets = list(sheets.values())
        rows = []
        for _key, _group, label, value in pr.deduction_lines(sheets):
            amount = sum(map(value, sheets), ZERO)
            if amount != ZERO:
                rows.append({'family': label, 'amount': pr.money(amount)})

        return breakdown_section(
            'Deductions by Family', rows,
            [column('family', 'Family', width=1.6),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'family', 'amount', title='Deductions by Family'),
            share_column='amount', totals={'amount': 'sum'})

    @staticmethod
    def _by_location(records, sheets):
        buckets = {}
        for record in records:
            label = pr.effective_location(record)
            bucket = buckets.setdefault(
                label, {'location': label, 'headcount': 0, 'net': ZERO})
            bucket['headcount'] += 1
            bucket['net'] += pr.net_payable(sheets[record.pk])

        rows = [{**bucket, 'net': pr.money(bucket['net'])} for bucket in buckets.values()]
        return breakdown_section(
            'By Location', sorted(rows, key=lambda row: -row['net']),
            [column('location', 'Location', width=1.4),
             column('headcount', 'Employees', FMT_INT, width=0.8),
             column('net', 'Net Payable', FMT_MONEY, width=1.2)],
            chart=chart('bar', 'location', 'net', title='Net Payable by Location'),
            share_column='net', totals={'headcount': 'sum', 'net': 'sum'})
