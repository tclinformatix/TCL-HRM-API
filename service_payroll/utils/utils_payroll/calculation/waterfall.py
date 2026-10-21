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

#: Which balance a carried-forward shortfall came out of. A deduction that draws down a
#: recorded balance -- a salary advance, a loan -- has to say so when it is carried, because
#: two ledgers now describe the same debt and they have to agree:
#:
#: * ``SalaryAdvance.remaining_balance`` / ``EmployeeLoan.remaining_balance``, which only
#:   move at approval and only for a deduction that was actually collected, and
#: * the arrears row, which holds what was *not* collected.
#:
#: Without attribution the two cannot be reconciled, and they were not: a 1-installment
#: advance short-paid in one month left its full amount in ``remaining_balance`` *and* in
#: arrears, so the next run billed a fresh installment for money it was already owed as
#: arrears -- the same taka in this month's "Advance Recovery" column and in last month's
#: arrears at once, collected twice whenever the salary could cover both.
SOURCE_ADVANCE = 'ADVANCE'
SOURCE_LOAN = 'LOAN'


def carried_forward_key(description):
    return f'{CARRIED_FORWARD_PREFIX}{description}'


def source_of(item):
    """``(source_type, source_id)`` for a line item that draws down a recorded balance.

    ``(None, None)`` for everything else — mess fooding, tax, attendance — which have no
    balance behind them and so need no attribution: the arrears row *is* their ledger.
    """
    advance = item.get('advance')
    if advance is not None and getattr(advance, 'pk', None) is not None:
        return SOURCE_ADVANCE, advance.pk

    loan = item.get('loan')
    if loan is not None and getattr(loan, 'pk', None) is not None:
        return SOURCE_LOAN, loan.pk

    return None, None


def _shortfall_explanation(description, actual_amount, amount_paid):
    return (
        f"Actual deduction amount - {actual_amount}. Deduction - {description} is more than "
        f"net monthly salary remaining this month. Amount to be paid this month for this "
        f"deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} "
        f"for this deduction is carried forward for next month"
    )


def apply_stage(line_items, state, family=None):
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
            state.carry(item['description'], amount, item, family=family)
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
        state.carry(item['description'], amount - amount_paid, item, family=family)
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
                 outstanding=None, carry_forward=False, outstanding_sources=None,
                 outstanding_families=None):
        self.net_salary = Decimal(str(net_salary))
        self.total_deductions = Decimal(str(total_deductions))
        self.total_outstanding = Decimal(str(total_outstanding))
        self.outstanding = outstanding if outstanding is not None else {}
        #: ``{carried key: [{source_type, source_id, amount}]}`` — which advance or loan each
        #: carried taka came out of. Only the keys with a balance behind them appear; see
        #: :func:`source_of`. Every list sums to at most ``outstanding[key]``, and to exactly
        #: it when the whole key came from tracked balances.
        self.outstanding_sources = (
            outstanding_sources if outstanding_sources is not None else {}
        )
        #: ``{carried key: family}`` — the family each shortfall was raised from, persisted on
        #: the arrears row so a later v2 run collects it in that family's slot.
        self.outstanding_families = (
            outstanding_families if outstanding_families is not None else {}
        )
        self.carry_forward = carry_forward

    def carry(self, description, amount, item=None, family=None):
        """Record ``amount`` of ``description`` as carried into next month.

        Accumulates. The hand-written stages assigned instead, so two deductions sharing a
        description within one stage lost the first of the two — the employee's arrears were
        understated by exactly that amount.

        ``item`` is the line item being carried, and is what lets the arrears be attributed
        back to the advance or loan it came out of. Optional so the tax stage — which has no
        line-item dict at this point and no balance to attribute to — can keep calling this
        with two arguments.
        """
        if amount <= ZERO:
            return
        key = carried_forward_key(description)
        self.outstanding[key] = float(Decimal(str(self.outstanding.get(key, 0))) + amount)
        self.total_outstanding += amount
        if family is not None:
            self.outstanding_families.setdefault(key, family)

        if item is None:
            return
        source_type, source_id = source_of(item)
        if source_type is None:
            return

        # One entry per (source_type, source_id): several line items can share a
        # description — every advance's item is called 'Advance Recovery' — and an advance
        # that is short-paid in the same run it is carried in reaches here twice.
        allocations = self.outstanding_sources.setdefault(key, [])
        for allocation in allocations:
            if (allocation['source_type'] == source_type
                    and allocation['source_id'] == source_id):
                allocation['amount'] = float(
                    Decimal(str(allocation['amount'])) + amount
                )
                return
        allocations.append({
            'source_type': source_type,
            'source_id': source_id,
            'amount': float(amount),
        })

    def as_tuple(self):
        """``(net_salary, total_deductions, total_outstanding, carry_forward)``."""
        return (self.net_salary, self.total_deductions,
                self.total_outstanding, self.carry_forward)


# ---------------------------------------------------------------------------
# Tax
# ---------------------------------------------------------------------------

#: Rows of the tax breakdown that are actually withheld this month. Everything else in a
#: tax calculation's line items is annual working (exemption, rebate, bracket breakdown)
#: kept for the audit trail and never deducted.
MONTHLY_TAX_LINE_ITEM_PREFIX = 'MONTHLY-TAX-'


def apply_tax_stage(tax_line_items, state, family='TAX'):
    """Withhold the monthly tax, carrying forward whatever the salary cannot cover.

    Tax keeps its own stage rather than :func:`apply_stage` because it has two rules the
    generic stage does not: only ``MONTHLY-TAX-*`` rows are deducted (the rest is kept as
    the audit trail), and a zero tax row is kept rather than dropped.

    Returns ``{'line_items', 'tax_due', 'tax_paid', 'outstanding_keys'}``; the money moves
    on ``state``.
    """
    monthly_tax_items = []
    informational_items = []
    for item in tax_line_items:
        if str(item.get('line_item_type', '')).startswith(MONTHLY_TAX_LINE_ITEM_PREFIX):
            monthly_tax_items.append(item)
        else:
            informational_items.append(item)

    tax_due = sum((Decimal(str(item['amount'])) for item in monthly_tax_items), ZERO)
    tax_paid = ZERO
    outstanding_keys = []
    kept_items = []

    for item in monthly_tax_items:
        amount = Decimal(str(item['amount']))

        if not state.carry_forward and state.net_salary > ZERO:
            paid = min(amount, state.net_salary)
        else:
            paid = ZERO
        carried = amount - paid

        if carried > ZERO:
            state.carry(item['description'], carried, family=family)
            outstanding_keys.append(carried_forward_key(item['description']))
            state.carry_forward = True
            item['explanation'] = _shortfall_explanation(item['description'], amount, paid)
            item['formula'] = None

        if paid > ZERO:
            state.net_salary -= paid
            state.total_deductions += paid
            tax_paid += paid

        # A zero tax row is kept as-is; only a row whose whole amount was carried forward
        # disappears from this month's line items.
        if paid > ZERO or amount == ZERO:
            item['amount'] = paid
            kept_items.append(item)

    return {
        'line_items': informational_items + kept_items,
        'tax_due': tax_due,
        'tax_paid': tax_paid,
        'outstanding_keys': outstanding_keys,
    }


# ---------------------------------------------------------------------------
# The staged waterfall
# ---------------------------------------------------------------------------

CURRENT = 'CURRENT'
CARRIED = 'CARRIED'

# Family names: the same strings as ``families.py``, repeated here so this module stays
# free of imports from its siblings.
ATTENDANCE = 'ATTENDANCE'
TAX = 'TAX'
MESS = 'MESS'
OTHER_REGULAR = 'OTHER_REGULAR'
REGULAR = 'REGULAR'  # v1 only: mess and the other regular deductions as one stage
LOAN = 'LOAN'
ADVANCE = 'ADVANCE'
UNCLASSIFIED = 'UNCLASSIFIED'
ALL = 'ALL'  # v1 only: every arrear, whatever its family

#: ``{version: ((family, CURRENT|CARRIED), ...)}``: the order salary is spent in.
#:
#: **v1** is the order every run before October 2026 was calculated with: this month's
#: deductions, then all arrears from earlier periods last.
#:
#: **v2** is the client's serial (TDS, Mess Fooding, Loan, Advance) with each family's
#: arrears collected immediately before its current amount, so an employee whose salary
#: runs out pays the older debt of a family before the newer one, and a higher family's
#: arrears before a lower family's current bill. Attendance stays first: it is pay that
#: was never earned, not a recovery. A legacy arrear nothing can classify is collected
#: last, exactly where v1 collected it.
STAGE_PLANS = {
    1: (
        (ATTENDANCE, CURRENT),
        (REGULAR, CURRENT),
        (TAX, CURRENT),
        (LOAN, CURRENT),
        (ADVANCE, CURRENT),
        (ALL, CARRIED),
    ),
    2: (
        (ATTENDANCE, CURRENT),
        (ATTENDANCE, CARRIED),
        (TAX, CARRIED),
        (TAX, CURRENT),
        (MESS, CARRIED),
        (MESS, CURRENT),
        (OTHER_REGULAR, CARRIED),
        (OTHER_REGULAR, CURRENT),
        (LOAN, CARRIED),
        (LOAN, CURRENT),
        (ADVANCE, CARRIED),
        (ADVANCE, CURRENT),
        (UNCLASSIFIED, CARRIED),
    ),
}

CURRENT_POLICY_VERSION = 2


def plan_for(version):
    return STAGE_PLANS.get(version) or STAGE_PLANS[CURRENT_POLICY_VERSION]


def _is_mess(item):
    from service_payroll.utils.utils_payroll.deductions import mess_fooding
    return mess_fooding.is_mess_fooding_deduction(item.get('description'))


class WaterfallResult:
    """What one run of the staged waterfall produced. Every list holds the line-item dicts
    that survived (were actually deducted, possibly part-paid)."""

    def __init__(self, state):
        self.state = state
        self.attendance = []
        self.regular = []          # mess + other regular, in the order they were deducted
        self.tax = []              # informational + deducted monthly tax rows
        self.tax_paid = ZERO
        self.tax_outstanding_keys = []
        self.loan = []
        self.advance = []
        self.arrears = []          # every arrears item collected, in collection order
        #: Every deducted line item in the order the engine deducted it: the order they
        #: are persisted in, which is the order the sheet and reports rank columns by.
        self.ordered = []


def run_deduction_waterfall(*, gross, attendance_items, regular_items, tax_items,
                            loan_items, advance_items, ledger=None, version=2,
                            outstanding_line_item_type='', state=None):
    """Spend ``gross`` on this month's deductions and earlier periods' arrears.

    ``*_items`` are this month's line-item dicts for each family; they are mutated in place
    exactly as :func:`apply_stage` always has (part-paid items get their amount reduced).
    Pass copies when the same items feed two runs (the record and its mirror).

    ``ledger`` is an ``outstanding.ArrearsLedger`` over the arrears rows this copy may
    collect, or ``None`` for no arrears. It is not flushed here: the caller saves it once
    the record is written.
    """
    state = state or WaterfallState(net_salary=gross)
    result = WaterfallResult(state)

    mess_items = [item for item in regular_items if _is_mess(item)]
    other_items = [item for item in regular_items if not _is_mess(item)]

    def current(family):
        if family == ATTENDANCE:
            survived = apply_stage(attendance_items, state, family=ATTENDANCE)
            result.attendance.extend(survived)
        elif family == REGULAR:
            # v1: the regular family in the order the engine built it. Each item is still
            # filed under its own family so a later v2 run collects its arrears in the
            # right slot.
            survived = []
            for item in regular_items:
                survived.extend(apply_stage(
                    [item], state, family=MESS if _is_mess(item) else OTHER_REGULAR))
            result.regular.extend(survived)
        elif family == MESS:
            survived = apply_stage(mess_items, state, family=MESS)
            result.regular.extend(survived)
        elif family == OTHER_REGULAR:
            survived = apply_stage(other_items, state, family=OTHER_REGULAR)
            result.regular.extend(survived)
        elif family == TAX:
            outcome = apply_tax_stage(tax_items, state, family=TAX)
            survived = outcome['line_items']
            result.tax.extend(survived)
            result.tax_paid += outcome['tax_paid']
            result.tax_outstanding_keys.extend(outcome['outstanding_keys'])
        elif family == LOAN:
            survived = apply_stage(loan_items, state, family=LOAN)
            result.loan.extend(survived)
        elif family == ADVANCE:
            survived = apply_stage(advance_items, state, family=ADVANCE)
            result.advance.extend(survived)
        else:
            raise ValueError(f'Unknown current deduction family {family!r}')
        result.ordered.extend(survived)

    def carried(family):
        if ledger is None:
            return
        if family == ALL:
            collected = ledger.consume(state, outstanding_line_item_type, families=None,
                                       latch=False)
        else:
            # Once a deduction has gone short nothing further is collected this month:
            # the arrear stays owed on the row that raised it, so nothing new is raised.
            if state.carry_forward or state.net_salary <= ZERO:
                return
            collected = ledger.consume(state, outstanding_line_item_type,
                                       families={family}, latch=True)
        result.arrears.extend(collected)
        result.ordered.extend(collected)

    for family, kind in plan_for(version):
        if kind == CURRENT:
            current(family)
        else:
            carried(family)

    return result


def _sum_by_description(items, key=None, prefix=''):
    out = {}
    for item in items:
        name = key or f"{prefix}{item['description']}"
        out[name] = float(Decimal(str(out.get(name, 0))) + Decimal(str(item['amount'])))
    return out


def paid_dicts(result, tax_enabled=True):
    """The record's JSON deduction fields from one waterfall run: what was actually paid.

    ``{'regular_deductions', 'tax_deductions', 'loan_deductions', 'advance_deductions',
    'attendance_deductions', 'outstanding_deductions'}`` keyed exactly as the record has
    always stored them — every advance as ``Advance Recovery``, tax as ``Monthly Tax``,
    collected arrears as ``Paid <carried key>``.
    """
    return {
        'regular_deductions': _sum_by_description(result.regular),
        'tax_deductions': {'Monthly Tax': float(result.tax_paid)} if tax_enabled else {},
        'loan_deductions': _sum_by_description(result.loan),
        'advance_deductions': _sum_by_description(result.advance, key='Advance Recovery'),
        'attendance_deductions': _sum_by_description(result.attendance),
        'outstanding_deductions': _sum_by_description(result.arrears, prefix='Paid '),
    }
