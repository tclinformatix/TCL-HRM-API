"""
Work out what each installment of a loan is made of.

``generate_schedule`` is a pure function: it reads a loan, returns a list of rows, and writes
nothing. The caller persists them. That separation is deliberate — an amortization table is
arithmetic that should be checkable against a hand-computed fixture without a database in the
way, and it lets a UI preview a schedule before anyone commits to it.

Two methods, and the difference is what the interest is charged on:

**FLAT** charges the whole term's interest on the original principal and splits it evenly.
Borrow 12,000 over 12 months at 10% and you pay 1,200 interest, 100 every month, however
much you have already repaid. Simple to explain, and the usual choice for staff loans.

**REDUCING_BALANCE** charges interest on what is still owed, so it falls as the loan is
repaid. The installment stays level; its composition shifts from interest towards principal.
The same loan costs about 651 in interest rather than 1,200 — the two are not interchangeable
and the difference is the borrower's money, which is why the method is recorded per loan type
rather than assumed.

**Rounding.** Every component is quantised to two decimals, and the residual is pushed onto
the final installment so that the principal components sum to the loan amount *exactly*. A
schedule whose principal sums to 11,999.98 would leave two paisa outstanding forever, and the
loan would never reach COMPLETED.
"""

from decimal import Decimal, ROUND_HALF_UP

from dateutil.relativedelta import relativedelta

ZERO = Decimal('0.00')


def money(value):
    return Decimal(str(value or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def generate_schedule(loan, start_date=None):
    """
    The installment rows for ``loan``, as a list of dicts. Writes nothing.

    Each row: ``installment_no``, ``due_date``, ``principal_component``,
    ``interest_component``, ``total_amount``.

    ``start_date`` overrides where the schedule begins; by default it is the loan's
    ``repayment_start_date``, falling back to its ``loan_date``.
    """
    installments = int(loan.total_installments or 0)
    if installments < 1:
        raise ValueError(
            f"Loan {loan.pk} has {loan.total_installments} installments; a schedule needs "
            "at least one."
        )

    principal = money(loan.loan_amount)
    if principal <= ZERO:
        raise ValueError(f"Loan {loan.pk} has no amount to schedule.")

    annual_rate = Decimal(str(loan.interest_rate or '0'))
    method = getattr(loan.loan_type, 'interest_method', 'FLAT') or 'FLAT'
    first_due = start_date or loan.repayment_start_date or loan.loan_date

    if annual_rate <= ZERO:
        rows = _principal_only(principal, installments)
    elif method == 'REDUCING_BALANCE':
        rows = _reducing_balance(principal, annual_rate, installments)
    else:
        rows = _flat(principal, annual_rate, installments)

    schedule = []
    for index, (principal_part, interest_part) in enumerate(rows):
        schedule.append({
            'installment_no': index + 1,
            'due_date': first_due + relativedelta(months=index),
            'principal_component': principal_part,
            'interest_component': interest_part,
            'total_amount': principal_part + interest_part,
        })

    _assert_exact(schedule, principal, loan)
    return schedule


def schedule_totals(schedule):
    """``(total_principal, total_interest, total_payable)`` for a generated schedule."""
    total_principal = sum((row['principal_component'] for row in schedule), ZERO)
    total_interest = sum((row['interest_component'] for row in schedule), ZERO)
    return total_principal, total_interest, total_principal + total_interest


# =============================================================================
# METHODS
# =============================================================================

def _principal_only(principal, installments):
    """No interest: the pre-interest behaviour, expressed as a schedule."""
    each = money(principal / installments)
    rows = [(each, ZERO) for _ in range(installments)]
    return _push_residual(rows, principal)


def _flat(principal, annual_rate, installments):
    """
    Interest on the original principal for the whole term, split evenly.

    The term is taken in months, so a 6-month loan at 10% a year costs half of 10%.
    """
    years = Decimal(installments) / Decimal('12')
    total_interest = money(principal * annual_rate / Decimal('100') * years)

    principal_each = money(principal / installments)
    interest_each = money(total_interest / installments)
    rows = [(principal_each, interest_each) for _ in range(installments)]

    rows = _push_residual(rows, principal)
    return _push_interest_residual(rows, total_interest)


def _reducing_balance(principal, annual_rate, installments):
    """
    Level installment, interest on the outstanding balance.

        EMI = P·r·(1+r)^n / ((1+r)^n − 1)      r = monthly rate

    Each period charges interest on what is still owed and puts the rest against principal,
    so the balance falls faster as the loan matures.
    """
    monthly_rate = annual_rate / Decimal('100') / Decimal('12')
    growth = (Decimal('1') + monthly_rate) ** installments
    emi = money(principal * monthly_rate * growth / (growth - Decimal('1')))

    rows = []
    balance = principal
    for _ in range(installments):
        interest_part = money(balance * monthly_rate)
        principal_part = emi - interest_part
        # The last installment can overshoot what is left; never schedule more principal
        # than is actually owed.
        if principal_part > balance:
            principal_part = balance
        rows.append((money(principal_part), interest_part))
        balance -= money(principal_part)

    return _push_residual(rows, principal)


# =============================================================================
# ROUNDING
# =============================================================================

def _push_residual(rows, principal):
    """
    Force the principal components to sum to the loan amount exactly.

    Dividing by the installment count almost never lands on a clean two-decimal figure, and
    an unassigned paisa is a loan that can never be fully repaid. The residual goes on the
    final installment, where it is smallest relative to the amount and where a borrower
    would expect any settlement difference to appear.
    """
    total = sum((row[0] for row in rows), ZERO)
    residual = principal - total
    if residual != ZERO:
        last_principal, last_interest = rows[-1]
        rows[-1] = (money(last_principal + residual), last_interest)
    return rows


def _push_interest_residual(rows, total_interest):
    """Same, for the interest side of a flat schedule."""
    total = sum((row[1] for row in rows), ZERO)
    residual = total_interest - total
    if residual != ZERO:
        last_principal, last_interest = rows[-1]
        rows[-1] = (last_principal, money(last_interest + residual))
    return rows


def _assert_exact(schedule, principal, loan):
    """
    Refuse to hand back a schedule that does not add up.

    This is arithmetic, so it should be impossible — which is exactly why it is worth
    asserting: if it ever fires, something changed underneath and a borrower's balance is
    at stake.
    """
    total_principal, _, _ = schedule_totals(schedule)
    if total_principal != principal:
        raise ValueError(
            f"Amortization for loan {loan.pk} is inconsistent: principal components sum to "
            f"{total_principal} but the loan is for {principal}. No schedule was written."
        )
    negative = [row for row in schedule
                if row['principal_component'] < ZERO or row['interest_component'] < ZERO]
    if negative:
        raise ValueError(
            f"Amortization for loan {loan.pk} produced a negative component at installment "
            f"{negative[0]['installment_no']}. Check the rate and term. No schedule was "
            "written."
        )
