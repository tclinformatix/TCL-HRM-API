"""
The deduction waterfall: what gets paid when the salary cannot cover everything.

One stage of the waterfall takes a list of line items and the salary left, deducts what fits,
and carries the rest into next month. The rule is always the same:

* while there is salary left, a line item is deducted in full;
* the first item that does not fit is **part-paid** — it takes whatever remains — and the
  shortfall is carried forward;
* every item after that is carried forward whole and drops out of this month's line items.

That "every item after that" is why a single ``carry_forward`` flag threads through all the
stages rather than each stage deciding for itself: once the salary is exhausted, nothing
further can be collected, and the stages that run later are precisely the ones the business
has decided should go short first.

**The order of the stages is the business rule.** It lives in
:data:`..deductions.ordering.DEDUCTION_FAMILY_ORDER`:

    attendance → regular (Mess Fooding and friends) → tax → loan → advance

then the recovery of what *earlier* periods carried forward, against whatever is left.

This module exists because that 28-line loop was written out five times in
``_calculate_employee_payroll`` and four more times in
``update_payroll_record_calculation`` — nine copies of one rule, which is nine places for it
to drift, and it had already drifted (the tax stage accumulates a repeated shortfall key;
the hand-written stages overwrote it, silently losing one of the two deductions).
"""

from decimal import Decimal

ZERO = Decimal('0.00')

#: Prefix on a carried-forward key. ``Outstanding Mess Fooding`` is the unpaid remainder of
#: the ``Mess Fooding`` deduction, and is what next month's run collects.
CARRIED_FORWARD_PREFIX = 'Outstanding '


def carried_forward_key(description):
    return f'{CARRIED_FORWARD_PREFIX}{description}'


def _shortfall_explanation(description, actual_amount, amount_paid):
    return (
        f"Actual deduction amount - {actual_amount}. Deduction - {description} is more than "
        f"net monthly salary remaining this month. Amount to be paid this month for this "
        f"deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} "
        f"for this deduction is carried forward for next month"
    )


def apply_stage(line_items, state):
    """
    Run one stage of the waterfall, mutating ``state`` and returning the surviving items.

    ``state`` is a :class:`WaterfallState`. Items are mutated in place — a part-paid item has
    its ``amount`` reduced to what was actually collected and gains an explanation — which is
    what the callers expect, since the same dicts become ``PayrollLineItem`` rows.

    Items carried forward whole are **removed** from the returned list: they were not
    deducted this month, so they must not appear as this month's line items. Their amount is
    recorded in ``state.outstanding`` instead.
    """
    surviving = []

    for item in line_items:
        amount = Decimal(str(item['amount']))

        if state.carry_forward or state.net_salary <= ZERO:
            # The salary is already spent. This deduction does not happen at all.
            state.carry(item['description'], amount)
            continue

        if amount <= state.net_salary:
            state.net_salary -= amount
            state.total_deductions += amount
            surviving.append(item)
            continue

        # Part-paid: take what is left, carry the rest.
        amount_paid = state.net_salary
        item['amount'] = amount_paid
        item['explanation'] = _shortfall_explanation(item['description'], amount, amount_paid)
        item['formula'] = None

        state.net_salary -= amount_paid
        state.total_deductions += amount_paid
        state.carry(item['description'], amount - amount_paid)
        state.carry_forward = True
        surviving.append(item)

    return surviving


class WaterfallState:
    """
    What the waterfall carries between stages.

    ``carry_forward`` latches: once a deduction has been short-paid, every later stage is
    carried forward whole. It is deliberately not re-derived from ``net_salary`` — a
    deduction that exactly exhausted the salary leaves ``net_salary`` at zero without any
    shortfall, and the two cases behave the same only by coincidence.
    """

    def __init__(self, net_salary, total_deductions=ZERO, total_outstanding=ZERO,
                 outstanding=None, carry_forward=False):
        self.net_salary = Decimal(str(net_salary))
        self.total_deductions = Decimal(str(total_deductions))
        self.total_outstanding = Decimal(str(total_outstanding))
        self.outstanding = outstanding if outstanding is not None else {}
        self.carry_forward = carry_forward

    def carry(self, description, amount):
        """Record ``amount`` of ``description`` as carried into next month.

        Accumulates. The hand-written stages assigned instead, so two deductions sharing a
        description within one stage lost the first of the two — the employee's arrears were
        understated by exactly that amount.
        """
        if amount <= ZERO:
            return
        key = carried_forward_key(description)
        self.outstanding[key] = float(Decimal(str(self.outstanding.get(key, 0))) + amount)
        self.total_outstanding += amount

    def as_tuple(self):
        """``(net_salary, total_deductions, total_outstanding, carry_forward)``."""
        return (self.net_salary, self.total_deductions,
                self.total_outstanding, self.carry_forward)
