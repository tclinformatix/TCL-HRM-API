"""
The pay-period dashboard: one period, every run in it, and what the money did.

Payroll had no pay-period detail page at all — a period was a row in a list and a small
read-only modal, and the only way to see what had actually happened in one was to open each
of its runs in turn and add them up by eye. This is the page that makes a period the entry
point it should be: what was paid, to whom, by which run, and what is still outstanding.

**One endpoint, sharing the reports' maths.** The same rule ``ModuleDashboard`` follows, and
for the same reason: its predecessor made seven calls and computed its own arrears, so the
dashboard and the report could disagree about the same company. Here the deduction figures
come from :mod:`...utils.utils_payroll.summary` — the module the payroll summary endpoint
uses — and the loan/advance recovery figures from :mod:`..base.recovery`, which is what the
forecast reports are built on. There is no second implementation to drift.

Records are read once and grouped in Python rather than re-queried per section. A period
holds at most a few thousand records, and every section needs the JSON blobs, which cannot
be aggregated in SQL anyway (see the summary module for why).
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from report_engine.formatting import ZERO, to_decimal

from ...models import PayrollRecord, PayrollRun
from ...utils.utils_payroll import summary
from ...utils.utils_payroll.deductions.ordering import DEDUCTION_FAMILY_ORDER
from ..base import recovery

#: Rows in each "biggest first" breakdown. Anyone who needs the full list has the report.
TOP_N = 10

#: Matched to the report engine's palette, so a status reads the same on the dashboard, in
#: a PDF and in a preview.
STATUS_VARIANTS = {
    'DRAFT': 'secondary', 'CALCULATED': 'info', 'FINALIZED': 'warning',
    'APPROVED': 'primary', 'PAID': 'success', 'CANCELLED': 'secondary',
}

#: Display names for the deduction families, in the order the waterfall applies them.
FAMILY_LABELS = {
    'attendance_deductions': 'Attendance',
    'regular_deductions': 'Regular Deductions',
    'tax_deductions': 'Tax',
    'loan_deductions': 'Loan Recovery',
    'advance_deductions': 'Advance Recovery',
    'outstanding_deductions': 'Arrears Recovered',
}


def _money(value):
    return str(to_decimal(value).quantize(Decimal('0.01')))


def _ratio(part, whole):
    part, whole = to_decimal(part), to_decimal(whole)
    return float(part / whole * 100) if whole > ZERO else None


class PayPeriodDashboard:
    """Builds the whole payload for one pay period."""

    def __init__(self, pay_period, as_of=None):
        self.pay_period = pay_period
        self.company = pay_period.company
        self.as_of = as_of or date.today()

    # ── data ────────────────────────────────────────────────────────────────
    def _runs(self):
        return list(
            PayrollRun.objects
            .filter(pay_period=self.pay_period)
            .prefetch_related('location')
            .order_by('created_at')
        )

    def _records(self, runs):
        return list(
            PayrollRecord.objects
            .filter(payroll_run__in=runs)
            .select_related(
                'employee', 'employee__employee_department',
                'employee__employee_salary_location',
                'employee__employee_working_location',
                'payroll_run',
            )
        )

    def build(self):
        runs = self._runs()
        # A cancelled run's records are not money that moved; they would otherwise inflate
        # every total on the page.
        live_runs = [run for run in runs if run.status != 'CANCELLED']
        records = self._records(live_runs)

        return {
            'pay_period': self._period_facts(),
            'as_of': self.as_of.isoformat(),
            'kpis': self._kpis(records, runs),
            'runs': [self._run_row(run) for run in runs],
            'deductions': self._deduction_families(records),
            'earnings': self._earnings(records),
            'by_location': self._by_location(records),
            'by_department': self._by_department(records),
            'disbursement': self._disbursement(records),
            'recovery': self._recovery(),
            'alerts': self._alerts(runs, records),
        }

    # ── the period itself ───────────────────────────────────────────────────
    def _period_facts(self):
        period = self.pay_period
        return {
            'id': period.pk,
            'name': period.period_name,
            'start_date': period.start_date.isoformat(),
            'end_date': period.end_date.isoformat(),
            'payment_date': period.payment_date.isoformat(),
            'status': period.status,
            'status_variant': STATUS_VARIANTS.get(period.status, 'secondary'),
            'payroll_processed_date': (period.payroll_processed_date.isoformat()
                                       if period.payroll_processed_date else None),
            'payroll_finalized_date': (period.payroll_finalized_date.isoformat()
                                       if period.payroll_finalized_date else None),
            'company': {'id': self.company.pk, 'name': self.company.name},
        }

    # ── KPI band ────────────────────────────────────────────────────────────
    def _kpis(self, records, runs):
        totals = summary.summarise(
            PayrollRecord.objects.filter(pk__in=[r.pk for r in records])
        )
        paid = [record for record in records if record.is_paid]
        unpaid = [record for record in records if not record.is_paid]

        return {
            'employee_count': len(records),
            'run_count': len(runs),
            'gross_pay': totals['total_gross_pay'] and _money(totals['total_gross_pay']),
            'total_deductions': _money(totals['total_deductions']),
            'net_pay': _money(totals['total_net_pay']),
            'paid_count': len(paid),
            'paid_amount': _money(sum((to_decimal(r.net_salary) for r in paid), ZERO)),
            'unpaid_count': len(unpaid),
            'unpaid_amount': _money(sum((to_decimal(r.net_salary) for r in unpaid), ZERO)),
            'disbursement_rate': _ratio(
                sum((to_decimal(r.net_salary) for r in paid), ZERO),
                sum((to_decimal(r.net_salary) for r in records), ZERO),
            ),
            # Raised this period vs collected against earlier periods — the two halves of
            # the arrears position, which a single "outstanding" figure conflates.
            'outstanding_raised': _money(
                summary.sum_json_field(records, 'outstanding_deductions_for_current_month')),
            'outstanding_recovered': _money(
                summary.sum_json_field(records, 'outstanding_deductions')),
        }

    # ── runs ────────────────────────────────────────────────────────────────
    def _run_row(self, run):
        """One row per run, with what that run can currently do.

        The actions are reported from the run's status rather than re-derived in the
        frontend, so the page cannot offer a transition the API will refuse.
        """
        return {
            'id': run.pk,
            'run_name': run.run_name,
            'status': run.status,
            'status_variant': STATUS_VARIANTS.get(run.status, 'secondary'),
            'locations': [{'id': loc.pk, 'name': loc.name, 'short_name': loc.short_name}
                          for loc in run.location.all()],
            'total_employees': run.total_employees,
            'total_gross_pay': _money(run.total_gross_pay),
            'total_deductions': _money(run.total_deductions),
            'total_net_pay': _money(run.total_net_pay),
            'created_at': run.created_at.isoformat() if run.created_at else None,
            'calculation_completed_at': (run.calculation_completed_at.isoformat()
                                         if run.calculation_completed_at else None),
            'finalized_at': run.finalized_at.isoformat() if run.finalized_at else None,
            'approved_at': run.approved_at.isoformat() if run.approved_at else None,
            'can_calculate': run.status in ('DRAFT', 'CALCULATED'),
            'can_add_employees': run.status in ('DRAFT', 'CALCULATED'),
            'can_finalize': run.status == 'CALCULATED',
            'can_mark_as_paid': run.status == 'APPROVED',
            'can_delete': run.status == 'DRAFT',
        }

    # ── breakdowns ──────────────────────────────────────────────────────────
    def _deduction_families(self, records):
        """Per-family totals in waterfall order, each with its own descriptions.

        Ordered by the family order rather than by size on purpose: this is the sequence
        the engine deducts in, and it is what decides who goes short when a salary cannot
        cover everything.
        """
        totals = summary.deduction_totals(records)
        rows = []
        for family in DEDUCTION_FAMILY_ORDER:
            field = summary.DEDUCTION_FIELD_BY_FAMILY[family]
            breakdown = summary.breakdown_json_field(records, field)
            if not breakdown:
                continue
            rows.append({
                'family': family,
                'label': FAMILY_LABELS.get(family, family),
                'total': _money(totals[family]),
                'items': sorted(
                    ({'label': label, 'value': _money(value)}
                     for label, value in breakdown.items()),
                    key=lambda row: -Decimal(row['value']),
                )[:TOP_N],
            })
        return rows

    def _earnings(self, records):
        totals = summary.earning_totals(records)
        base = sum((to_decimal(r.base_salary) for r in records), ZERO)
        return [
            {'label': 'Base Salary', 'value': _money(base)},
            {'label': 'Allowances', 'value': _money(totals['allowances'])},
            {'label': 'Overtime', 'value': _money(totals['overtime'])},
            {'label': 'Bonuses', 'value': _money(totals['bonuses'])},
        ]

    def _grouped(self, records, key_of):
        buckets = defaultdict(lambda: {'count': 0, 'net': ZERO, 'gross': ZERO})
        for record in records:
            bucket = buckets[key_of(record)]
            bucket['count'] += 1
            bucket['net'] += to_decimal(record.net_salary)
            bucket['gross'] += to_decimal(record.gross_salary)
        rows = [{'label': label, 'count': bucket['count'],
                 'value': _money(bucket['net']), 'gross': _money(bucket['gross'])}
                for label, bucket in buckets.items()]
        return sorted(rows, key=lambda row: -Decimal(row['value']))[:TOP_N]

    def _by_location(self, records):
        def location_of(record):
            employee = record.employee
            location = (employee.employee_salary_location
                        or employee.employee_working_location)
            if not location:
                return 'Unassigned'
            return location.short_name or location.name

        return self._grouped(records, location_of)

    def _by_department(self, records):
        return self._grouped(
            records,
            lambda r: getattr(r.employee.employee_department, 'name', None) or 'Unassigned',
        )

    def _disbursement(self, records):
        """Paid vs unpaid, per location — which batch still has to be sent."""
        buckets = defaultdict(lambda: {'paid': 0, 'unpaid': 0,
                                       'paid_amount': ZERO, 'unpaid_amount': ZERO})
        for record in records:
            employee = record.employee
            location = (employee.employee_salary_location
                        or employee.employee_working_location)
            label = (location.short_name or location.name) if location else 'Unassigned'
            bucket = buckets[label]
            if record.is_paid:
                bucket['paid'] += 1
                bucket['paid_amount'] += to_decimal(record.net_salary)
            else:
                bucket['unpaid'] += 1
                bucket['unpaid_amount'] += to_decimal(record.net_salary)

        return [
            {'label': label,
             'paid': bucket['paid'],
             'unpaid': bucket['unpaid'],
             'paid_amount': _money(bucket['paid_amount']),
             'unpaid_amount': _money(bucket['unpaid_amount'])}
            for label, bucket in sorted(buckets.items())
        ]

    # ── loan / advance recovery ─────────────────────────────────────────────
    def _recovery(self):
        """What this period is scheduled to recover, from the forecast reports' own maths."""
        from ...models import EmployeeLoan, SalaryAdvance

        loans = list(EmployeeLoan.objects.filter(
            employee__employee_company=self.company,
            status__in=recovery.LOAN_OPEN_STATUSES,
            remaining_balance__gt=0,
        ).select_related('employee'))
        advances = list(SalaryAdvance.objects.filter(
            employee__employee_company=self.company,
            status__in=recovery.ADVANCE_OPEN_STATUSES,
            remaining_balance__gt=0,
        ).select_related('employee'))

        periods = [self.pay_period]
        loan_schedule = recovery.loan_forward_schedule(loans, periods)
        advance_schedule = recovery.advance_forward_schedule(advances, periods)

        return {
            'loan_due': _money(loan_schedule[0]['total'] if loan_schedule else ZERO),
            'loan_count': len(loan_schedule[0]['rows']) if loan_schedule else 0,
            'advance_due': _money(advance_schedule[0]['total'] if advance_schedule else ZERO),
            'advance_count': len(advance_schedule[0]['rows']) if advance_schedule else 0,
        }

    # ── alerts ──────────────────────────────────────────────────────────────
    def _alerts(self, runs, records):
        """What needs attention, phrased as something to do.

        ``no_future_periods`` is here because pay periods are only ever created by an
        explicit "generate periods" call — payroll runs never create them. A company that
        generated twelve a year ago and consumed them gets silently empty forecasts
        everywhere, with nothing on any screen saying why.
        """
        alerts = []

        if not runs:
            alerts.append({
                'level': 'info',
                'message': 'No payroll run has been created for this pay period yet.',
                'action': 'create_run',
            })

        draft = [run for run in runs if run.status == 'DRAFT']
        if draft:
            alerts.append({
                'level': 'warning',
                'message': (f"{len(draft)} run(s) in this period have not been calculated: "
                            f"{', '.join(run.run_name for run in draft)}."),
                'action': 'calculate',
            })

        unpaid = [record for record in records if not record.is_paid]
        approved_unpaid = [record for record in unpaid
                           if record.payroll_run.status == 'APPROVED']
        if approved_unpaid:
            alerts.append({
                'level': 'warning',
                'message': (f'{len(approved_unpaid)} approved record(s) have not been '
                            f'disbursed.'),
                'action': 'disburse',
            })

        if not recovery.future_periods(self.company, count=1, as_of=self.as_of):
            alerts.append({
                'level': 'danger',
                'message': ('No future pay periods exist for this company. Loan and advance '
                            'recovery forecasts will be empty until periods are generated.'),
                'action': 'generate_periods',
            })

        return alerts
