"""
Payroll analytics: where payroll stands, what it cost, and what will break.

Three things about this module are decisions rather than mechanics, and each one
is the reason a naive version would be wrong.

**1. One company at a time.** A pay period belongs to a company. Two companies
run different periods, with different names, different dates and different
statuses, and there is no calendar they share. Summing "January" across them
produces an axis that does not exist. So every provider here resolves exactly
one company -- the selected one, or the caller's only one -- and returns
`needs_company` rather than inventing a cross-company total when the caller
holds several and has chosen none. The frontend renders that as a prompt, not as
an error and not as a zero.

**2. Nothing is aggregated from a run's cached totals.** `PayrollRun` caches
`total_gross_pay`, `total_deductions` and `total_net_pay` for every employee in
the run. Those are the run's figures, not the caller's: a location-scoped HR
officer reading them would be handed the whole company's payroll under their own
location's heading. Every figure here is computed from `PayrollRecord` rows that
have passed through `ScopeFilter.by_employee`, which is the same population
`hr.workforce_summary` counts, so headcount on one tab and the payroll denominator
on another reconcile by construction.

Scoping a record by its employee also settles an ambiguity worth naming: a
payroll record carries no location of its own, so it is attributed to the
employee's *current* working location. An employee who transferred in March
appears under their new location for January's payroll too. The alternative --
`PayrollRun.location`, a many-to-many that a run may set to several locations at
once -- cannot attribute an individual record at all.

**3. The money maths is borrowed, never rewritten.** Every deduction, allowance,
overtime and bonus component on `PayrollRecord` is a `JSONField` holding
`{description: amount}`; `records.aggregate(Sum('overtime'))` is not slow, it is
a `FieldError`. `service_payroll.utils.utils_payroll.summary` already does this
correctly and is what the payroll summary endpoint and the pay-period dashboard
both use, so the dashboard cannot disagree with the record sheet. The forward
recovery figures come from `service_payroll.reports.base.recovery`, which is what
the loan and advance forecast reports are built on.

The one thing this module does NOT reuse is `service_payroll.reports.dashboard.
utils.ModuleDashboard`. Its maths is right, but it scopes to a company and
nothing else -- no location, no department -- so calling it from a
location-filtered tab would leak exactly the population the filter was set to
exclude. Its underlying `recovery` primitives are used instead, over a scoped
queryset.
"""
import datetime as dt
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Exists, OuterRef, Q, Sum

from business_company.models import Company
from dashboard.core import features as F
from dashboard.core import params as param_utils
from dashboard.core.cache import TTL_HISTORICAL, TTL_SERIES, TTL_TODAY
from dashboard.core.errors import BadParameter
from dashboard.core.provider import AnalyticsProvider, register
from salary_appraisal.models import SalaryIncrementRequest
from service_payroll.models import (
    EmployeeLoan,
    ERPVoucherReference,
    PayPeriod,
    PayrollRecord,
    PayrollRun,
    SalaryAdvance,
)
from dashboard.providers.workforce import DEPARTED_STATUSES
from service_payroll.reports.base import recovery
from service_payroll.utils.utils_payroll import summary as payroll_summary
from service_payroll.utils.utils_payroll.deductions.ordering import (
    DEDUCTION_FAMILY_ORDER,
)

PAYROLL = 'payroll'

ZERO = Decimal('0.00')

#: Runs whose records are not money that moved. Excluded from every total, for
#: the reason `PayPeriodDashboard` gives: a cancelled run's records would
#: otherwise inflate the period.
DEAD_RUN_STATUSES = ('CANCELLED',)

#: Run statuses meaning the money is committed -- the figures will not change
#: again except by an explicit reversal. What the forecast may use as its base.
SETTLED_RUN_STATUSES = ('FINALIZED', 'APPROVED', 'PAID')

#: Display names for the deduction families. The same labels the pay-period
#: dashboard uses, so the tab and the period page name them identically.
FAMILY_LABELS = {
    'attendance_deductions': 'Attendance',
    'regular_deductions': 'Regular deductions',
    'tax_deductions': 'Tax',
    'loan_deductions': 'Loan recovery',
    'advance_deductions': 'Advance recovery',
    'outstanding_deductions': 'Arrears recovered',
}

#: Matched to the report engine's palette, so a status reads the same on the
#: dashboard, in a PDF and in a preview.
RUN_STATUS_VARIANTS = {
    'DRAFT': 'secondary', 'CALCULATED': 'info', 'FINALIZED': 'warning',
    'APPROVED': 'primary', 'PAID': 'success', 'CANCELLED': 'secondary',
}
PERIOD_STATUS_VARIANTS = {
    'OPEN': 'secondary', 'PROCESSING': 'info',
    'CLOSED': 'warning', 'FINALIZED': 'success',
}

#: How many periods the trend and the table cover. A year of monthly payroll is
#: a readable chart and the span a manager compares against; it is a
#: presentation choice, not a domain rule.
HISTORY_PERIODS = 12

#: Rows in each "biggest first" list. Anyone who needs the whole list has the
#: report behind the same filters.
TOP_N = 10

#: A run that has been calculated but not finalised, or finalised but not
#: approved, for longer than this is stuck rather than in progress. Payroll is
#: monthly; a fortnight of no movement is somebody having forgotten.
STALE_RUN_DAYS = 14


def _money(value):
    """Money as a string, so no decimal precision is lost crossing JSON."""
    return str(Decimal(str(value or 0)).quantize(Decimal('0.01')))


def _ratio(part, whole):
    part, whole = Decimal(str(part or 0)), Decimal(str(whole or 0))
    return float(part / whole * 100) if whole > ZERO else None


def _label(value, fallback='Unassigned'):
    return value if value else fallback


class PayrollProvider(AnalyticsProvider):
    """
    Everything on the Payroll tab.

    `requires` names two features because two different people open this tab and
    they hold different grants. `payroll-reports` is the analyst who reads the
    numbers; `payroll-run-management` is the operator who produces them, and an
    operator who can open every run in a period can obviously see that period's
    totals. Gating on the report feature alone would blank the tab for the person
    who runs payroll. This is the precedent `service_payroll/reports/dashboard/
    views.py` already set for the loan and advance dashboards: "the dashboard
    sits on the management list page and shows a summary of records the user can
    already open, so a separate permission could only ever blank the page for
    somebody looking straight at the data it summarises."
    """

    tab = PAYROLL
    requires = ((F.PAYROLL_REPORTS, F.VIEW), (F.PAYROLL_RUN_MANAGEMENT, F.VIEW))
    cache_domains = ('payroll',)

    # ------------------------------------------------------------------
    # the one company

    def resolve_company(self):
        """
        The single company these figures describe, or `None`.

        `None` is not a failure. It means the caller holds several companies and
        has not chosen one, and the honest answer is to ask rather than to sum
        periods that do not correspond.
        """
        company_ids = self.context.scoped_company_ids
        if len(company_ids) != 1:
            return None
        return Company.objects.filter(pk=company_ids[0]).first()

    @staticmethod
    def needs_company(company_ids):
        """The payload every provider returns when no single company is resolved."""
        return {
            'needs_company': True,
            'company_count': len(company_ids),
            'reason': (
                'Pay periods belong to a company, and two companies do not share '
                'one. Choose a company to see its payroll.'
            ),
        }

    # ------------------------------------------------------------------
    # the period

    def periods_for(self, company, limit=None):
        """The company's pay periods, most recent first."""
        queryset = PayPeriod.objects.filter(company=company).order_by('-start_date', '-pk')
        return list(queryset[:limit] if limit else queryset)

    def resolve_period(self, company):
        """
        Which period the tab is showing.

        `?pay_period=<id>` when the caller picked one -- validated against the
        company, so an id from another company is a 400 rather than a silent
        empty page.

        Otherwise the most recent period payroll has actually been run in, NOT
        simply the most recent period that has started. Companies here generate
        periods a year ahead: this deployment has September through December
        2026 sitting OPEN and empty while payroll has been run through August.
        Defaulting to "has started" opened the tab on an empty September and
        announced that 347 of 347 employees had no payroll record -- true,
        useless and alarming. `recovery.future_periods` documents four copies of
        the same trap from the other direction.

        The fallbacks then run in decreasing order of usefulness: a period that
        has started, so a company running its first payroll sees the one it is
        working on; then the earliest period at all, so a company whose periods
        are entirely in the future sees something rather than nothing.
        """
        requested = param_utils.get_int(self.context.request.query_params, 'pay_period')
        if requested is not None:
            period = PayPeriod.objects.filter(pk=requested, company=company).first()
            if period is None:
                raise BadParameter("'pay_period' is not a pay period of this company.")
            return period

        # `Exists`, not `.exclude(payrollrun__status__in=...)`. Excluding across
        # a reverse foreign key drops a row when ANY related object matches, so
        # the chained form would have thrown away a period holding one paid run
        # and one cancelled one -- which is the normal shape of a period somebody
        # restarted.
        live_runs = (PayrollRun.objects
                     .filter(pay_period=OuterRef('pk'))
                     .exclude(status__in=DEAD_RUN_STATUSES))
        with_payroll = (PayPeriod.objects
                        .filter(company=company)
                        .filter(Exists(live_runs))
                        .order_by('-start_date', '-pk')
                        .first())
        if with_payroll is not None:
            return with_payroll

        started = (PayPeriod.objects
                   .filter(company=company, start_date__lte=self.context.as_of)
                   .order_by('-start_date', '-pk')
                   .first())
        if started is not None:
            return started
        return (PayPeriod.objects.filter(company=company)
                .order_by('start_date', 'pk').first())

    def cache_extra(self):
        """
        The selected period is part of the answer, so it is part of the key.

        Without this, two callers looking at two different periods of the same
        company would share one cache entry and each see the other's month.
        """
        return {'pay_period': param_utils.get_int(
            self.context.request.query_params, 'pay_period')}

    @staticmethod
    def period_facts(period):
        if period is None:
            return None
        return {
            'id': period.pk,
            'name': period.period_name,
            'start_date': period.start_date.isoformat(),
            'end_date': period.end_date.isoformat(),
            'payment_date': period.payment_date.isoformat(),
            'status': period.status,
            'status_variant': PERIOD_STATUS_VARIANTS.get(period.status, 'secondary'),
            'payroll_processed_date': (period.payroll_processed_date.isoformat()
                                       if period.payroll_processed_date else None),
            'payroll_finalized_date': (period.payroll_finalized_date.isoformat()
                                       if period.payroll_finalized_date else None),
        }

    # ------------------------------------------------------------------
    # the scoped records

    def runs_in(self, period, include_dead=False):
        queryset = PayrollRun.objects.filter(pay_period=period)
        if not include_dead:
            queryset = queryset.exclude(status__in=DEAD_RUN_STATUSES)
        return queryset

    def records_in(self, period):
        """
        The caller's own slice of one period's payroll.

        `by_employee` is what makes this the caller's slice rather than the
        company's: it applies company, location and department together and has
        no argument that turns any of them off.
        """
        return self.scope.by_employee(
            PayrollRecord.objects
            .filter(payroll_run__pay_period=period)
            .exclude(payroll_run__status__in=DEAD_RUN_STATUSES)
        )


@register
class PayrollSummaryProvider(PayrollProvider):
    """Where one pay period stands: what it cost, who is paid, who is missing."""

    key = 'payroll.summary'
    widget = 'payroll.summary'
    # Short, because "who has been paid" changes while somebody is watching it.
    cache_ttl = TTL_TODAY

    def build(self):
        company = self.resolve_company()
        if company is None:
            return self.needs_company(self.context.scoped_company_ids)

        period = self.resolve_period(company)
        if period is None:
            return {
                'company': {'id': company.pk, 'name': company.name},
                'period': None,
                'periods_exist': False,
            }

        records = list(
            self.records_in(period)
            .select_related('employee', 'payroll_run')
        )
        totals = payroll_summary.summarise(
            PayrollRecord.objects.filter(pk__in=[r.pk for r in records])
        )

        paid = [record for record in records if record.is_paid]
        paid_amount = sum((Decimal(str(r.net_salary)) for r in paid), ZERO)
        net_total = sum((Decimal(str(r.net_salary)) for r in records), ZERO)

        return {
            'company': {'id': company.pk, 'name': company.name},
            'period': self.period_facts(period),
            'periods_exist': True,
            'runs': self._runs(period),
            'totals': {
                'employees': totals['total_employees'],
                'gross': _money(totals['total_gross_pay']),
                'deductions': _money(totals['total_deductions']),
                'net': _money(totals['total_net_pay']),
                'allowances': _money(totals['total_allowances']),
                'overtime': _money(totals['total_overtime']),
                'bonuses': _money(totals['total_bonuses']),
            },
            'disbursement': {
                'paid_count': len(paid),
                'paid_amount': _money(paid_amount),
                'unpaid_count': len(records) - len(paid),
                'unpaid_amount': _money(net_total - paid_amount),
                'rate': _ratio(paid_amount, net_total),
            },
            'coverage': self._coverage(period, records),
        }

    def _runs(self, period):
        """
        The period's runs and their statuses.

        Counted from the run rows themselves rather than from records, because a
        run with no employees yet is exactly the one worth seeing: it is the one
        somebody created and then forgot.
        """
        rows = (self.runs_in(period, include_dead=True)
                .values('status').annotate(total=Count('pk')))
        by_status = {row['status']: row['total'] for row in rows}
        return {
            'total': sum(by_status.values()),
            'by_status': [
                {'status': status, 'label': status.title(),
                 'variant': RUN_STATUS_VARIANTS.get(status, 'secondary'),
                 'count': count}
                for status, count in sorted(by_status.items(), key=lambda kv: -kv[1])
            ],
        }

    def _coverage(self, period, records):
        """
        Employees who should have a payroll record in this period and do not.

        The single most useful number on the tab and the one no existing screen
        shows: a payroll that ran successfully for 340 of 347 people looks
        finished from every angle except this one.

        **Employed at the time, not employed now.** The first version of this
        compared the period's records against everyone currently in scope, and
        on a historical period that is nonsense: opening June 2026 on this
        deployment announced that 293 of 347 people were missing, because the
        company had grown from 58 to 351 in the meantime. Nobody who joined in
        August was owed a June salary. Excluding them is what makes a non-zero
        figure mean something went wrong, rather than meaning the company hired
        somebody since.

        Leavers need no equivalent filter: `active_only=True` already restricts
        this to people still employed, and somebody who left mid-period and was
        paid for it appears in `records` regardless.
        """
        paid_ids = {record.employee_id for record in records}
        expected = self.scope.employees(active_only=True).filter(
            # A null joining date cannot be shown to postdate the period, so it
            # stays in: a missing date is itself a data gap worth surfacing, and
            # silently dropping those rows would hide people from the one check
            # that would have found them.
            Q(employee_joining_date__lte=period.end_date)
            | Q(employee_joining_date__isnull=True)
        )
        missing = expected.exclude(employee_id__in=paid_ids)
        return {
            'expected': expected.count(),
            'with_record': len(paid_ids),
            'missing': missing.count(),
            'sample': [
                {'employee_id': row['employee_id'],
                 'name': f"{row['employee_first_name']} {row['employee_last_name']}".strip(),
                 'department': _label(row['employee_department__name'])}
                for row in missing.values(
                    'employee_id', 'employee_first_name', 'employee_last_name',
                    'employee_department__name',
                )[:TOP_N]
            ],
            'basis': (
                'Employees in scope who had joined by the end of this period and '
                'have no record in any of its runs.'
            ),
            'as_of': period.end_date.isoformat(),
        }


@register
class PayrollPeriodsProvider(PayrollProvider):
    """
    The last twelve periods: cost, headcount and disbursement, per period.

    Feeds both the trend chart and the table beneath it. One endpoint rather than
    two because it is one query and one answer -- the chart and the table showing
    different numbers for the same month is a failure mode worth designing out.

    Only the four scalar columns are read here (`gross_salary`, `total_deductions`,
    `net_salary`, `is_paid`), so this is one grouped query over the whole history
    rather than the Python pass the JSON components would force. Twelve periods of
    a few thousand records each is not a page that should cost twelve seconds.
    """

    key = 'payroll.periods'
    widget = 'payroll.periods'
    cache_ttl = TTL_SERIES

    def build(self):
        company = self.resolve_company()
        if company is None:
            return self.needs_company(self.context.scoped_company_ids)

        periods = self.periods_for(company, limit=HISTORY_PERIODS)
        if not periods:
            return {'company': {'id': company.pk, 'name': company.name},
                    'periods': [], 'periods_exist': False}

        by_period = self._aggregate(periods)
        selected = self.resolve_period(company)

        rows = []
        # Oldest first: a trend read left to right is a trend forwards in time.
        for period in reversed(periods):
            totals = by_period.get(period.pk, {})
            net = totals.get('net') or ZERO
            paid = totals.get('paid_net') or ZERO
            rows.append({
                **self.period_facts(period),
                'employees': totals.get('employees') or 0,
                'gross': _money(totals.get('gross') or ZERO),
                'deductions': _money(totals.get('deductions') or ZERO),
                'net': _money(net),
                'paid_count': totals.get('paid_count') or 0,
                'paid_amount': _money(paid),
                'disbursement_rate': _ratio(paid, net),
                'is_selected': selected is not None and period.pk == selected.pk,
            })

        return {
            'company': {'id': company.pk, 'name': company.name},
            'periods_exist': True,
            'selected_period_id': selected.pk if selected else None,
            'periods': rows,
            'basis': (
                'Totals over the records this user may see, not the run totals. '
                'A location or department filter narrows these figures.'
            ),
        }

    def _aggregate(self, periods):
        rows = (
            self.scope.by_employee(
                PayrollRecord.objects
                .filter(payroll_run__pay_period__in=periods)
                .exclude(payroll_run__status__in=DEAD_RUN_STATUSES)
            )
            .values('payroll_run__pay_period')
            .annotate(
                employees=Count('pk'),
                gross=Sum('gross_salary'),
                deductions=Sum('total_deductions'),
                net=Sum('net_salary'),
                paid_count=Count('pk', filter=Q(is_paid=True)),
                paid_net=Sum('net_salary', filter=Q(is_paid=True)),
            )
        )
        return {row['payroll_run__pay_period']: row for row in rows}


@register
class PayrollDeductionsProvider(PayrollProvider):
    """
    What came off the salary, family by family, in the order the engine applies
    them.

    Ordered by the waterfall rather than by size, and that is the point: the
    family that runs last is the one that goes short when a salary cannot cover
    everything, so the sequence is what decides who gets paid. Sorting these by
    magnitude would produce a prettier chart that answers a different question.
    """

    key = 'payroll.deductions'
    widget = 'payroll.deductions'
    cache_ttl = TTL_HISTORICAL

    def build(self):
        company = self.resolve_company()
        if company is None:
            return self.needs_company(self.context.scoped_company_ids)

        period = self.resolve_period(company)
        if period is None:
            return {'company': {'id': company.pk, 'name': company.name},
                    'period': None, 'families': [], 'earnings': []}

        records = list(self.records_in(period))
        totals = payroll_summary.deduction_totals(records)
        earnings = payroll_summary.earning_totals(records)
        base = sum((Decimal(str(r.base_salary)) for r in records), ZERO)

        families = []
        for family in DEDUCTION_FAMILY_ORDER:
            field = payroll_summary.DEDUCTION_FIELD_BY_FAMILY[family]
            breakdown = payroll_summary.breakdown_json_field(records, field)
            if not breakdown and totals[family] <= ZERO:
                continue
            families.append({
                'family': family,
                'label': FAMILY_LABELS.get(family, family),
                'total': _money(totals[family]),
                'items': sorted(
                    ({'label': label, 'value': _money(value)}
                     for label, value in breakdown.items()),
                    key=lambda row: -Decimal(row['value']),
                )[:TOP_N],
            })

        return {
            'company': {'id': company.pk, 'name': company.name},
            'period': self.period_facts(period),
            'families': families,
            'earnings': [
                {'label': 'Base salary', 'value': _money(base)},
                {'label': 'Allowances', 'value': _money(earnings['allowances'])},
                {'label': 'Overtime', 'value': _money(earnings['overtime'])},
                {'label': 'Bonuses', 'value': _money(earnings['bonuses'])},
            ],
            'by_department': self._grouped(
                records,
                lambda r: _label(getattr(r.employee.employee_department, 'name', None)),
            ),
            'ordering_note': (
                'Families are listed in the order payroll applies them. The last '
                'family is the one short-paid when a salary cannot cover everything.'
            ),
        }

    def _grouped(self, records, key_of):
        buckets = defaultdict(lambda: {'count': 0, 'net': ZERO, 'gross': ZERO})
        for record in records:
            bucket = buckets[key_of(record)]
            bucket['count'] += 1
            bucket['net'] += Decimal(str(record.net_salary))
            bucket['gross'] += Decimal(str(record.gross_salary))
        rows = [{'label': label, 'count': bucket['count'],
                 'value': _money(bucket['net']), 'gross': _money(bucket['gross'])}
                for label, bucket in buckets.items()]
        return sorted(rows, key=lambda row: -Decimal(row['value']))[:TOP_N]

    def records_in(self, period):
        return super().records_in(period).select_related(
            'employee', 'employee__employee_department',
        )


@register
class PayrollExceptionsProvider(PayrollProvider):
    """
    What is wrong with payroll right now, worst first.

    Five checks, and every one of them names something a person can go and fix
    today. The first is the reason the module exists at all: the salary accrual
    voucher posts from a Celery task, so when it fails nobody is watching, and
    `ERPVoucherReference` was added precisely so that an approved payroll run
    that never reached the ledger is discoverable before the month-end that does
    not reconcile. Until now nothing surfaced those rows.
    """

    key = 'payroll.exceptions'
    widget = 'payroll.exceptions'
    cache_ttl = TTL_TODAY
    cache_domains = ('payroll', 'employee')

    def build(self):
        company = self.resolve_company()
        if company is None:
            return self.needs_company(self.context.scoped_company_ids)

        period = self.resolve_period(company)
        records = list(self.records_in(period).select_related('employee')) if period else []

        groups = [
            self._failed_vouchers(company),
            self._stuck_runs(company),
            self._overdue_payments(company),
            self._zero_take_home(period, records),
            self._missing_records(period, records),
        ]
        groups = [group for group in groups if group['count']]

        return {
            'company': {'id': company.pk, 'name': company.name},
            'period': self.period_facts(period),
            'total': sum(group['count'] for group in groups),
            'groups': groups,
        }

    # -- the checks -----------------------------------------------------

    def _failed_vouchers(self, company):
        """
        Payroll postings ERP refused.

        Company-scoped only, not location-scoped: a voucher is raised for a run
        or a disbursement batch, neither of which belongs to a location. Showing
        it to everyone who holds the company is right -- it is a company-level
        failure, and hiding it from a location-filtered view would hide it from
        the person most likely to chase it.
        """
        failed = list(
            ERPVoucherReference.objects
            .filter(company=company, status=ERPVoucherReference.STATUS_FAILED)
            .order_by('-updated_at')[:TOP_N]
        )
        total = ERPVoucherReference.objects.filter(
            company=company, status=ERPVoucherReference.STATUS_FAILED).count()
        return {
            'key': 'failed_vouchers',
            'label': 'Payroll postings ERP rejected',
            'severity': 'danger',
            'count': total,
            'why': (
                'The accrual posts from a background task, so a failure is '
                'silent. These runs have not reached the ledger.'
            ),
            'rows': [{
                'id': row.pk,
                'title': row.get_source_type_display(),
                'subtitle': row.source_id,
                'amount': _money(row.amount),
                'attempts': row.attempts,
                # ERP's own message, verbatim: it names the account to set or
                # the employees to assign, and rewording it would lose the only
                # actionable part.
                'note': row.last_error or 'No message recorded.',
                'at': row.updated_at.isoformat() if row.updated_at else None,
            } for row in failed],
        }

    def _stuck_runs(self, company):
        """
        Runs calculated or finalised a fortnight ago and not moved since.

        Company-scoped only, for the same reason as the vouchers above: a run
        belongs to a company, and `PayrollRun.location` is a many-to-many a run
        may set to several locations at once, so there is no single location to
        attribute one to. A location-filtered reader still sees it, which is
        right -- a stalled run is everyone's problem until somebody moves it.
        """
        cutoff = self.context.as_of - dt.timedelta(days=STALE_RUN_DAYS)
        stuck = list(
            PayrollRun.objects
            .filter(company=company, status__in=('CALCULATED', 'FINALIZED'),
                    updated_at__date__lte=cutoff)
            .select_related('pay_period')
            .order_by('updated_at')[:TOP_N]
        )
        total = PayrollRun.objects.filter(
            company=company, status__in=('CALCULATED', 'FINALIZED'),
            updated_at__date__lte=cutoff).count()
        return {
            'key': 'stuck_runs',
            'label': f'Runs with no movement for {STALE_RUN_DAYS} days',
            'severity': 'warning',
            'count': total,
            'why': 'Calculated or finalised, but never approved or paid.',
            'rows': [{
                'id': run.pk,
                'title': run.run_name,
                'subtitle': run.pay_period.period_name,
                'amount': _money(run.total_net_pay),
                'note': run.status.title(),
                'at': run.updated_at.isoformat() if run.updated_at else None,
                'days': (self.context.as_of - run.updated_at.date()).days,
            } for run in stuck],
        }

    def _overdue_payments(self, company):
        """
        Records still unpaid after their period's payment date has passed.

        Scoped by employee, so a location-filtered caller sees their own people.
        Counted across every period rather than only the selected one, because an
        unpaid salary from three months ago is more urgent than one from this
        month, not less -- and looking only at the current period is exactly how
        it stays invisible.
        """
        overdue = self.scope.by_employee(
            PayrollRecord.objects
            .filter(payroll_run__pay_period__company=company,
                    payroll_run__pay_period__payment_date__lt=self.context.as_of,
                    is_paid=False)
            # A draft or merely calculated run has not been approved for
            # payment, so its records are not late -- they have not been due
            # yet. This also excludes cancelled runs, which is why there is no
            # separate guard for them: `SETTLED_RUN_STATUSES` does not contain
            # CANCELLED, and two rules for one thing invites somebody to change
            # only one of them.
            .filter(payroll_run__status__in=SETTLED_RUN_STATUSES)
        ).select_related('employee', 'payroll_run__pay_period')

        rows = list(overdue.order_by('payroll_run__pay_period__payment_date')[:TOP_N])
        return {
            'key': 'overdue_payments',
            'label': 'Approved salaries not marked paid',
            'severity': 'danger',
            'count': overdue.count(),
            'why': 'The payment date has passed and the record is still unpaid.',
            'rows': [{
                'id': record.pk,
                'title': record.employee.employee_full_name(),
                'subtitle': record.payroll_run.pay_period.period_name,
                'amount': _money(record.net_salary),
                'note': f'Due {record.payroll_run.pay_period.payment_date.isoformat()}',
                'days': (self.context.as_of
                         - record.payroll_run.pay_period.payment_date).days,
            } for record in rows],
        }

    def _zero_take_home(self, period, records):
        """
        People who earned something and take home nothing.

        Not a data error -- the waterfall is working as designed -- but it is the
        one payroll outcome somebody should look at before the money moves, and
        no screen has ever shown it.
        """
        if period is None:
            return {'key': 'zero_take_home', 'count': 0, 'rows': [],
                    'label': 'Nothing to take home', 'severity': 'warning', 'why': ''}

        hit = [record for record in records
               if Decimal(str(record.gross_salary)) > ZERO
               and Decimal(str(record.net_salary)) <= ZERO]
        return {
            'key': 'zero_take_home',
            'label': 'Nothing to take home',
            'severity': 'warning',
            'count': len(hit),
            'why': 'Deductions consumed the whole salary in this period.',
            'rows': [{
                'id': record.pk,
                'title': record.employee.employee_full_name(),
                'subtitle': record.employee.employee_id,
                'amount': _money(record.gross_salary),
                'note': f'{_money(record.total_deductions)} deducted',
            } for record in hit[:TOP_N]],
        }

    def _missing_records(self, period, records):
        """Employees in scope with no record in the selected period."""
        if period is None:
            return {'key': 'missing_records', 'count': 0, 'rows': [],
                    'label': 'No payroll record', 'severity': 'warning', 'why': ''}

        covered = {record.employee_id for record in records}
        # Same population as `PayrollSummaryProvider._coverage`, and it has to
        # stay the same: a headline saying five are missing above a queue listing
        # two hundred is worse than either number alone.
        missing = self.scope.employees(active_only=True).filter(
            Q(employee_joining_date__lte=period.end_date)
            | Q(employee_joining_date__isnull=True)
        ).exclude(employee_id__in=covered)
        return {
            'key': 'missing_records',
            'label': 'No payroll record this period',
            'severity': 'warning',
            'count': missing.count(),
            'why': 'Had joined by the end of the period, but is absent from every run in it.',
            'rows': [{
                'id': row['employee_id'],
                'title': f"{row['employee_first_name']} {row['employee_last_name']}".strip(),
                'subtitle': row['employee_id'],
                'note': _label(row['employee_department__name']),
            } for row in missing.values(
                'employee_id', 'employee_first_name', 'employee_last_name',
                'employee_department__name')[:TOP_N]],
        }


@register
class PayrollForecastProvider(PayrollProvider):
    """
    What the next pay period is likely to cost.

    There is no forecasting model in this codebase, and this does not invent one.
    It states a base and three adjustments, each derived from a record that
    already exists, and then names -- in the response, not only here -- everything
    it does not model. A forecast whose omissions are invisible is worse than no
    forecast, because it will be read as complete.

    Base: the most recent settled period's actual cost for this scope.
    Adjustments:
      * joiners since the base period who are still employed, at their salary
        structure's gross where one exists;
      * leavers since the base period, removed at their own last actual cost;
      * approved salary increments effective before the next period ends and not
        yet applied, at the difference they will make.
    Committed recovery -- loan and advance installments due next period -- is
    reported beside the estimate rather than inside it: it is a deduction, so it
    lowers net pay without lowering the company's cost, and folding it into one
    number would conflate the two.
    """

    key = 'payroll.forecast'
    widget = 'payroll.forecast'
    cache_ttl = TTL_HISTORICAL
    cache_domains = ('payroll', 'employee')

    def cache_extra(self):
        """
        The forecast does not read `?pay_period=`: it picks its own base and its
        own horizon. Inheriting the base class's key would split one answer
        across twelve cache entries and recompute it every time somebody clicked
        a different month.
        """
        return None

    #: Stated on every response. These are not oversights; each depends on data
    #: that does not exist for a period that has not happened.
    NOT_MODELLED = (
        'Attendance-driven deductions, which need attendance that has not been '
        'recorded yet.',
        'Bonuses and overtime, which are approved per period rather than standing.',
        'Tax slab changes and new statutory deductions.',
    )

    def build(self):
        company = self.resolve_company()
        if company is None:
            return self.needs_company(self.context.scoped_company_ids)

        base_period = self._base_period(company)
        next_period = self._next_period(company)

        if base_period is None:
            return {
                'company': {'id': company.pk, 'name': company.name},
                'base_period': None,
                'next_period': self.period_facts(next_period),
                'estimate': None,
                'reason': (
                    'No finalised, approved or paid period to forecast from. An '
                    'estimate would be a guess rather than a projection.'
                ),
                'not_modelled': list(self.NOT_MODELLED),
            }

        base = self._base_totals(base_period)
        joiners, joiner_cost = self._joiners(base_period)
        leavers, leaver_cost = self._leavers(base_period)
        increments, increment_cost = self._increments(company, next_period)

        estimated_gross = (Decimal(base['gross']) + joiner_cost
                           - leaver_cost + increment_cost)

        return {
            'company': {'id': company.pk, 'name': company.name},
            'base_period': self.period_facts(base_period),
            'next_period': self.period_facts(next_period),
            'base': base,
            'adjustments': [
                {'key': 'joiners', 'label': 'Joiners since the base period',
                 'count': joiners, 'amount': _money(joiner_cost), 'direction': 'up',
                 'basis': 'Base salary of their current salary assignment, '
                          'excluding allowances.'},
                {'key': 'leavers', 'label': 'Leavers since the base period',
                 'count': leavers, 'amount': _money(leaver_cost), 'direction': 'down',
                 'basis': 'Their own gross in the base period.'},
                {'key': 'increments', 'label': 'Approved increments taking effect',
                 'count': increments, 'amount': _money(increment_cost), 'direction': 'up',
                 'basis': 'Approved, not yet applied, effective before the period ends.'},
            ],
            'estimate': {
                'gross': _money(estimated_gross),
                'change': _money(estimated_gross - Decimal(base['gross'])),
                'change_percent': _ratio(
                    estimated_gross - Decimal(base['gross']), Decimal(base['gross'])),
                'label': 'Estimated',
            },
            'committed_recovery': self._recovery(company, next_period),
            'not_modelled': list(self.NOT_MODELLED),
        }

    # -- pieces ---------------------------------------------------------

    def _base_period(self, company):
        """
        The most recent period whose money is settled.

        A period whose runs are still DRAFT or CALCULATED has figures that will
        change, so forecasting from it forecasts from a work in progress.
        """
        settled = (PayPeriod.objects
                   .filter(company=company,
                           payrollrun__status__in=SETTLED_RUN_STATUSES)
                   .distinct()
                   .order_by('-start_date', '-pk'))
        return settled.first()

    def _next_period(self, company):
        """
        The period the forecast is for.

        `recovery.future_periods` rather than a fresh query: it anchors forwards
        off the last period payroll actually processed, which is what stops a
        company with nine stale OPEN periods behind it from "forecasting" a month
        that already happened. Four separate copies of that bug are documented at
        its definition.
        """
        upcoming = recovery.future_periods(company, count=1, as_of=self.context.as_of)
        return upcoming[0] if upcoming else None

    def _base_totals(self, period):
        rows = self.records_in(period).aggregate(
            employees=Count('pk'),
            gross=Sum('gross_salary'),
            deductions=Sum('total_deductions'),
            net=Sum('net_salary'),
        )
        return {
            'employees': rows['employees'] or 0,
            'gross': _money(rows['gross'] or ZERO),
            'deductions': _money(rows['deductions'] or ZERO),
            'net': _money(rows['net'] or ZERO),
        }

    def _joiners(self, base_period):
        """
        Employees who joined after the base period and are still here.

        Costed from `EmployeeSalaryStructure` through `recovery.monthly_gross_map`,
        because they have no payroll history to average. That helper returns the
        BASE salary, deliberately -- allowances vary per run, and projecting them
        would overstate the joiner. So this adjustment understates a joiner by
        their standing allowances, which is the honest direction to be wrong in
        and is said on the response.

        Somebody with no active salary assignment is absent from the map and
        contributes zero while still being counted, so the count and the amount
        disagreeing is itself the signal that a structure is missing.
        """
        joined = self.scope.employees(active_only=True).filter(
            employee_joining_date__gt=base_period.end_date)
        employee_ids = list(joined.values_list('employee_id', flat=True))
        if not employee_ids:
            return 0, ZERO

        gross_by_employee = recovery.monthly_gross_map(
            employee_ids, as_of=self.context.as_of)
        total = sum((Decimal(str(value)) for value in gross_by_employee.values()), ZERO)
        return len(employee_ids), total

    def _leavers(self, base_period):
        """
        People who left after the base period, removed at their own base cost.

        Their actual gross in that period, not an average: the average is wrong
        by exactly the amount that makes senior departures look like junior ones.
        """
        gone = self.scope.employees(active_only=False).filter(
            Q(employee_termination_date__gt=base_period.end_date)
            | Q(employee_resigned_date__gt=base_period.end_date)
            | Q(employee_retired_date__gt=base_period.end_date),
            employee_status__in=DEPARTED_STATUSES,
        )

        employee_ids = list(gone.values_list('employee_id', flat=True))
        if not employee_ids:
            return 0, ZERO

        total = (self.records_in(base_period)
                 .filter(employee_id__in=employee_ids)
                 .aggregate(total=Sum('gross_salary'))['total'])
        return len(employee_ids), Decimal(str(total or 0))

    def _increments(self, company, next_period):
        """
        Approved salary increments that will land before the next period ends.

        `is_applied=False` matters: an increment already applied is in the
        employee's structure and therefore already in the base, and counting it
        again would double it.
        """
        horizon = next_period.end_date if next_period else self.context.as_of
        approved = self.scope.by_employee(
            SalaryIncrementRequest.objects.filter(
                company=company, status='Approved', is_applied=False,
                effective_from__isnull=False, effective_from__lte=horizon,
            )
        )
        rows = list(approved.values('final_salary', 'current_salary'))
        total = sum(
            (Decimal(str(row['final_salary'] or 0))
             - Decimal(str(row['current_salary'] or 0))
             for row in rows),
            ZERO,
        )
        # A negative total would mean approved pay cuts. Reported as it is
        # rather than clamped: the number is what the records say.
        return len(rows), total

    def _recovery(self, company, next_period):
        """
        Loan and advance installments committed to the next period.

        `recovery.loan_forward_schedule` is what the loan forecast report uses,
        over a queryset scoped through `by_employee`, so this figure and that
        report agree for the same filters -- and, unlike `ModuleDashboard`, this
        respects a location filter.
        """
        if next_period is None:
            return {'period': None, 'loans': _money(ZERO), 'advances': _money(ZERO),
                    'total': _money(ZERO)}

        loans = list(recovery.open_loans(
            self.scope.by_employee(EmployeeLoan.objects.all())))
        advances = list(recovery.open_advances(
            self.scope.by_employee(SalaryAdvance.objects.all())))

        loan_slots = recovery.loan_forward_schedule(loans, [next_period])
        advance_slots = recovery.advance_forward_schedule(advances, [next_period])
        loan_total = loan_slots[0]['total'] if loan_slots else ZERO
        advance_total = advance_slots[0]['total'] if advance_slots else ZERO

        return {
            'period': next_period.period_name,
            'loans': _money(loan_total),
            'advances': _money(advance_total),
            'total': _money(Decimal(str(loan_total)) + Decimal(str(advance_total))),
            'basis': (
                'Installments due from loans and advances that are open and have '
                'a balance. A deduction from net pay, not a change in cost.'
            ),
        }
