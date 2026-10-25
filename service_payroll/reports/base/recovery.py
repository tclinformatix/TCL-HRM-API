"""
Arrears, forward recovery schedule and affordability — the analysis the existing
loan and advance reports have never carried.

Today's reports print what *has* been recovered. Nothing anywhere answers the
three questions a payroll manager actually has:

* **Who is behind?** :func:`arrears` compares what should have been recovered by
  now against what actually was.
* **What is committed for next month?** :func:`forward_schedule` projects the
  per-period inflow from the outstanding balances.
* **Who is over-lent?** :func:`affordability` measures the installment and the
  outstanding balance against the employee's own salary.

The one distinction that makes the arrears report usable rather than alarming is
**skip attribution**. ``PayrollRun.skip_loan_for_employees`` lets a company
deliberately suspend loan deduction for named employees on a given run. Those
periods are not the borrower falling behind — they are the company's own
decision — so they are counted and reported separately, and an employee whose
entire shortfall is skip-attributed is not a defaulter. Salary advances have no
equivalent switch (payroll always recovers an advance), so their skip counts are
always zero.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Sum

from report_engine.formatting import ZERO, to_decimal

from ...models import (
    EmployeeLoan, EmployeeSalaryStructure, LoanRepayment, PayPeriod, PayrollRun,
    SalaryAdvance,
)

#: Loans/advances that have money out the door. A DRAFT, PENDING or merely APPROVED request
#: has not been disbursed, so it can be neither in arrears nor part of a schedule.
#:
#: These are **derived from the model constants, never restated**. They used to be written as
#: literals — ``('APPROVED', 'ACTIVE')`` and ``('APPROVED', 'PAID')`` — from before DISBURSED
#: existed. When disbursement started setting DISBURSED (and migration 0099 moved every
#: advance off the retired PAID), the literals silently stopped matching anything payroll
#: actually recovers from:
#:
#: * every advance being recovered sits at DISBURSED, so the advance forecasts returned
#:   nothing at all;
#: * a loan is DISBURSED from payout until its first repayment flips it to ACTIVE — exactly
#:   the window a forward schedule is for — so loans were invisible when they mattered most,
#:   while approved-but-unpaid loans were wrongly counted.
#:
#: ``EmployeeLoan`` documents this trap at its own RECOVERABLE_STATUSES. Deriving here means a
#: future status can only be added in one place. ``test_reporting_statuses_match_the_models``
#: fails if these ever drift again.
#: "Open" is the same question payroll asks before it deducts — money is out and the balance
#: is not settled — so it reads the recovery constants directly. The advance side additionally
#: keeps the retired PAID via ``PAID_STATUSES``, because rows written before migration 0099
#: may still carry it and a report that dropped them would under-state a real exposure.
LOAN_OPEN_STATUSES = tuple(EmployeeLoan.RECOVERABLE_STATUSES)
LOAN_DISBURSED_STATUSES = LOAN_OPEN_STATUSES + ('COMPLETED',)
ADVANCE_OPEN_STATUSES = tuple(SalaryAdvance.PAID_STATUSES)
ADVANCE_DISBURSED_STATUSES = ADVANCE_OPEN_STATUSES + ('RECOVERED',)

#: Ageing buckets, in periods behind. Ordered widest-last; the first bucket whose
#: bound the record does not exceed wins.
AGEING_BUCKETS = (
    (0, 'Current'),
    (1, '1 period'),
    (2, '2 periods'),
    (3, '3 periods'),
)
AGEING_OVERFLOW = '4+ periods'

#: Installment-to-gross ratios above which a record is flagged. Sourced from
#: nothing in the DB — these are reporting thresholds, deliberately visible here
#: rather than buried in a report so both modules flag consistently.
INSTALLMENT_BURDEN_THRESHOLD = Decimal('0.33')   # installment > 1/3 of gross
EXPOSURE_MULTIPLE_THRESHOLD = Decimal('3')       # outstanding > 3x gross


# ── period arithmetic ────────────────────────────────────────────────────────

def periods_for_company(company, upto=None, since=None):
    """The company's pay periods in chronological order, optionally bounded."""
    queryset = PayPeriod.objects.filter(company=company)
    if since is not None:
        queryset = queryset.filter(start_date__gte=since)
    if upto is not None:
        queryset = queryset.filter(start_date__lte=upto)
    return list(queryset.order_by('start_date'))


#: Pay-period states that money can no longer come back in. ``CLOSED`` is set when payroll
#: processes a period; ``FINALIZED`` is set when it is approved. Excluding only ``CLOSED`` —
#: which every copy of this query used to do — treated fully approved periods as upcoming.
SETTLED_PERIOD_STATUSES = ('CLOSED', 'FINALIZED')


#: Run states at which payroll has written its ``LoanRepayment`` / ``AdvanceRecovery`` rows.
#: Recoveries are posted on **approval** (``PayrollApprovalUtil._process_financial_updates``),
#: not when ``PayPeriod.payroll_processed_date`` is set — that field is only ever written from
#: Django admin. Every report used to ask the period field "has payroll recovered this?", so
#: each month approved through the normal flow read as "not processed yet" and was projected
#: from today's balances instead of showing what was actually recovered.
RECOVERY_POSTED_RUN_STATUSES = ('APPROVED', 'PAID')
RECOVERY_PENDING_RUN_STATUSES = ('DRAFT', 'CALCULATED', 'FINALIZED')


def posted_period_ids(company=None, periods=None):
    """Ids of the pay periods whose recoveries payroll has posted.

    A period counts when any of its (non-cancelled) runs is approved or paid, or when it was
    closed the legacy way through admin (``payroll_processed_date``).
    """
    run_qs = PayrollRun.objects.filter(status__in=RECOVERY_POSTED_RUN_STATUSES)
    period_qs = PayPeriod.objects.filter(payroll_processed_date__isnull=False)
    if company is not None:
        run_qs = run_qs.filter(company=company)
        period_qs = period_qs.filter(company=company)
    if periods is not None:
        ids = [getattr(p, 'pk', p) for p in periods]
        run_qs = run_qs.filter(pay_period_id__in=ids)
        period_qs = period_qs.filter(pk__in=ids)
    return (set(run_qs.values_list('pay_period_id', flat=True))
            | set(period_qs.values_list('pk', flat=True)))


def period_is_posted(period):
    return period.pk in posted_period_ids(periods=[period])


def period_run_summary(period):
    """``(posted_runs, live_runs)`` — counts for the "payroll status" line of a sheet."""
    runs = list(PayrollRun.objects.filter(pay_period=period)
                .exclude(status='CANCELLED').values_list('status', flat=True))
    return sum(1 for s in runs if s in RECOVERY_POSTED_RUN_STATUSES), len(runs)


def run_employee_ids(period, statuses=None):
    """Employees in any non-cancelled run of ``period`` (optionally only runs in ``statuses``)."""
    runs = PayrollRun.objects.filter(pay_period=period).exclude(status='CANCELLED')
    if statuses is not None:
        runs = runs.filter(status__in=statuses)
    return set(runs.values_list('employees__pk', flat=True)) - {None}


def pending_run_employee_ids(period):
    """Employees whose run for ``period`` exists but has not been approved yet."""
    return run_employee_ids(period, RECOVERY_PENDING_RUN_STATUSES)


def default_as_of(company, today=None):
    """
    The date a "to date" figure is measured at when the caller gives none.

    The start of the latest period whose recoveries are posted — the last month whose
    deductions can actually be on the ledger. Reports used to take the start of the last
    *generated* period, and companies generate a year of periods ahead, so arrears were
    measured months into the future and every borrower looked several periods behind.
    """
    today = today or date.today()
    if company is None:
        return None
    posted = posted_period_ids(company)
    latest = (PayPeriod.objects.filter(pk__in=posted).order_by('-start_date')
              .values_list('start_date', flat=True).first())
    if latest:
        return latest
    return (PayPeriod.objects.filter(company=company, start_date__lte=today)
            .order_by('-start_date').values_list('start_date', flat=True).first())


def _ledger_after(model, record_field, amount_field, date_field, record_ids, period):
    """``{record_id: Decimal}`` posted against periods that start after ``period``."""
    from django.db.models import Q
    if not record_ids:
        return {}
    rows = (model.objects
            .filter(**{f'{record_field}_id__in': record_ids})
            .filter(Q(pay_period__start_date__gt=period.start_date)
                    | Q(pay_period__isnull=True, **{f'{date_field}__gt': period.end_date}))
            .values(f'{record_field}_id')
            .annotate(total=Sum(amount_field)))
    return {row[f'{record_field}_id']: to_decimal(row['total']) for row in rows}


def loan_balances_after(loans, period):
    """``{loan_id: balance at the end of period}``.

    Worked back from today's ``remaining_balance`` by adding the principal of every
    repayment posted later — not forward from the principal, which would break on loans
    carried in with an opening balance. ``remaining_balance`` is principal-only, so it is
    the principal portion that is added back.
    """
    later = _ledger_after(LoanRepayment, 'loan', 'principal_amount', 'repayment_date',
                          [loan.pk for loan in loans], period)
    return {loan.pk: to_decimal(loan.remaining_balance) + later.get(loan.pk, ZERO)
            for loan in loans}


def advance_balances_after(advances, period):
    """``{advance_id: balance at the end of period}`` — see :func:`loan_balances_after`."""
    from ...models import AdvanceRecovery
    later = _ledger_after(AdvanceRecovery, 'advance', 'amount_recovered', 'recovery_date',
                          [advance.pk for advance in advances], period)
    return {advance.pk: to_decimal(advance.remaining_balance) + later.get(advance.pk, ZERO)
            for advance in advances}


def unposted_periods_through(period):
    """Unposted periods from the first one money can still come back in, up to ``period``.

    The projection of a later month has to account for the installments the months
    before it will take first.
    """
    company = period.company
    posted = posted_period_ids(company)
    last_posted = (PayPeriod.objects.filter(pk__in=posted).order_by('-start_date')
                   .values_list('start_date', flat=True).first())
    queryset = PayPeriod.objects.filter(company=company, start_date__lte=period.start_date)
    if last_posted:
        queryset = queryset.filter(start_date__gt=last_posted)
    return [p for p in queryset.order_by('start_date') if p.pk not in posted]


def future_periods(company, count=None, as_of=None):
    """
    The next pay periods money can still be recovered in, earliest first.

    Anchored **forwards**. Four separate copies of this query used to read

    .. code-block:: python

        PayPeriod.objects.filter(company=company).exclude(status='CLOSED') \\
                 .order_by('start_date')[:count]

    with no lower bound at all, so the ascending slice returned the *oldest* unprocessed
    periods. The normal pattern — generate twelve periods, process three — left nine stale
    OPEN periods in the past, and the "forward" schedule projected into months that had
    already happened. Confidently wrong, which is worse than empty.

    The anchor is the last period whose recoveries payroll has **posted** (see
    :data:`RECOVERY_POSTED_RUN_STATUSES`): every unposted period after it is one money can
    still come back in, even once the calendar has passed it. It used to be ``start_date >=
    today``, which dropped the current month — open and not yet run — on its fifth day.
    With nothing posted yet, a period counts while it has not ended.
    """
    as_of = as_of or date.today()
    posted = posted_period_ids(company)

    last_posted = (PayPeriod.objects.filter(pk__in=posted).order_by('-start_date')
                   .values_list('start_date', flat=True).first())

    queryset = (PayPeriod.objects
                .filter(company=company)
                .exclude(pk__in=posted)
                .exclude(status__in=SETTLED_PERIOD_STATUSES)
                .order_by('start_date'))
    if last_posted:
        queryset = queryset.filter(start_date__gt=last_posted)
    else:
        queryset = queryset.filter(end_date__gte=as_of)
    return list(queryset[:count] if count else queryset)


def elapsed_periods(company, anchor, as_of=None, periods=None):
    """
    How many pay periods have started at or after ``anchor`` and on or before
    ``as_of`` — i.e. how many recovery opportunities the company has had.

    Counting real ``PayPeriod`` rows rather than calendar months is what keeps
    this correct for weekly and fortnightly payrolls, and for a company that
    skipped creating a period.
    """
    if anchor is None:
        return 0
    as_of = as_of or date.today()
    if periods is None:
        periods = periods_for_company(company, upto=as_of, since=anchor)
    return sum(1 for period in periods
               if period.start_date >= anchor and period.start_date <= as_of)


def loan_anchor(loan):
    """When recovery was due to start. ``repayment_start_date`` is nullable."""
    return loan.repayment_start_date or loan.loan_date


def advance_anchor(advance):
    """Advances always carry a recovery start period, so this never falls back."""
    period = getattr(advance, 'recovery_start_period', None)
    return period.start_date if period else advance.advance_date


# ── skip attribution ─────────────────────────────────────────────────────────

def skipped_employee_ids_by_period(company, periods=None):
    """
    ``{pay_period_id: {employee_id, ...}}`` for loan deduction skips.

    ``skip_loan_for_employees`` is only populated once payroll calculation has
    actually run, so a period with no run contributes nothing — which is correct:
    an unprocessed period has not skipped anybody, it simply has not happened.

    The M2M is the record of what was skipped; the ``skip_loan_for_employee`` boolean beside
    it is only a presentation flag. Filtering on the boolean — as this did — meant any path
    that populated the M2M without also setting it made every skip invisible, so the pay
    period sheet labelled those rows "Missed" and the arrears report counted the borrower as
    a defaulter for a deduction the company itself had suspended.
    """
    runs = (PayrollRun.objects
            .filter(company=company, skip_loan_for_employees__isnull=False)
            .exclude(status='CANCELLED')
            .distinct()
            .prefetch_related('skip_loan_for_employees'))
    if periods is not None:
        runs = runs.filter(pay_period__in=periods)
    skips = defaultdict(set)
    for run in runs:
        skips[run.pay_period_id].update(
            run.skip_loan_for_employees.values_list('pk', flat=True))

    # One loan's installment skipped for a period when HR approved a salary advance repaid
    # from it. Keyed per loan (``loan_skip_key``), not per employee: the employee's other
    # loans were still due.
    from ...models import SalaryAdvanceLoanAdjustment
    from ...utils.utils_salary_advance.loan_adjustments import EFFECTIVE_STATUSES

    adjusted = SalaryAdvanceLoanAdjustment.objects.filter(
        amount=0, advance__status__in=EFFECTIVE_STATUSES,
        advance__employee__employee_company=company,
    )
    if periods is not None:
        adjusted = adjusted.filter(advance__recovery_start_period__in=periods)
    for period_id, loan_id in adjusted.values_list('advance__recovery_start_period_id', 'loan_id'):
        skips[period_id].add(loan_skip_key(loan_id))
    return skips


def loan_skip_key(loan_pk):
    """The entry a per-loan skip adds to ``skipped_employee_ids_by_period``'s sets."""
    return ('loan', loan_pk)


def _skip_count_for(employee_id, anchor, as_of, periods, skips, record_key=None):
    """Periods since ``anchor`` in which this employee's deduction — or, with
    ``record_key``, this one record's — was skipped."""
    if not skips or anchor is None:
        return 0
    return sum(1 for period in periods
               if anchor <= period.start_date <= as_of
               and (employee_id in skips.get(period.pk, ())
                    or (record_key is not None and record_key in skips.get(period.pk, ()))))


# ── arrears ──────────────────────────────────────────────────────────────────

def ageing_bucket(periods_behind):
    for bound, label in AGEING_BUCKETS:
        if periods_behind <= bound:
            return label
    return AGEING_OVERFLOW


def expected_recovered_to_date(principal, installment, periods_elapsed):
    """``periods_elapsed x installment``, capped at the principal.

    The cap matters: without it a loan that finished early shows a growing
    "expected" figure forever and reports a shortfall against money that was
    never owed.
    """
    principal = to_decimal(principal)
    installment = to_decimal(installment)
    if installment <= ZERO or periods_elapsed <= 0:
        return ZERO
    return min(installment * periods_elapsed, principal)


def arrears(record, *, principal, recovered, installment, anchor, employee_id,
            is_open, periods, as_of, skips=None, record_key=None):
    """
    One record's recovery position.

    Returns ``{expected, recovered, shortfall, periods_elapsed, periods_behind,
    skip_periods, genuine_periods, ageing_bucket, in_arrears}``.

    ``periods_behind`` is derived from the shortfall in whole installments, not
    from a date difference — a borrower who paid a double installment last month
    is not one period behind even though one period passed without a payment.
    """
    principal = to_decimal(principal)
    recovered = to_decimal(recovered)
    installment = to_decimal(installment)

    periods_elapsed = elapsed_periods(None, anchor, as_of=as_of, periods=periods)
    expected = expected_recovered_to_date(principal, installment, periods_elapsed)

    # A settled record can never be in arrears regardless of the arithmetic, and
    # neither can one that has repaid its whole principal.
    if not is_open or recovered >= principal:
        return {
            'expected': expected, 'recovered': recovered, 'shortfall': ZERO,
            'periods_elapsed': periods_elapsed, 'periods_behind': 0,
            'skip_periods': 0, 'genuine_periods': 0,
            'ageing_bucket': 'Current', 'in_arrears': False,
        }

    shortfall = expected - recovered
    if shortfall < ZERO:
        shortfall = ZERO

    periods_behind = int(shortfall / installment) if installment > ZERO else 0
    skip_periods = min(
        periods_behind,
        _skip_count_for(employee_id, anchor, as_of, periods, skips or {}, record_key))
    genuine_periods = max(periods_behind - skip_periods, 0)

    return {
        'expected': expected,
        'recovered': recovered,
        'shortfall': shortfall,
        'periods_elapsed': periods_elapsed,
        'periods_behind': periods_behind,
        'skip_periods': skip_periods,
        'genuine_periods': genuine_periods,
        'ageing_bucket': ageing_bucket(genuine_periods),
        # Only a genuine shortfall makes a defaulter. A company that suspended
        # its own deduction has not been defaulted on.
        'in_arrears': genuine_periods > 0,
    }


def loan_arrears(loan, periods, as_of, skips=None):
    return arrears(
        loan,
        principal=loan.loan_amount,
        recovered=loan.total_paid,
        installment=loan.installment_amount,
        anchor=loan_anchor(loan),
        employee_id=loan.employee_id,
        is_open=loan.status in LOAN_OPEN_STATUSES,
        periods=periods, as_of=as_of, skips=skips, record_key=loan_skip_key(loan.pk))


def advance_arrears(advance, periods, as_of):
    # Advances are never skipped for a payroll run, so no skip map is passed:
    # every period behind on an advance is a genuine one.
    return arrears(
        advance,
        principal=advance.advance_amount,
        recovered=advance.total_recovered,
        installment=advance.installment_amount,
        anchor=advance_anchor(advance),
        employee_id=advance.employee_id,
        is_open=advance.status in ADVANCE_OPEN_STATUSES,
        periods=periods, as_of=as_of, skips=None)


# ── forward schedule ─────────────────────────────────────────────────────────

def forward_schedule(records, periods, *, outstanding_of, installment_of):
    """
    Project committed recovery per pay period.

    ``records`` are the still-open loans/advances; ``periods`` the future pay
    periods in chronological order. Each record contributes its installment to
    each successive period until its outstanding balance is exhausted, with the
    final period taking the remainder rather than a full installment — which is
    what makes the schedule total exactly equal total outstanding.

    Returns ``[{period, rows: [{record, amount, installment_no}], total}]``,
    one entry per period, in order.
    """
    schedule = [{'period': period, 'rows': [], 'total': ZERO} for period in periods]
    if not schedule:
        return schedule

    for record in records:
        remaining = to_decimal(outstanding_of(record))
        installment = to_decimal(installment_of(record))
        if remaining <= ZERO or installment <= ZERO:
            continue
        for index, slot in enumerate(schedule):
            if remaining <= ZERO:
                break
            amount = min(installment, remaining)
            slot['rows'].append({
                'record': record, 'amount': amount, 'installment_no': index + 1,
            })
            slot['total'] += amount
            remaining -= amount

    return schedule


def loan_forward_schedule(loans, periods):
    return forward_schedule(
        loans, periods,
        outstanding_of=lambda loan: loan.remaining_balance,
        installment_of=lambda loan: loan.installment_amount)


def advance_forward_schedule(advances, periods):
    return forward_schedule(
        advances, periods,
        outstanding_of=lambda adv: adv.remaining_balance,
        installment_of=lambda adv: adv.installment_amount)


# ── affordability ────────────────────────────────────────────────────────────

def monthly_gross_map(employee_ids, as_of=None):
    """
    ``{employee_id: monthly_gross}`` from each employee's active salary
    assignment.

    Only the base/custom salary is used — allowances vary per payroll run and
    including a projection of them would make the ratio look better than the
    figure payroll actually deducts against. An employee with no active
    assignment is absent from the map, and the callers report their ratio as
    unavailable rather than assuming a salary.
    """
    if not employee_ids:
        return {}
    as_of = as_of or date.today()
    assignments = (EmployeeSalaryStructure.objects
                   .filter(employee_id__in=employee_ids, is_active=True,
                           effective_from__lte=as_of)
                   .select_related('salary_structure')
                   .order_by('employee_id', '-effective_from'))
    gross = {}
    for assignment in assignments:
        if assignment.employee_id in gross:
            continue  # the ordering already gave us the latest one
        if assignment.effective_to and assignment.effective_to < as_of:
            continue
        amount = (assignment.custom_base_salary
                  or getattr(assignment.salary_structure, 'base_salary', None))
        if amount:
            gross[assignment.employee_id] = to_decimal(amount)
    return gross


def affordability(installment, outstanding, monthly_gross):
    """
    ``{installment_pct, exposure_multiple, over_installment, over_exposure}``.

    Both ratios are ``None`` when the employee's salary is unknown, so a report
    can print "—" instead of a fabricated 0% that reads like "well within
    limits".
    """
    installment = to_decimal(installment)
    outstanding = to_decimal(outstanding)
    gross = to_decimal(monthly_gross)

    if gross <= ZERO:
        return {'installment_pct': None, 'exposure_multiple': None,
                'over_installment': False, 'over_exposure': False,
                'monthly_gross': None}

    installment_ratio = installment / gross
    exposure_multiple = outstanding / gross
    return {
        'monthly_gross': gross,
        'installment_pct': installment_ratio * 100,
        'exposure_multiple': exposure_multiple,
        'over_installment': installment_ratio > INSTALLMENT_BURDEN_THRESHOLD,
        'over_exposure': exposure_multiple > EXPOSURE_MULTIPLE_THRESHOLD,
    }


# ── conduct, for the application document ────────────────────────────────────

def loan_conduct(loan, position):
    """A one-word verdict on a past loan, for the application's history block."""
    if loan.status == 'COMPLETED':
        return 'Cleared'
    if loan.status in ('REJECTED', 'CANCELLED'):
        return loan.get_status_display()
    if position.get('in_arrears'):
        return 'In Arrears'
    if loan.status in LOAN_OPEN_STATUSES:
        return 'Running'
    return loan.get_status_display()


# ── aggregate helpers used by several reports ────────────────────────────────

def recovered_between(loan_ids, date_from=None, date_to=None):
    """``{loan_id: amount}`` recovered in a window — the register's period column."""
    if not loan_ids:
        return {}
    queryset = LoanRepayment.objects.filter(loan_id__in=loan_ids)
    if date_from:
        queryset = queryset.filter(repayment_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(repayment_date__lte=date_to)
    return {row['loan_id']: to_decimal(row['total'])
            for row in queryset.values('loan_id').annotate(total=Sum('amount_paid'))}


def open_loans(queryset):
    return queryset.filter(status__in=LOAN_OPEN_STATUSES, remaining_balance__gt=0)


def open_advances(queryset):
    return queryset.filter(status__in=ADVANCE_OPEN_STATUSES, remaining_balance__gt=0)


__all__ = [
    'LOAN_DISBURSED_STATUSES', 'LOAN_OPEN_STATUSES',
    'ADVANCE_DISBURSED_STATUSES', 'ADVANCE_OPEN_STATUSES',
    'INSTALLMENT_BURDEN_THRESHOLD', 'EXPOSURE_MULTIPLE_THRESHOLD',
    'periods_for_company', 'future_periods', 'SETTLED_PERIOD_STATUSES',
    'RECOVERY_POSTED_RUN_STATUSES', 'RECOVERY_PENDING_RUN_STATUSES', 'posted_period_ids',
    'period_is_posted', 'period_run_summary', 'run_employee_ids', 'pending_run_employee_ids',
    'default_as_of', 'loan_balances_after', 'advance_balances_after',
    'unposted_periods_through',
    'elapsed_periods', 'loan_anchor', 'advance_anchor',
    'skipped_employee_ids_by_period', 'ageing_bucket', 'expected_recovered_to_date',
    'arrears', 'loan_arrears', 'advance_arrears',
    'forward_schedule', 'loan_forward_schedule', 'advance_forward_schedule',
    'monthly_gross_map', 'affordability', 'loan_conduct',
    'recovered_between', 'open_loans', 'open_advances',
]
