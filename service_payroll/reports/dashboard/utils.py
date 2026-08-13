"""
The company dashboard payload for one borrowing module.

One endpoint, one query pass, for what `/loan/loan-analytics` assembled from
seven separate calls. It is built on the same :mod:`..base.recovery` maths the
arrears and exposure reports use, so the number on the dashboard and the number
in the report are the same number — the previous page computed its own, and the
two could disagree.

Generic over :class:`..base.flavour.RecordFlavour`: loans and advances differ in
field names and in whether a type exists, not in what a manager needs to see.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum

from report_engine.formatting import ZERO, to_decimal

from ...models import LoanSignatoryApprovalLayer, SalaryAdvanceSignatoryApprovalLayer
from ..base import domain, recovery

#: How many periods of history the trend chart covers, and how far the forward
#: schedule projects. Six is a readable chart and a plausible planning horizon;
#: both are dashboard presentation choices, not domain rules.
TREND_PERIODS = 6
FORWARD_PERIODS = 6

#: Rows in each "worst first" list. The dashboard is a summary — anyone who
#: needs the full list has the report.
TOP_N = 8

#: Status colours, matched to the report engine's palette so a status reads the
#: same on the dashboard, in a PDF and in a preview.
STATUS_VARIANTS = {
    'DRAFT': 'secondary', 'PENDING': 'warning', 'APPROVED': 'info',
    'ACTIVE': 'primary', 'PAID': 'primary', 'COMPLETED': 'success',
    'RECOVERED': 'success', 'REJECTED': 'danger', 'CANCELLED': 'secondary',
}

LAYER_MODELS = {
    'loan': (LoanSignatoryApprovalLayer, 'loan'),
    'advance': (SalaryAdvanceSignatoryApprovalLayer, 'salary_advance'),
}


def _money(value):
    return str(to_decimal(value).quantize(Decimal('0.01')))


def _ratio(part, whole):
    part, whole = to_decimal(part), to_decimal(whole)
    return float(part / whole * 100) if whole > ZERO else None


class ModuleDashboard:
    """Builds the whole payload for one company and one module."""

    def __init__(self, flavour, company, as_of=None):
        self.flavour = flavour
        self.company = company
        self.as_of = as_of or date.today()

    # ── data ────────────────────────────────────────────────────────────────
    def _records(self):
        queryset = domain.scope_to_company(
            self.flavour.model.objects.all(), self.company)
        return queryset.select_related(
            'employee', 'employee__employee_department',
            'employee__employee_designation', *self.flavour.select_related())

    def build(self):
        records = list(self._records())
        periods = list(recovery.periods_for_company(self.company))
        past = [p for p in periods if p.start_date <= self.as_of]
        future = [p for p in periods if p.start_date > self.as_of]
        skips = (recovery.skipped_employee_ids_by_period(self.company, past)
                 if self.flavour.skippable else {})

        disbursed = [r for r in records
                     if r.status in self.flavour.disbursed_statuses]
        open_records = [r for r in records
                        if r.status in self.flavour.open_statuses
                        and to_decimal(r.remaining_balance) > ZERO]

        positions = {
            record.pk: self.flavour.arrears_fn(record, past, self.as_of, skips)
            for record in open_records
        }
        behind = [r for r in open_records if positions[r.pk]['in_arrears']]

        return {
            'module': self.flavour.key,
            'company': {'id': self.company.pk, 'name': self.company.name},
            'as_of': self.as_of.isoformat(),
            'kpis': self._kpis(records, disbursed, open_records, behind, positions, future),
            'by_status': self._by_status(records),
            'by_department': self._by_department(open_records),
            'by_type': self._by_type(open_records),
            'by_purpose': self._by_purpose(records),
            'trend': self._trend(past[-TREND_PERIODS:]),
            'forward': self._forward(open_records, future[:FORWARD_PERIODS]),
            'arrears': self._arrears_rows(behind, positions),
            'pending': self._pending_rows(records),
        }

    # ── KPI band ────────────────────────────────────────────────────────────
    def _kpis(self, records, disbursed, open_records, behind, positions, future):
        principal = sum((to_decimal(self.flavour.principal(r)) for r in disbursed), ZERO)
        recovered = sum((to_decimal(self.flavour.recovered(r)) for r in disbursed), ZERO)
        outstanding = sum((to_decimal(r.remaining_balance) for r in open_records), ZERO)
        shortfall = sum((positions[r.pk]['shortfall'] for r in behind), ZERO)

        schedule = self.flavour.schedule_fn(open_records, future[:1])
        due_next = schedule[0]['total'] if schedule else ZERO
        next_period = future[0].period_name if future else None

        pending = [r for r in records if r.status == 'PENDING']

        return {
            'outstanding': _money(outstanding),
            'disbursed': _money(principal),
            'collected': _money(recovered),
            'collection_rate': _ratio(recovered, principal),
            'open_count': len(open_records),
            'pending_count': len(pending),
            'pending_amount': _money(
                sum((to_decimal(self.flavour.principal(r)) for r in pending), ZERO)),
            'arrears_count': len(behind),
            'arrears_amount': _money(shortfall),
            'due_next_period': _money(due_next),
            'next_period_name': next_period,
            'borrower_count': len({r.employee_id for r in open_records}),
        }

    # ── breakdowns ──────────────────────────────────────────────────────────
    def _by_status(self, records):
        buckets = defaultdict(lambda: {'count': 0, 'amount': ZERO})
        labels = dict(self.flavour.status_choices)
        for record in records:
            bucket = buckets[record.status]
            bucket['count'] += 1
            bucket['amount'] += to_decimal(self.flavour.principal(record))
        return [
            {'status': status,
             'label': labels.get(status, status),
             'variant': STATUS_VARIANTS.get(status, 'secondary'),
             'count': bucket['count'],
             'value': _money(bucket['amount'])}
            for status, bucket in sorted(
                buckets.items(), key=lambda item: -item[1]['amount'])
        ]

    def _grouped_outstanding(self, records, key_of):
        buckets = defaultdict(lambda: ZERO)
        for record in records:
            buckets[key_of(record)] += to_decimal(record.remaining_balance)
        rows = [{'label': label, 'value': _money(value)}
                for label, value in buckets.items() if value > ZERO]
        return sorted(rows, key=lambda row: -Decimal(row['value']))[:TOP_N]

    def _by_department(self, open_records):
        return self._grouped_outstanding(
            open_records,
            lambda r: getattr(r.employee.employee_department, 'name', None) or 'Unassigned')

    def _by_type(self, open_records):
        if not self.flavour.has_type:
            return []
        return self._grouped_outstanding(
            open_records, lambda r: r.loan_type.loan_name if r.loan_type_id else 'Untyped')

    def _by_purpose(self, records):
        """What people are borrowing for — the reason `purpose` was added."""
        buckets = defaultdict(lambda: {'count': 0, 'amount': ZERO})
        for record in records:
            if record.status not in self.flavour.disbursed_statuses:
                continue
            label = record.get_purpose_display() if record.purpose else 'Not stated'
            buckets[label]['count'] += 1
            buckets[label]['amount'] += to_decimal(self.flavour.principal(record))
        rows = [{'label': label, 'value': _money(bucket['amount']),
                 'count': bucket['count']}
                for label, bucket in buckets.items() if bucket['amount'] > ZERO]
        return sorted(rows, key=lambda row: -Decimal(row['value']))[:TOP_N]

    # ── trend ───────────────────────────────────────────────────────────────
    def _trend(self, periods):
        """Disbursed vs collected per past pay period."""
        if not periods:
            return []
        raised_field = self.flavour.raised_field
        rows = []
        for period in periods:
            window = {f'{raised_field}__gte': period.start_date,
                      f'{raised_field}__lte': period.end_date}
            disbursed = (domain.scope_to_company(
                self.flavour.model.objects.filter(
                    status__in=self.flavour.disbursed_statuses, **window),
                self.company)
                .aggregate(total=Sum(self.flavour.principal_field))['total'])
            collected = self._collected_in(period)
            rows.append({
                'period': period.period_name,
                'disbursed': _money(disbursed or ZERO),
                'collected': _money(collected),
            })
        return rows

    def _collected_in(self, period):
        """Recovery booked against this pay period, from the module's ledger."""
        total = (domain.scope_to_company(
            self.flavour.recovery_model.objects.filter(pay_period=period), self.company)
            .aggregate(total=Sum(self.flavour.recovery_amount_field))['total'])
        return to_decimal(total or ZERO)

    # ── forward schedule ────────────────────────────────────────────────────
    def _forward(self, open_records, periods):
        schedule = self.flavour.schedule_fn(open_records, periods)
        return [{'period': slot['period'].period_name,
                 'amount': _money(slot['total']),
                 'count': len(slot['rows'])}
                for slot in schedule]

    # ── worst-first lists ───────────────────────────────────────────────────
    def _arrears_rows(self, behind, positions):
        rows = sorted(behind, key=lambda r: -positions[r.pk]['shortfall'])[:TOP_N]
        return [{
            'id': record.pk,
            'employee': record.employee.employee_full_name(),
            'employee_id': record.employee_id,
            'shortfall': _money(positions[record.pk]['shortfall']),
            'periods_behind': positions[record.pk]['genuine_periods'],
            'ageing_bucket': positions[record.pk]['ageing_bucket'],
            'outstanding': _money(record.remaining_balance),
        } for record in rows]

    def _pending_rows(self, records):
        """Applications awaiting approval, oldest first, with where they sit."""
        pending = sorted(
            (r for r in records if r.status == 'PENDING'),
            key=lambda r: self.flavour.raised_on(r) or self.as_of)[:TOP_N]
        if not pending:
            return []

        layer_model, field = LAYER_MODELS[self.flavour.key]
        stage = {}
        layers = (layer_model.objects
                  .filter(**{f'{field}__in': pending})
                  .order_by(field, 'layer_order'))
        for layer in layers:
            record_id = getattr(layer, f'{field}_id')
            if record_id not in stage and layer.status == 'Pending':
                stage[record_id] = layer

        rows = []
        for record in pending:
            raised = self.flavour.raised_on(record)
            layer = stage.get(record.pk)
            rows.append({
                'id': record.pk,
                'employee': record.employee.employee_full_name(),
                'employee_id': record.employee_id,
                'amount': _money(self.flavour.principal(record)),
                'raised_on': raised.isoformat() if raised else None,
                'days_waiting': (self.as_of - raised).days if raised else None,
                'stage': (layer.get_layer_type_display() if layer else 'Not started'),
            })
        return rows
