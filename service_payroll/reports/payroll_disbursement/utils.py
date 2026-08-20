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
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_PERCENT, BasePayrollRunReport, ZERO, breakdown_section,
    card, cards_section, chart, column, fmt_int, fmt_number, info_section,
    note_section, table_section, to_decimal,
)
from ..base import payroll_records as pr

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.7),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.2),
    column('location', 'Location', align='center', width=0.8),
    column('payment_method', 'Method', align='center', width=0.9),
    column('net_salary', 'Net Pay', FMT_MONEY, width=1.1),
    column('status', 'Status', align='center', width=0.8),
    column('payment_date', 'Paid On', align='center', width=0.9),
]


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
        rows = [self._row(record, methods) for record in records]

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

        sections.append(table_section(
            'Disbursement Detail', DETAIL_COLUMNS, rows,
            totals={'net_salary': 'sum'},
            empty_text='No payroll record matches these filters.'))

        sections.append(note_section(
            'A record is Paid once the ERP disbursement voucher for its batch has posted — '
            'the voucher is written before anything is marked paid, so a record shown as '
            'Paid always has an accounting entry behind it. '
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
        """``{employee_id: method}`` in one query rather than one per row."""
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
    def _row(record, methods):
        row = pr.employee_row(record)
        row.update({
            'payment_method': methods.get(record.employee_id) or 'Not set',
            'net_salary': pr.money(record.net_salary),
            'status': 'Paid' if record.is_paid else 'Unpaid',
            'payment_date': record.payment_date or '—',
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
