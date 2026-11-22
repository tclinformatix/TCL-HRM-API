"""
Emergency Payout Register - every emergency advance and early payout a company recorded.

One row per record: who, which period, how much was asked for against what the system
predicted, how it was met (payroll or advance), how much has actually gone out, and how much
of that payroll has already recovered. Filtered by status, route, pay period, the usual
workforce filters, and a date range read against when the record was created or resolved.
"""
from decimal import Decimal

from django.db.models import Sum

from ...models import (
    AdvanceDisbursement, AdvanceRecovery, EmergencyAdvancePayout as Record, PayrollRecordPayment,
)
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseAdvanceReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, info_section, note_section,
    table_section, to_decimal,
)
from ..base.filters import EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts

DATE_BASES = {
    'created': ('created_at', 'Recorded'),
    'resolved': ('resolved_at', 'Resolved'),
    'route_started': ('route_started_at', 'Route started'),
}

DETAIL_COLUMNS = [
    column('record', 'Record', align='center', width=0.6),
    column('created', 'Recorded', FMT_DATE, align='center', width=0.8),
    column('employee_code', 'Emp. ID', align='center', width=0.8),
    column('employee', 'Employee', width=1.5),
    column('department', 'Department', width=1.1),
    column('pay_period', 'Pay Period', align='center', width=0.9),
    column('amount', 'Recorded', FMT_MONEY, width=1.0),
    column('predicted', 'Predicted Max', FMT_MONEY, width=1.0),
    column('over_cap', 'Above Max', FMT_MONEY, width=0.9),
    column('route', 'Route', align='center', width=0.8),
    column('paid', 'Paid Out', FMT_MONEY, width=1.0),
    column('recovered', 'Recovered', FMT_MONEY, width=1.0),
    column('status', 'Status', align='center', width=0.8),
    column('resolved', 'Resolved', FMT_DATE, align='center', width=0.8),
]


def _sum(queryset, field):
    return to_decimal(queryset.aggregate(total=Sum(field))['total'] or ZERO)


class EmergencyPayoutRegisterReport(BaseAdvanceReport):
    REPORT_NAME = 'Emergency Payout Register'
    SHEET_TITLE = 'Emergency Payouts'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, labels = self._queryset(params, company)
        rows = [self._row(record) for record in queryset]

        recorded = sum((r['amount'] for r in rows), ZERO)
        paid = sum((r['paid'] for r in rows), ZERO)
        recovered = sum((r['recovered'] for r in rows), ZERO)
        over = sum((r['over_cap'] for r in rows), ZERO)
        open_rows = [r for r in rows if r['status_code'] in Record.OPEN_STATUSES]

        sections = [
            cards_section([
                card('Records', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Recorded', fmt_number(recorded), 'info', excel_sum='amount', fmt=FMT_MONEY),
                card('Paid Out', fmt_number(paid), 'success', excel_sum='paid', fmt=FMT_MONEY),
                card('Still Open', fmt_int(len(open_rows)),
                     'warning' if open_rows else 'muted', fmt=FMT_INT),
                card('Above Predicted Max', fmt_number(over),
                     'danger' if over else 'muted', excel_sum='over_cap', fmt=FMT_MONEY),
                card('Recovered by Payroll', fmt_number(recovered), 'secondary',
                     excel_sum='recovered', fmt=FMT_MONEY),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'period': labels['period'],
                'status': labels['status'],
                'route': labels['route'],
                'pay_period': labels['pay_period'],
                'department': labels['department'],
                'designation': labels['designation'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]
        if rows:
            sections.append(self._breakdown(rows, 'status', 'By Status', 'donut'))
            sections.append(self._breakdown(rows, 'route', 'By Route', 'bar'))
            sections.append(self._breakdown(rows, 'pay_period', 'By Pay Period', 'bar'))
        sections.append(table_section(
            'Emergency Records', DETAIL_COLUMNS, rows,
            totals={'amount': 'sum', 'over_cap': 'sum', 'paid': 'sum', 'recovered': 'sum'},
            empty_text='No emergency record matches these filters.'))
        sections.append(note_section(
            'Predicted Max is what the system worked out could be paid when the record was made: '
            'the salary still owed (payroll route) or the advance limit (advance route). An amount '
            'above it was confirmed by whoever recorded it; payroll recovers advances in full from '
            'the next salary and carries forward what does not fit. Paid Out counts the payroll '
            'payment and every posted advance disbursement, including an excess advance raised '
            'for the part above the salary owed. Recovered is what payroll has deducted for those '
            'advances so far.', header='Notes'))
        return {'company': company, 'sub_title': labels['period'], 'sections': sections}

    # ── data ────────────────────────────────────────────────────────────────
    def _queryset(self, params, company):
        queryset = (Record.objects
                    .select_related('pay_period', 'payroll_payment', 'salary_advance',
                                    'excess_advance', *EMPLOYEE_SELECT_RELATED)
                    .order_by('-created_at', '-pk'))
        queryset = self.ctx.scope(queryset, company)
        labels = {}

        status = (params.get('status') or '').strip().upper()
        if status in dict(Record.STATUS_CHOICES):
            queryset = queryset.filter(status=status)
        labels['status'] = dict(Record.STATUS_CHOICES).get(status, 'All statuses')

        route = (params.get('route') or '').strip().upper()
        if route in dict(Record.ROUTE_CHOICES):
            queryset = queryset.filter(resolution_route=route)
        labels['route'] = dict(Record.ROUTE_CHOICES).get(route, 'All routes')

        pay_period = self.ctx.resolve_pay_period(params)
        if pay_period:
            queryset = queryset.filter(pay_period=pay_period)
        labels['pay_period'] = pay_period.period_name if pay_period else 'All pay periods'

        employee = self.ctx.resolve_employee(params)
        if employee:
            queryset = queryset.filter(employee=employee)

        basis = (params.get('date_basis') or 'created').strip().lower()
        field, basis_label = DATE_BASES.get(basis, DATE_BASES['created'])
        date_from, date_to = self.ctx.resolve_period(params)
        if date_from:
            queryset = queryset.filter(**{f'{field}__date__gte': date_from})
        if date_to:
            queryset = queryset.filter(**{f'{field}__date__lte': date_to})
        period = self.ctx.period_label(date_from, date_to)
        labels['period'] = f'{basis_label}: {period}' if (date_from or date_to) else period

        queryset, workforce = apply_workforce_filters(queryset, params)
        labels.update(workforce)
        return queryset, labels

    @staticmethod
    def _advance_paid(advance):
        if advance is None:
            return ZERO
        return _sum(AdvanceDisbursement.objects.filter(advance=advance, status='POSTED'),
                    'disbursed_amount')

    @staticmethod
    def _advance_recovered(advance):
        if advance is None:
            return ZERO
        return _sum(AdvanceRecovery.objects.filter(advance=advance), 'amount_recovered')

    def _row(self, record):
        payment = record.payroll_payment
        paid = (to_decimal(payment.amount)
                if payment and payment.status == PayrollRecordPayment.STATUS_POSTED else ZERO)
        paid += self._advance_paid(record.salary_advance) + self._advance_paid(record.excess_advance)
        recovered = (self._advance_recovered(record.salary_advance)
                     + self._advance_recovered(record.excess_advance))
        predicted = to_decimal(record.suggested_amount) if record.suggested_amount is not None else None
        amount = to_decimal(record.amount)
        return {
            'record': f'#{record.pk}',
            'created': record.created_at.date() if record.created_at else None,
            **employee_facts(record.employee),
            'pay_period': record.pay_period.period_name,
            'amount': amount,
            'predicted': predicted if predicted is not None else ZERO,
            'over_cap': (max(amount - predicted, ZERO)
                         if predicted is not None and record.over_cap_acknowledged else ZERO),
            'route': record.get_resolution_route_display() if record.resolution_route else 'Not started',
            'paid': paid,
            'recovered': recovered,
            'status': record.get_status_display(),
            'status_code': record.status,
            'resolved': record.resolved_at.date() if record.resolved_at else None,
        }

    @staticmethod
    def _breakdown(rows, key, title, kind):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row[key], {key: row[key], 'records': 0,
                                                   'amount': ZERO, 'paid': ZERO})
            bucket['records'] += 1
            bucket['amount'] += row['amount']
            bucket['paid'] += row['paid']
        return breakdown_section(
            title, sorted(buckets.values(), key=lambda b: -b['amount']),
            [column(key, title.replace('By ', ''), width=1.5),
             column('records', 'Records', FMT_INT, width=0.7),
             column('amount', 'Recorded', FMT_MONEY, width=1.1),
             column('paid', 'Paid Out', FMT_MONEY, width=1.1)],
            chart=chart(kind, key, 'amount', title=f'Recorded {title.lower()}'),
            share_column='amount',
            totals={'records': 'sum', 'amount': 'sum', 'paid': 'sum'})
