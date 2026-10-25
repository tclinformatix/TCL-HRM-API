"""
Payroll's rounding rule: whole taka, a fraction of .5 or more rounds up, less rounds down.

``ROUND_HALF_UP`` deliberately, never Python's ``round()`` or a bare ``quantize()``: both
of those round half to even, so 2.5 would become 2 and 3.5 would become 4.

Two deliberate exceptions live elsewhere and are not this rule: the tax slab amounts round
up (``ROUND_CEILING`` in ``utils_tax``), and the opt-in ``round_tax`` setting rounds the
monthly tax to a step of 50/100/500 (``PayrollUtils.round_with_threshold``).
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

WHOLE_TAKA = Decimal('1')


def round_taka(value):
    """``value`` to the whole taka, .5 and above rounding up. ``None`` and '' are 0."""
    if value in (None, ''):
        value = 0
    return Decimal(str(value)).quantize(WHOLE_TAKA, rounding=ROUND_HALF_UP)


def round_amounts(blob):
    """A ``{description: amount}`` dict with every amount rounded by :func:`round_taka`.

    A value that is not a number is kept as it is, for the caller's own validation to
    reject — rounding is not the place to discard input.
    """
    if not blob:
        return blob
    rounded = {}
    for description, amount in blob.items():
        try:
            rounded[description] = float(round_taka(amount))
        except (InvalidOperation, ValueError, TypeError):
            rounded[description] = amount
    return rounded
