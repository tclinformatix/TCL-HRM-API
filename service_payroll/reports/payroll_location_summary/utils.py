"""
Location Breakdown — one row per location, with the departments inside it.

Replaces ``_export_location_pdf`` / ``_export_location_excel``, which were two separate
hand-rolled layouts of the same figures; when one was changed the other drifted. Here the
PDF and the Excel are generated from this one section list, so they cannot.

The location is the one an employee is *paid* against, not the one they work at — payroll
resolves that as salary location falling back to working location, and a report that used a
different rule would put people under a location that contradicts their payroll run.
"""

from ..base import (
    FMT_INT, FMT_MONEY, BasePayrollRunReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, group_row, info_section,
    note_section, subtotal_row, table_section,
)
from ..base import payroll_records as pr

DETAIL_COLUMNS = [
    column('department', 'Department', width=1.6),
    column('headcount', 'Employees', FMT_INT, align='center', width=0.9),
    column('gross', 'Total Monthly Salary', FMT_MONEY, width=1.1),
    column('deductions', 'Total Deductions', FMT_MONEY, width=1.1),
    column('net', 'Net Payable', FMT_MONEY, width=1.1),
    column('paid', 'Disbursed', FMT_MONEY, width=1.1),
    column('due', 'Due', FMT_MONEY, width=1.1),
]


class PayrollLocationSummaryReport(BasePayrollRunReport):
    REPORT_NAME = 'Payroll Location Breakdown'
    SHEET_TITLE = 'By Location'

    def build(self, params):
        run = self.ctx.resolve_payroll_run(params, required=False)
        period = None if run else self.ctx.resolve_pay_period(params, required=True)

        records, labels = pr.records_for(run=run, period=period, params=params)
        records = list(records)
        self.sheets = pr.sheets_for(records)
        totals = self._bucket(records, lambda _: None).get(None) or self._empty_bucket()

        grouped = self._grouped_rows(records)
        location_rows = self._location_rows(records)

        sections = [
            cards_section([
                card('Locations', fmt_int(len(location_rows)), 'primary', fmt=FMT_INT),
                card('Employees', fmt_int(len(records)), 'info', fmt=FMT_INT),
                card('Total Monthly Salary', fmt_number(totals['gross']), 'info',
                     fmt=FMT_MONEY),
                card('Net Payable', fmt_number(totals['net']), 'success',
                     fmt=FMT_MONEY),
            ]),
            info_section({
                'company': self.ctx.company_label(
                    run.company if run else period.company),
                'scope': (f'Payroll run: {run.run_name}' if run
                          else f'Pay period: {period.period_name} (all runs)'),
                'pay_period': (run.pay_period if run else period).period_name,
                'department': labels['department'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if location_rows:
            sections.append(breakdown_section(
                'By Location', location_rows,
                [column('location', 'Location', width=1.4),
                 column('headcount', 'Employees', FMT_INT, width=0.8),
                 column('gross', 'Total Monthly Salary', FMT_MONEY, width=1.1),
                 column('deductions', 'Total Deductions', FMT_MONEY, width=1.1),
                 column('net', 'Net Payable', FMT_MONEY, width=1.1),
                 column('paid', 'Disbursed', FMT_MONEY, width=1.1),
                 column('due', 'Due', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'location', 'net', title='Net Payable by Location'),
                totals={'headcount': 'sum', 'gross': 'sum', 'deductions': 'sum',
                        'net': 'sum', 'paid': 'sum', 'due': 'sum'}))

        sections.append(table_section(
            'Departments within each Location', DETAIL_COLUMNS, grouped,
            totals={'headcount': 'sum', 'gross': 'sum',
                    'deductions': 'sum', 'net': 'sum', 'paid': 'sum', 'due': 'sum'},
            grouped=True,
            empty_text='No payroll record matches these filters.'))

        sections.append(note_section(
            'Location is where the employee is paid against — the salary location, falling '
            'back to the working location — which is the same rule payroll uses to decide '
            'which run an employee belongs to — as it stood when each record was calculated, '
            'so later transfers do not move past pay. Due is Net Payable less what has been disbursed '
            'so far. "Unassigned" means neither was set, and those '
            'employees are still paid; they simply cannot be attributed to a site.',
            header='Notes'))

        return {
            'company': run.company if run else period.company,
            'sub_title': (run.run_name if run else period.period_name),
            'sections': sections,
        }

    @staticmethod
    def _empty_bucket():
        return {'headcount': 0, 'gross': ZERO, 'deductions': ZERO, 'net': ZERO, 'paid': ZERO}

    def _bucket(self, records, key_of):
        """Totals per ``key_of(record)``, in the payroll sheet's figures (pr.sheets_for)."""
        buckets = {}
        for record in records:
            label = key_of(record)
            bucket = buckets.setdefault(label, self._empty_bucket())
            sheet = self.sheets[record.pk]
            bucket['headcount'] += 1
            bucket['gross'] += pr.monthly_total(sheet)
            bucket['deductions'] += pr.deductions_total(sheet)
            bucket['net'] += pr.net_payable(sheet)
            # Part payments count as paid for the part that was paid.
            bucket['paid'] += record.paid_to_date
        return buckets

    def _location_rows(self, records):
        buckets = self._bucket(records, pr.effective_location)
        rows = [{'location': label,
                 'headcount': bucket['headcount'],
                 'gross': pr.money(bucket['gross']),
                 'deductions': pr.money(bucket['deductions']),
                 'net': pr.money(bucket['net']),
                 'paid': pr.money(bucket['paid']),
                 'due': pr.money(bucket['net'] - bucket['paid'])}
                for label, bucket in buckets.items()]
        return sorted(rows, key=lambda row: -row['net'])

    def _grouped_rows(self, records):
        """Departments nested under their location, each location subtotalled."""
        by_location = {}
        for record in records:
            by_location.setdefault(pr.effective_location(record), []).append(record)

        rows = []
        for location in sorted(by_location):
            own = by_location[location]
            rows.append(group_row(location))
            buckets = self._bucket(own, pr.department_of)
            for department in sorted(buckets):
                bucket = buckets[department]
                rows.append({
                    'department': department,
                    'headcount': bucket['headcount'],
                    'gross': pr.money(bucket['gross']),
                    'deductions': pr.money(bucket['deductions']),
                    'net': pr.money(bucket['net']),
                    'paid': pr.money(bucket['paid']),
                    'due': pr.money(bucket['net'] - bucket['paid']),
                })
            totals = self._bucket(own, lambda _: location)[location]
            rows.append(subtotal_row(f'{location} total', {
                'headcount': totals['headcount'],
                'gross': pr.money(totals['gross']),
                'deductions': pr.money(totals['deductions']),
                'net': pr.money(totals['net']),
                'paid': pr.money(totals['paid']),
                'due': pr.money(totals['net'] - totals['paid']),
            }))
        return rows
