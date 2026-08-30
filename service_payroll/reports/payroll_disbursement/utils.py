"""
Disbursement Report — who has been paid, who has not, and out of which account.

The operational counterpart to the register: the register says what payroll owes, this says
what has actually left the business. Grouped by location because that is how disbursement
is batched — ``mark_as_paid`` takes a subset of employees and posts one ERP voucher for
exactly that batch, so "which location is still outstanding" is the question being asked
between batches.

Locations resolve through the salary-location-then-working-location rule payroll itself
uses for eligibility, so an employee appears under the location they are actually paid
against rather than the one they happen to work at.

**The method column reports what happened, not what was preferred.** It used to read the
employee's ``PaymentMethod``, which is a standing preference that can be edited at any time
— so a report reprinted after somebody switched an employee from cash to bank would show
last March's cash payment as a bank transfer. Disbursement now stamps the method, the
funding account and the batch onto the ``PayrollRecord`` itself, and this reads those. The
preference survives only as a fallback for records paid before that stamping existed, and
is labelled as such.
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BasePayrollRunReport, ZERO, breakdown_section,
    card, cards_section, chart, column, fmt_int, fmt_number, info_section,
    note_section, table_section, to_decimal,
)
from ..base import payroll_records as pr

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.5),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('location', 'Location', align='center', width=0.8),
    column('payment_method', 'Method', align='center', width=0.8),
    column('net_salary', 'Net Pay', FMT_MONEY, width=1.0),
    column('status', 'Status', align='center', width=0.7),
    column('payment_date', 'Paid On', align='center', width=0.8),
    column('voucher_no', 'Voucher', align='center', width=1.0),
    column('voucher_status', 'Posted', align='center', width=0.8),
    column('advice_ref', 'Bank Advice', align='center', width=1.2),
]

#: What a record says when it was paid before payroll recorded the method. Reported as its
#: own thing rather than silently blank, because "we do not know" and "not yet paid" are
#: different answers and only one of them is a gap in the data.
UNRECORDED = 'Not recorded'


class PayrollDisbursementReport(BasePayrollRunReport):
    REPORT_NAME = 'Payroll Disbursement Report'
    SHEET_TITLE = 'Disbursement'

    def build(self, params):
        run = self.ctx.resolve_payroll_run(params, required=False)
        period = None if run else self.ctx.resolve_pay_period(params, required=True)

        records, labels = pr.records_for(run=run, period=period, params=params)
        records = list(records)

        status_filter = (params.get('payment_status') or '').strip().upper()
        if status_filter == 'PAID':
            records = [record for record in records if record.is_paid]
        elif status_filter == 'UNPAID':
            records = [record for record in records if not record.is_paid]

        methods = self._payment_methods(records)
        vouchers = self._vouchers(records)
        advices = self._advices(records)
        rows = [self._row(record, methods, vouchers, advices) for record in records]

        paid = [row for row in rows if row['status'] == 'Paid']
        unpaid = [row for row in rows if row['status'] != 'Paid']
        paid_amount = sum((row['net_salary'] for row in paid), ZERO)
        unpaid_amount = sum((row['net_salary'] for row in unpaid), ZERO)
        total = paid_amount + unpaid_amount

        sections = [
            cards_section([
                card('Employees', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Disbursed', fmt_number(paid_amount), 'success', fmt=FMT_MONEY),
                card('Outstanding', fmt_number(unpaid_amount),
                     'warning' if unpaid_amount else 'muted', fmt=FMT_MONEY),
                card('Disbursed %',
                     f'{(paid_amount / total * 100):.1f}%' if total else '—',
                     'info', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': self.ctx.company_label(
                    run.company if run else period.company),
                'scope': (f'Payroll run: {run.run_name}' if run
                          else f'Pay period: {period.period_name} (all runs)'),
                'run_status': run.status if run else '—',
                'payment_status': status_filter.title() or 'All',
                'department': labels['department'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_location(rows))
            sections.append(self._by_method(rows))

        unposted = [row for row in rows
                    if row['voucher_status'] in ('Submitted', 'Failed')]
        if unposted:
            sections.append(note_section(
                f"{len(unposted)} paid record(s) sit behind a voucher that has not been "
                f"posted in ERP. The money has left the business but the general ledger "
                f"will not show it until a finance user posts the voucher, so this "
                f"month's trial balance is short by "
                f"{fmt_number(sum((row['net_salary'] for row in unposted), ZERO))} "
                f"until then.",
                header='Awaiting posting'))

        sections.append(table_section(
            'Disbursement Detail', DETAIL_COLUMNS, rows,
            totals={'net_salary': 'sum'},
            empty_text='No payroll record matches these filters.'))

        sections.append(note_section(
            'A record is Paid once the ERP disbursement voucher for its batch has been '
            'raised — the voucher is written before anything is marked paid, so a record '
            'shown as Paid always has an accounting entry behind it. Raised is not the '
            'same as posted: a voucher stays Submitted, moving no ledger balance, until a '
            'finance user posts it. '
            f'Method is what the batch actually paid by; \'{UNRECORDED}\' marks a record '
            'paid before payroll began recording it, where only the employee\'s standing '
            'preference is known. '
            'Location is the location the employee is paid against (salary location, '
            'falling back to working location), which is the same rule that decides which '
            'payroll run they belong to.',
            header='Notes'))

        return {
            'company': run.company if run else period.company,
            'sub_title': (run.run_name if run else period.period_name),
            'sections': sections,
        }

    @staticmethod
    def _payment_methods(records):
        """``{employee_id: method}`` in one query rather than one per row.

        The employee's standing preference, used only for a record that has no recorded
        method of its own — an unpaid one, or one paid before payroll stamped it.
        """
        from ...models import PaymentMethod

        methods = {}
        rows = (PaymentMethod.objects
                .filter(employee__in=[record.employee_id for record in records])
                .order_by('-is_primary')
                .values_list('employee_id', 'method_type'))
        for employee_id, method_type in rows:
            methods.setdefault(employee_id, method_type)
        return methods

    @staticmethod
    def _vouchers(records):
        """``{(run_id, batch_seq): voucher}`` for every batch on this report.

        One query for the whole report rather than one per row. Keyed on the pair because
        a pay-period report spans several runs and batch sequences are only unique within
        a run.
        """
        from ...models import ERPVoucherReference

        keys = {(record.payroll_run_id, record.disbursement_batch_seq)
                for record in records if record.disbursement_batch_seq}
        if not keys:
            return {}

        source_ids = [f'{run_id}:{batch}' for run_id, batch in keys]
        found = {}
        for reference in ERPVoucherReference.objects.filter(
                source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
                source_id__in=source_ids):
            run_id, _, batch = reference.source_id.partition(':')
            found[(int(run_id), batch)] = reference
        return found

    @staticmethod
    def _advices(records):
        """``{(run_id, batch_seq): reference_no}`` — the letter each batch was paid against.

        Blank for a batch paid without one, which is normal for cash and for a company
        that writes its own letters outside the system.
        """
        from ...models import BankAdvice

        run_ids = {record.payroll_run_id for record in records}
        if not run_ids:
            return {}
        return {
            (advice.payroll_run_id, advice.disbursement_batch_seq): advice.reference_no
            for advice in BankAdvice.objects.filter(
                payroll_run_id__in=run_ids).exclude(disbursement_batch_seq='')
        }

    @staticmethod
    def _row(record, methods, vouchers, advices):
        key = (record.payroll_run_id, record.disbursement_batch_seq)
        voucher = vouchers.get(key)
        # The recorded method first; the standing preference only where nothing was
        # recorded, and then only for someone not yet paid — claiming a preference as
        # fact on a completed payment is the bug this replaced.
        if record.payment_method:
            method = record.payment_method
        elif record.is_paid:
            method = UNRECORDED
        else:
            method = methods.get(record.employee_id) or 'Not set'

        row = pr.employee_row(record)
        row.update({
            'payment_method': method,
            'net_salary': pr.money(record.net_salary),
            'status': 'Paid' if record.is_paid else 'Unpaid',
            'payment_date': record.payment_date or '—',
            'batch': record.disbursement_batch_seq or '—',
            'account': record.paid_from_account_id or '—',
            'voucher_no': (voucher.voucher_no if voucher else None) or '—',
            'voucher_status': (voucher.get_status_display() if voucher else '—'),
            'advice_ref': advices.get(key) or '—',
        })
        return row

    @staticmethod
    def _by_location(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(
                row['location'],
                {'location': row['location'], 'paid': ZERO, 'unpaid': ZERO,
                 'headcount': 0})
            bucket['headcount'] += 1
            key = 'paid' if row['status'] == 'Paid' else 'unpaid'
            bucket[key] += row['net_salary']

        return breakdown_section(
            'By Location', sorted(buckets.values(), key=lambda b: -b['unpaid']),
            [column('location', 'Location', width=1.4),
             column('headcount', 'Employees', FMT_INT, width=0.8),
             column('paid', 'Disbursed', FMT_MONEY, width=1.1),
             column('unpaid', 'Outstanding', FMT_MONEY, width=1.1)],
            chart=chart('stacked_bar', 'location', 'unpaid',
                        title='Disbursed vs Outstanding',
                        series=[('paid', 'Disbursed'), ('unpaid', 'Outstanding')]),
            totals={'headcount': 'sum', 'paid': 'sum', 'unpaid': 'sum'})

    @staticmethod
    def _by_method(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(
                row['payment_method'],
                {'method': row['payment_method'], 'headcount': 0, 'amount': ZERO})
            bucket['headcount'] += 1
            bucket['amount'] += row['net_salary']

        return breakdown_section(
            'By Payment Method', sorted(buckets.values(), key=lambda b: -b['amount']),
            [column('method', 'Method', width=1.4),
             column('headcount', 'Employees', FMT_INT, width=0.8),
             column('amount', 'Amount', FMT_MONEY, width=1.2)],
            chart=chart('donut', 'method', 'amount', title='By Payment Method'),
            share_column='amount',
            totals={'headcount': 'sum', 'amount': 'sum'})
