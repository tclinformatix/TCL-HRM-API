"""
Persisting and consuming a loan's installment schedule.

``generate_schedule`` in ``utils_loan_amortization`` does the arithmetic; this module is
where it meets the database and payroll. Kept apart so the arithmetic stays testable against
a hand-computed fixture with no database in the way.

Every function here is a no-op unless the company has ``LoanSettings.enable_interest`` on.
That is what makes the flag meaningful: with it off, no schedule is written at disbursement,
no deduction consults one, and payroll produces the numbers it always did.
"""

import logging
from decimal import Decimal

from django.db.models import Q, Sum

from service_payroll.models import LoanInstallmentSchedule, LoanSettings
from service_payroll.utils._utils_loan.utils_loan_amortization import (
    generate_schedule, schedule_totals,
)

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')


def interest_enabled(loan):
    """Whether this loan's company charges interest."""
    company = getattr(getattr(loan, 'employee', None), 'employee_company', None)
    return LoanSettings.interest_enabled_for(company)


def create_schedule_for_loan(loan, start_date=None, force=False):
    """
    Write the installment schedule for a loan, normally at disbursement.

    Returns the rows created, or ``[]`` when interest is off or a schedule already exists.
    Re-generating silently would be the wrong default: an existing schedule may already have
    paid installments against it, and replacing those would rewrite history.
    """
    if not force and not interest_enabled(loan):
        return []

    existing = LoanInstallmentSchedule.objects.filter(loan=loan)
    if existing.exists():
        if existing.filter(is_paid=True).exists():
            logger.info(
                "Loan %s already has a partly-repaid schedule; not regenerating.", loan.pk)
            return []
        existing.delete()

    rows = generate_schedule(loan, start_date=start_date)
    created = LoanInstallmentSchedule.objects.bulk_create([
        LoanInstallmentSchedule(loan=loan, **row) for row in rows
    ])

    _, total_interest, total_payable = schedule_totals(rows)
    loan.total_payable = total_payable
    loan.interest_outstanding = total_interest
    loan.save()

    logger.info(
        "Loan %s scheduled: %s installments, %s principal + %s interest",
        loan.pk, len(created), loan.loan_amount, total_interest,
    )
    return created


def schedule_payload(loan):
    """
    A loan's amortization table plus the flag that says whether it is in force.

    Shared by the management and self-service schedule endpoints so the two
    cannot describe the same loan differently. Rows are returned even when
    interest is off — a loan disbursed while the flag was on keeps its schedule —
    but ``interest_enabled`` says whether payroll is actually driven by them, and
    the caller is expected to render accordingly rather than imply an interest
    split that is not being applied.
    """
    from service_payroll.serializers import LoanInstallmentScheduleSerializer

    rows = (
        LoanInstallmentSchedule.objects
        .filter(loan=loan)
        .select_related('paid_in_pay_period')
        .order_by('installment_no')
    )
    serialized = LoanInstallmentScheduleSerializer(rows, many=True).data

    totals = rows.aggregate(
        principal=Sum('principal_component'),
        interest=Sum('interest_component'),
        total=Sum('total_amount'),
    )

    return {
        'loan_id': loan.pk,
        'interest_enabled': interest_enabled(loan),
        'interest_method': getattr(loan.loan_type, 'interest_method', None),
        'interest_rate': loan.interest_rate,
        'installment_count': len(serialized),
        'totals': {
            'principal': totals['principal'] or ZERO,
            'interest': totals['interest'] or ZERO,
            'total_payable': totals['total'] or ZERO,
        },
        'schedule': serialized,
    }


def installments_left(loan):
    """How many more installments clear this loan as it stands today."""
    if loan.remaining_balance <= ZERO:
        return 0
    if interest_enabled(loan):
        unpaid = LoanInstallmentSchedule.objects.filter(loan=loan, is_paid=False).count()
        if unpaid:
            return unpaid
    if not loan.installment_amount:
        return max(loan.total_installments - loan.installments_paid, 0)
    return int(-(-loan.remaining_balance // loan.installment_amount))


def next_unpaid_installment(loan):
    """The installment payroll should recover next, or None."""
    return (
        LoanInstallmentSchedule.objects
        .filter(loan=loan, is_paid=False)
        .order_by('installment_no')
        .first()
    )


def scheduled_deduction(loan, fraction=Decimal('1')):
    """
    What payroll should deduct for this loan this period, from its schedule.

    Returns ``None`` when there is nothing to go on — interest off, no schedule, or every
    installment already paid — and the caller then falls back to the pre-interest
    calculation. That fallback is what keeps the flag honest.

    ``fraction`` carries the existing pay-frequency rule: a bi-weekly payroll takes half a
    monthly installment and a weekly one a quarter. Applying it here rather than re-deriving
    it keeps the two paths agreeing about how much a period is worth.
    """
    if not interest_enabled(loan):
        return None

    installment = next_unpaid_installment(loan)
    if not installment:
        return None

    if fraction != Decimal('1'):
        # A part-period takes a proportional slice of both components, so the split stays
        # right even when the amount does not match a whole installment.
        principal = (installment.principal_component * fraction).quantize(Decimal('0.01'))
        interest = (installment.interest_component * fraction).quantize(Decimal('0.01'))
    else:
        principal = installment.principal_component
        interest = installment.interest_component

    # Never recover more principal than is still owed — a rounding residual on the final
    # installment could otherwise push the balance negative.
    if principal > loan.remaining_balance:
        principal = loan.remaining_balance

    return {
        'installment': installment,
        'principal': principal,
        'interest': interest,
        'total': principal + interest,
    }


def settle_installment(loan, amount, pay_period):
    """
    Apply a recovered amount to the schedule and report its principal/interest split.

    Called from ``_process_financial_updates`` once payroll is approved. Returns
    ``(principal, interest)``; with interest off or no schedule it returns
    ``(amount, 0)`` — the whole deduction is principal, exactly as before.

    Marks the installment paid so the next period moves on. A part-payment (bi-weekly
    payroll) leaves it unpaid and accumulates ``paid_amount``, so two half-payments settle
    one installment rather than skipping one.
    """
    amount = Decimal(str(amount or '0'))
    if not interest_enabled(loan):
        return amount, ZERO

    installment = next_unpaid_installment(loan)
    if not installment:
        return amount, ZERO

    installment.paid_amount = (installment.paid_amount or ZERO) + amount
    if installment.paid_amount >= installment.total_amount:
        installment.is_paid = True
        installment.paid_in_pay_period = pay_period
    installment.save(update_fields=['paid_amount', 'is_paid', 'paid_in_pay_period',
                                    'updated_at'])

    # Split this payment in the installment's own proportion, so a part-payment splits the
    # same way the whole one would.
    if installment.total_amount > ZERO:
        interest = (amount * installment.interest_component
                    / installment.total_amount).quantize(Decimal('0.01'))
    else:
        interest = ZERO
    principal = amount - interest
    return principal, interest


def unsettle_installment(loan, amount, pay_period):
    """
    The inverse of :func:`settle_installment`, for a payroll run being reversed.

    Takes ``amount`` back off the installments that period paid, latest first, and reopens
    them. Without it a reversed run left its installment marked paid, so re-approving the
    run settled the next one and the borrower was a month ahead of their own schedule.

    Installments paid directly by the employee carry no pay period and are left alone.
    """
    left = Decimal(str(amount or '0'))
    rows = LoanInstallmentSchedule.objects.filter(loan=loan, paid_amount__gt=0).filter(
        Q(is_paid=True, paid_in_pay_period=pay_period, paid_in_pay_period__isnull=False)
        | Q(is_paid=False)
    ).order_by('-installment_no')
    for row in rows:
        if left <= ZERO:
            break
        taken = min(row.paid_amount, left)
        left -= taken
        row.paid_amount -= taken
        row.is_paid = False
        row.paid_in_pay_period = None
        row.save(update_fields=['paid_amount', 'is_paid', 'paid_in_pay_period', 'updated_at'])
