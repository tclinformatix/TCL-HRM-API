"""
What a payment made outside payroll does to the installments that are left.

Overdue installments are settled first. Money beyond them pays principal ahead of time, and
the unpaid installments are then rebuilt from the new balance: either fewer of them at the
same size, or the same number at a smaller size, as the settlement asked for.

Every change is recorded as the unpaid rows before and after, so voiding the payment can put
back exactly what was there.
"""

from datetime import date
from decimal import Decimal, ROUND_CEILING

from dateutil.relativedelta import relativedelta
from django.db.models import Max, Sum

from service_payroll.models import LoanInstallmentSchedule, LoanSettlement
from service_payroll.utils._utils_loan import utils_loan_amortization as amortization
from service_payroll.utils._utils_loan.utils_loan_schedule import interest_enabled

from .quote import ZERO, row_due, unpaid_rows

_MONEY_FIELDS = ('principal_component', 'interest_component', 'total_amount', 'paid_amount')


def _snapshot(rows):
    return [{'installment_no': row.installment_no, 'due_date': str(row.due_date),
             **{name: f'{Decimal(getattr(row, name)):.2f}' for name in _MONEY_FIELDS}}
            for row in rows]


def _from_snapshot(loan, entry):
    return LoanInstallmentSchedule(
        loan=loan, installment_no=entry['installment_no'],
        due_date=date.fromisoformat(entry['due_date']),
        **{name: Decimal(entry[name]) for name in _MONEY_FIELDS},
    )


def plan_rows(loan, principal, count):
    """``[(principal, interest)]`` for ``principal`` over ``count`` months at the loan's
    own rate and method: the arithmetic the original schedule was made with."""
    rate = Decimal(str(loan.interest_rate or 0))
    if rate <= ZERO:
        return amortization._principal_only(principal, count)
    if loan.loan_type.interest_method == 'REDUCING_BALANCE':
        return amortization._reducing_balance(principal, rate, count)
    return amortization._flat(principal, rate, count)


def _fewest_rows(loan, principal, level, most):
    """The shortest plan whose installment is no bigger than the one being paid now."""
    for count in range(1, most):
        rows = plan_rows(loan, principal, count)
        if rows[0][0] + rows[0][1] <= level:
            return rows
    return plan_rows(loan, principal, most)


def rebuild(loan, principal, rows, *, option, level, interest_credit=ZERO, first_no=None,
            first_due=None, count=None):
    """Replace ``rows`` (unpaid) with a plan for ``principal``. Returns the new rows.

    ``interest_credit`` is interest already paid for the month under way, which the first
    new installment would otherwise charge again.
    """
    LoanInstallmentSchedule.objects.filter(pk__in=[row.pk for row in rows]).delete()
    if principal <= ZERO:
        return []
    count = max(count or len(rows), 1)
    if option == LoanSettlement.PAY_LESS or level <= ZERO:
        plan = plan_rows(loan, principal, count)
    else:
        plan = _fewest_rows(loan, principal, level, count)

    first_no = first_no or rows[0].installment_no
    first_due = first_due or rows[0].due_date
    built = []
    for index, (principal_part, interest_part) in enumerate(plan):
        if index == 0 and interest_credit > ZERO:
            interest_part = max(interest_part - interest_credit, ZERO)
        due = (rows[index].due_date if index < len(rows)
               else first_due + relativedelta(months=index))
        built.append(LoanInstallmentSchedule(
            loan=loan, installment_no=first_no + index, due_date=due,
            principal_component=principal_part, interest_component=interest_part,
            total_amount=principal_part + interest_part,
        ))
    return LoanInstallmentSchedule.objects.bulk_create(built)


def smaller_installment(old_balance, new_balance, installment):
    """With no schedule to follow, the installment that keeps the same number of payments."""
    installment = Decimal(installment or 0)
    if installment <= ZERO or old_balance <= ZERO:
        return installment
    payments = (old_balance / installment).to_integral_value(rounding=ROUND_CEILING)
    # Whole taka: payroll deducts whole amounts.
    return min((new_balance / payments).to_integral_value(rounding=ROUND_CEILING), installment)


def refresh_interest_totals(loan):
    """Bring the loan's interest figures back in line with its schedule and repayments."""
    if not interest_enabled(loan):
        return
    left = sum((row_due(row).interest for row in unpaid_rows(loan)), ZERO)
    paid = loan.repayments.aggregate(total=Sum('interest_amount'))['total'] or ZERO
    loan.interest_outstanding = left
    loan.total_payable = Decimal(loan.loan_amount) + paid + left


def apply_payment(loan, allocation, *, old_balance, option):
    """Move the schedule on for a payment. ``loan.remaining_balance`` is already the new one.

    Returns the change to store for a void, and sets ``loan.installment_amount``.
    """
    rows = unpaid_rows(loan) if interest_enabled(loan) else []
    if not rows:
        if option == LoanSettlement.PAY_LESS and loan.remaining_balance > ZERO:
            loan.installment_amount = smaller_installment(
                old_balance, Decimal(loan.remaining_balance), loan.installment_amount)
        return {}

    change = {'before': _snapshot(rows)}
    # The installment being paid now. The last one carries the rounding, and the first may
    # already have been shrunk by an earlier payment.
    level = max(Decimal(row.total_amount) for row in (rows[:-1] or rows))
    covered = {row.pk: (principal, interest) for row, principal, interest in allocation.covered}
    still_unpaid = []
    for row in rows:
        paid = covered.get(row.pk)
        if paid is None:
            still_unpaid.append(row)
            continue
        due = row_due(row)
        principal_left = due.principal - paid[0]
        interest_left = ZERO if allocation.waived else due.interest - paid[1]
        if principal_left <= ZERO and interest_left <= ZERO:
            row.is_paid = True
            row.paid_amount = row.total_amount
        else:
            # Shrunk to what is left rather than part-paid: a part-paid row splits the rest
            # in its original proportion, which would charge interest already collected.
            row.principal_component = principal_left
            row.interest_component = interest_left
            row.total_amount = principal_left + interest_left
            row.paid_amount = ZERO
            still_unpaid.append(row)
        row.save()

    if loan.remaining_balance <= ZERO:
        LoanInstallmentSchedule.objects.filter(pk__in=[row.pk for row in still_unpaid]).delete()
    elif allocation.ahead > ZERO and still_unpaid:
        built = rebuild(loan, Decimal(loan.remaining_balance), still_unpaid, option=option,
                        level=level, interest_credit=allocation.extra_interest)
        if option == LoanSettlement.PAY_LESS:
            loan.installment_amount = built[0].total_amount
    change['after'] = _snapshot(unpaid_rows(loan))
    return change


def undo_payment(loan, change, *, option):
    """Put the installments back. ``loan.remaining_balance`` already includes the money.

    Exactly as they were when nothing has touched them since. If payroll has collected an
    installment in between, that stands: what this payment had settled is reopened and the
    rest is planned again from the balance.
    """
    if not change:
        return
    before, after = change['before'], change.get('after', [])
    rows = unpaid_rows(loan)
    after_numbers = {entry['installment_no'] for entry in after}
    settled = [entry for entry in before if entry['installment_no'] not in after_numbers
               and LoanInstallmentSchedule.objects.filter(
                   loan=loan, installment_no=entry['installment_no'], is_paid=True,
                   paid_in_pay_period__isnull=True).exists()]

    if _snapshot(rows) == after:
        LoanInstallmentSchedule.objects.filter(
            loan=loan, installment_no__in=[entry['installment_no'] for entry in before],
        ).delete()
        LoanInstallmentSchedule.objects.filter(pk__in=[row.pk for row in rows]).delete()
        LoanInstallmentSchedule.objects.bulk_create(
            [_from_snapshot(loan, entry) for entry in before])
        return

    LoanInstallmentSchedule.objects.filter(
        loan=loan, installment_no__in=[entry['installment_no'] for entry in settled]).delete()
    reopened = LoanInstallmentSchedule.objects.bulk_create(
        [_from_snapshot(loan, entry) for entry in settled])
    principal = Decimal(loan.remaining_balance) - sum(
        (row_due(row).principal for row in reopened), ZERO)
    count = max(len(rows) + len(before) - len(settled) - len(after), 1)
    last = LoanInstallmentSchedule.objects.filter(loan=loan).exclude(
        pk__in=[row.pk for row in rows]).aggregate(no=Max('installment_no'), due=Max('due_date'))
    first_due = rows[0].due_date if rows else last['due'] + relativedelta(months=1)
    rebuild(loan, principal, rows, option=LoanSettlement.PAY_LESS, level=ZERO,
            first_no=(last['no'] or 0) + 1, first_due=first_due, count=count)
