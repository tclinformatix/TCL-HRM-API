"""
Recovering deductions that earlier pay periods could not collect.

When a salary cannot cover everything the waterfall wants to deduct, the shortfall is
written to an ``OutstandingDeductions`` row and carried into the following month. Later runs
pay it down against whatever salary is left after that month's own deductions.

**Why this needs to be reversible.** Everything else a payroll run writes belongs to the
run: records, line items, tax details — recalculating deletes them and builds them again.
These rows do not. They belong to an *earlier* run, and calculation reaches out and mutates
them in place. So recalculating used to draw the employee's arrears down a second time,
against line items that no longer existed, and a third time on the third attempt. The
balance fell every time somebody pressed Recalculate.

:func:`reverse_consumption` undoes exactly what one run took, so a recalculation starts from
the same arrears the first attempt saw. It is driven by structured ``payment_history``
entries rather than by re-deriving amounts, because only the history knows what a
half-finished earlier attempt actually managed to collect.

Rows written before this module carry the amount in a display string
(``"old amount: 500.0, new amount: 200.0"``). Those are still read, so arrears raised by the
old code reverse correctly too.

**Calculation only proposes; approval settles.** A calculated run's payments are written to
``payment_history`` stamped ``pending`` and leave the stored ``outstanding`` /
``total_outstanding`` / ``outstanding_sources`` alone. Those stored figures are what the
debt *is*, and they used to fall the moment any later month was calculated — July's row
showed 401 owed while August and September were both still awaiting approval, and the
9,733 July actually carried was visible nowhere. :func:`settle_consumption` moves a run's
pending payments into the stored figures when it is approved.

Every reader that decides what a run may still collect (:func:`arrears_owed`,
:func:`live_arrears_by_source`, :class:`ArrearsLedger`) takes the other live runs' pending
payments off in memory first (:func:`_take_off_pending`), so two calculated-but-unapproved
months still cannot both collect the same taka. Entries written before the flag existed
carry no ``pending`` key and are treated as settled, which is what they were: their amount
is already out of the stored figures.
"""

import copy
from decimal import Decimal

from . import waterfall

#: Column-name prefix for the arrears-owed snapshot in every export.
#:
#: The exports route columns by name — one builder sections them with ``startswith
#: ('Outstanding')``, another with substring tests for ``'loan'``, ``'tax'`` and
#: ``'mess'``, and an unrecognised name falls through to a default that files it under
#: allowances. So the owed figure needs a name no other rule can claim: unprefixed it
#: collides with the carry-forward column that uses the same keys, and a bare
#: ``'Personal Loan'`` would be summed as a deduction. Tested before the keyword rules,
#: never after.
ARREARS_OWED_PREFIX = 'Owed: '

#: History-entry flag: a calculation collected this, approval has not settled it yet.
PENDING = 'pending'

#: The part of a key with no advance or loan behind it: all of a tax or mess fooding arrear.
UNATTRIBUTED = ''

#: ``{family: rank}`` — the client's serial, as the v2 plan collects arrears. Used to order
#: the keys within one row for every policy version.
_COLLECTION_RANK = {
    family: rank for rank, family in enumerate(
        family for family, kind in waterfall.STAGE_PLANS[2] if kind == waterfall.CARRIED
    )
}


def _as_decimal(value):
    try:
        return Decimal(str(value))
    except (TypeError, ValueError):
        return Decimal('0.00')


def _record_payment(outstanding_record, payroll_run, key, old_amount, amount_paid,
                    allocations_paid=None, family=None):
    """Append one structured history entry.

    The legacy display fields (``<key>`` and ``remaining_amount``) are written alongside the
    structured ones so anything still reading the old shape keeps working — including the
    string-parsing restore in ``update_payroll_record_calculation``.

    ``allocations_paid`` is ``[{source_type, source_id, amount}]`` naming which advances or
    loans this payment drew down, so :func:`reverse_consumption` can put the attribution
    back as well as the money.
    """
    new_amount = old_amount - amount_paid
    entry = {
        'payroll_run_id': payroll_run.pk,
        'key': key,
        'amount_paid': float(amount_paid),
        'old_amount': float(old_amount),
        'new_amount': float(new_amount),
        f'{key}': f'old amount: {float(old_amount)}, new amount: {float(new_amount)}',
        'remaining_amount': float(new_amount),
        # Not yet out of the stored balance: approval does that (settle_consumption).
        PENDING: True,
    }
    if allocations_paid:
        entry['allocations_paid'] = allocations_paid
    if family:
        entry['family'] = family
    if outstanding_record.payment_history is None:
        outstanding_record.payment_history = []
    outstanding_record.payment_history.append(entry)


def arrears_rows(model, employee, company, pay_period):
    """This employee's arrears rows that ``pay_period`` is entitled to see, oldest first.

    One queryset, three callers — :func:`consume`, :func:`live_arrears_by_source` and
    :func:`arrears_owed`. They must agree exactly: a row that is collectable but not
    netted off bills the same debt twice, and a row that is reported as owed but never
    collected is a balance the sheet shows forever.

    **Only earlier periods.** A shortfall belongs to the period whose salary could not
    cover it, so a row raised by a *later* period is a debt against a salary nobody has
    earned yet. That is not hypothetical: TCL10005 carried 737,000 of loan arrears raised
    by a December run that was calculated before September's, and because the old lookup
    ordered by ``created_at`` with no period predicate at all, September would have
    collected it first. The employee's own run cannot appear here either — one employee
    cannot be in two live runs in one period (``_validate_no_duplicate_employees_in_pay_period``),
    and rows this run raised are deleted with its records before any recalculation.

    **Not a cancelled run's.** ``_resolve_addable_employees`` deliberately lets an employee
    join a replacement run in the same period as a cancelled one, and cancelling a run does
    not clear the arrears it raised, so those rows sit there live. A shortfall from a run
    that was thrown away is not a debt anyone should be collecting.

    Company-scoped because arrears raised by another company's payroll are not this run's
    to collect, so they are not this run's to net off or report either.

    Ordered by the *period* the shortfall arose in, not by ``created_at``: periods are
    frequently calculated out of order, and "oldest arrears first" means oldest debt, not
    oldest row. ``created_at`` and ``pk`` are tiebreakers because two runs legitimately
    share one pay period — one per working location.
    """
    return model.objects.filter(
        employee=employee,
        total_outstanding__gt=0,
        employee__employee_company=company,
        payroll_run__pay_period__end_date__lt=pay_period.start_date,
    ).exclude(
        payroll_run__status='CANCELLED',
    ).select_related('payroll_run__pay_period').order_by(
        'payroll_run__pay_period__start_date', 'created_at', 'pk',
    )


def source_token(allocation):
    """Names the advance or loan behind one allocation: ``'ADVANCE:59'``."""
    return f"{allocation.get('source_type')}:{allocation.get('source_id')}"


def key_items(row, key):
    """``{source: Decimal}``: the separate debts one arrears key holds on one row.

    Two advances short-paid in one period share the "Outstanding Advance Recovery" key, each
    with its own allocation. Sums to what the key holds: allocations are clamped to it, and
    anything beyond them is the :data:`UNATTRIBUTED` part.
    """
    left = max(_as_decimal((row.outstanding or {}).get(key, 0)), Decimal('0.00'))
    items = {}
    for allocation in (row.outstanding_sources or {}).get(key) or []:
        amount = min(_as_decimal(allocation.get('amount')), left)
        if amount <= Decimal('0.00'):
            continue
        token = source_token(allocation)
        items[token] = items.get(token, Decimal('0.00')) + amount
        left -= amount
    if left > Decimal('0.00'):
        items[UNATTRIBUTED] = left
    return items


def _is_pending(entry):
    return isinstance(entry, dict) and entry.get(PENDING) is True


def _apply_payment(outstanding, sources, key, amount, allocations_paid):
    """Take ``amount`` off ``outstanding[key]`` and its allocations, in place.

    Clamped to what the key still holds, so a balance someone corrected by hand cannot be
    driven negative. Returns what was actually taken, for ``total_outstanding``.
    """
    held = _as_decimal(outstanding.get(key, 0))
    taken = min(_as_decimal(amount), max(held, Decimal('0.00')))
    if taken <= Decimal('0.00'):
        return Decimal('0.00')
    outstanding[key] = float(held - taken)
    _take_allocations(sources, key, allocations_paid)
    return taken


def _take_allocations(sources, key, allocations_paid):
    """The inverse of :func:`_restore_allocations`: draw a payment off the sources it named."""
    for paid in allocations_paid or []:
        amount = _as_decimal(paid.get('amount'))
        for allocation in (sources or {}).get(key) or []:
            if (allocation.get('source_type') == paid.get('source_type')
                    and allocation.get('source_id') == paid.get('source_id')):
                available = _as_decimal(allocation.get('amount'))
                allocation['amount'] = float(max(available - amount, Decimal('0.00')))
                break


def _take_off_pending(rows, pay_period):
    """``rows`` with earlier periods' pending payments taken off — in memory only.

    The stored figures hold only what approved runs have collected. A run deciding what it
    may collect has to see the debt as it will stand once the earlier calculated runs are
    approved too, or two unapproved months would each collect the same arrear. So each
    row's ``outstanding``, ``outstanding_sources`` and ``total_outstanding`` are replaced
    with copies less those payments.

    **Only runs for ``pay_period`` or an earlier one.** ``pay_period`` itself counts so a
    reader after the calculation (the recovery preview) sees this run's own proposal; one
    employee cannot be in two live runs of one period. An older month has first
    claim on the debt. A later month's proposal is not: recalculating August must see what
    July still owes, not what is left after a September run that was calculated against
    August's old figures — that hid July's 400 of carried TDS from August entirely. The
    later run is the stale one, and recalculating it picks up the earlier month's new
    proposal.

    **Never save one of these rows whole** — that would write the pending payments into
    the stored balance, the very thing this exists to stop. :meth:`ArrearsLedger.flush`
    saves ``payment_history`` alone for that reason.

    A pending entry whose run has since been cancelled or deleted is ignored: cancelling
    reverses it (``reverse_consumption``), and one that somehow survived is a collection
    nobody will ever approve.
    """
    from service_payroll.models import PayrollRun

    run_ids = {entry.get('payroll_run_id')
               for row in rows for entry in (row.payment_history or [])
               if _is_pending(entry)}
    if not run_ids:
        return rows
    live_runs = set(PayrollRun.objects.filter(
        pk__in=run_ids, pay_period__start_date__lte=pay_period.start_date,
    ).exclude(status='CANCELLED').values_list('pk', flat=True))

    for row in rows:
        pending = [entry for entry in (row.payment_history or [])
                   if _is_pending(entry) and entry.get('payroll_run_id') in live_runs]
        if not pending:
            continue
        outstanding = copy.deepcopy(row.outstanding or {})
        sources = copy.deepcopy(row.outstanding_sources or {})
        total = _as_decimal(row.total_outstanding)
        for entry in pending:
            key, amount = _entry_payment(entry)
            if key is not None:
                total -= _apply_payment(outstanding, sources, key, amount,
                                        entry.get('allocations_paid'))
        row.outstanding = outstanding
        row.outstanding_sources = sources
        row.total_outstanding = max(total, Decimal('0.00'))
    return rows


def collectable_rows(model, employee, company, pay_period):
    """:func:`arrears_rows`, evaluated, with earlier runs' pending payments taken off."""
    return _take_off_pending(
        list(arrears_rows(model, employee, company, pay_period)), pay_period,
    )


def arrears_owed(model, employee, company, pay_period):
    """``{key: float}`` this employee owes as arrears at the *start* of ``pay_period``.

    Snapshotted onto the payroll record so the sheet can say what is owed in the month it
    is owed. Until this existed the debt was invisible unless it happened to be collected:
    :func:`consume` returns early when there is no salary left, and the sheet's outstanding
    columns are either what this record *raised* or what it *paid*. An employee whose
    salary was already exhausted therefore showed a 555,555 advance nowhere at all, on
    either the month that billed it or the month that owed it.

    Must be read **before** :func:`consume` runs — it draws the same rows down in place, so
    afterwards the opening balance is unrecoverable.

    Keyed the same way ``OutstandingDeductions.outstanding`` is, so the owed figure and the
    "Paid Outstanding ..." figure line up key for key on the sheet.
    """
    totals = {}
    rows = collectable_rows(model, employee, company, pay_period)

    for row in rows:
        for key, amount in (row.outstanding or {}).items():
            amount = _as_decimal(amount)
            if amount <= Decimal('0.00'):
                continue
            totals[key] = totals.get(key, Decimal('0.00')) + amount

    return {key: float(amount) for key, amount in totals.items()}


def carried_to_next_period(record):
    """``{key: float}`` this record actually hands to the period after it.

    Two things are owed going out, and the column only ever showed the first:

    * what *this* month's waterfall billed and could not collect —
      ``outstanding_deductions_for_current_month``; and
    * what this month was **owed coming in** and did not fully collect —
      ``arrears_owed_at_period_start`` less the matching ``Paid <key>`` in
      ``outstanding_deductions``.

    Missing the second reads as zero in exactly the month it matters. A 15,000 advance
    carried whole out of September is not billed again in October — the loan and advance
    calculators net it off via :func:`live_arrears_by_source`, correctly — so October's own
    carry dict is empty, and a sheet showing 845 collected against 15,000 owed still
    announced that nothing was carried forward. The 14,155 was never lost: it sits on
    September's row, which is why November's brought-forward figure was right all along.

    **Derived, and it has to stay derived.** The dict this reads is the same one handed to
    ``OutstandingDeductions.objects.create(outstanding=...)``. Folding the unpaid
    brought-forward balance into the stored field would raise a *second* arrears row for a
    debt the earlier period's row still holds, and :func:`arrears_owed` sums every row it
    can see — so the next month would be owed the same taka twice, and collect it twice
    whenever the salary could cover both. That is the bug ``outstanding_sources`` was added
    to stop; this is the display half of the same rule.

    Keys are the carried-forward keys (``Outstanding Advance Recovery``), matching both
    inputs: :func:`arrears_owed` copies them verbatim and the payment columns prefix them
    with ``Paid ``.
    """
    carried = {}

    for key, amount in (getattr(record, 'outstanding_deductions_for_current_month', None) or {}).items():
        amount = _as_decimal(amount)
        if amount > Decimal('0.00'):
            carried[key] = carried.get(key, Decimal('0.00')) + amount

    paid = getattr(record, 'outstanding_deductions', None) or {}
    for key, owed in (getattr(record, 'arrears_owed_at_period_start', None) or {}).items():
        # Never negative: a month may collect an arrear raised *after* the snapshot was
        # taken, and reporting that as a credit against next month would understate the debt.
        unpaid = _as_decimal(owed) - _as_decimal(paid.get(f'Paid {key}', 0))
        if unpaid > Decimal('0.00'):
            carried[key] = carried.get(key, Decimal('0.00')) + unpaid

    return {key: float(amount) for key, amount in carried.items()}


def live_arrears_by_source(model, employee, company, pay_period):
    """``{(source_type, source_id): Decimal}`` still owed as arrears by this employee.

    What a deduction must **not** bill again. An advance short-paid in an earlier run has
    its shortfall sitting in an arrears row, and that row will be collected by
    :func:`consume` this run — so re-deriving a fresh installment from
    ``remaining_balance``, which the shortfall never left, bills the same taka twice.

    Scoped identically to :func:`consume` — see :func:`arrears_rows`. Netting off a row
    this run cannot collect would suppress a legitimate installment forever.
    """
    totals = {}
    rows = collectable_rows(model, employee, company, pay_period)

    for row in rows:
        outstanding = row.outstanding or {}
        for key, allocations in (row.outstanding_sources or {}).items():
            # An allocation is only owed while its key still is. A key already paid down
            # to zero has allocations left in place as history, and counting those would
            # suppress a legitimate installment forever.
            remaining_on_key = _as_decimal(outstanding.get(key, 0))
            if remaining_on_key <= Decimal('0.00'):
                continue

            for allocation in allocations or []:
                amount = _as_decimal(allocation.get('amount'))
                if amount <= Decimal('0.00'):
                    continue
                # Never claim more is owed for a source than the key still holds: a
                # part-paid key draws its allocations down in order, and the arithmetic
                # below cannot know which without re-reading the history.
                amount = min(amount, remaining_on_key)
                source = (allocation.get('source_type'), allocation.get('source_id'))
                totals[source] = totals.get(source, Decimal('0.00')) + amount

    return totals


def consume(model, employee, payroll_run, net_salary, total_deductions, line_item_type):
    """
    Pay down every one of this employee's carried-forward arrears from what is left of their
    salary: the v1 rule, where all arrears are collected after this month's deductions.

    Walks the rows :func:`arrears_rows` allows this period to see, oldest debt first, paying
    each key in full until the salary runs out; the key that runs out is part-paid and
    everything after it is left for next month. Returns
    ``{'line_items', 'net_salary', 'total_deductions'}``.

    A thin wrapper over :class:`ArrearsLedger`, which the v2 waterfall drives one family at
    a time.
    """
    ledger = ArrearsLedger(model, employee, payroll_run)
    state = waterfall.WaterfallState(net_salary=net_salary, total_deductions=total_deductions)
    line_items = ledger.consume(state, line_item_type, families=None, latch=False)
    ledger.flush()
    return {'line_items': line_items, 'net_salary': state.net_salary,
            'total_deductions': state.total_deductions}


class ArrearsLedger:
    """
    One employee's collectable arrears for one payroll run, loaded once and drawn down in
    slots.

    The v2 waterfall collects arrears a family at a time, interleaved with this month's
    deductions, so the same rows are visited several times per record. They are loaded once
    and mutated in memory (re-reading between slots would see a stale copy of a row an
    earlier slot already drew down) and saved once by :meth:`flush`.

    Loaded through :func:`collectable_rows`, so the in-memory figures already have other
    runs' pending payments off; only ``payment_history`` is ever written back.

    ``model`` is ``OutstandingDeductions`` or its system-generated mirror: each copy of the
    record consumes its own rows.
    """

    def __init__(self, model, employee, payroll_run, classifier=None):
        from service_payroll.utils.utils_salary_advance.outstanding_skips import projection_skips

        from . import families

        self.model = model
        self.employee = employee
        self.payroll_run = payroll_run
        self.rows = collectable_rows(
            model, employee, payroll_run.company, payroll_run.pay_period,
        )
        self.classifier = classifier or families.Classifier(company=payroll_run.company)
        self._changed = {}
        # Only ever non-empty inside an advance-limit projection. A real run sees none.
        self._skips = projection_skips(employee, payroll_run.pay_period)

    def owed(self):
        """``{key: float}`` owed at the start of the period. Call before consuming."""
        totals = {}
        for row in self.rows:
            for key, amount in (row.outstanding or {}).items():
                amount = _as_decimal(amount)
                if amount <= Decimal('0.00'):
                    continue
                totals[key] = totals.get(key, Decimal('0.00')) + amount
        return {key: float(amount) for key, amount in totals.items()}

    def owed_by_family(self):
        """``[{family, key, amount, payroll_run_id}]`` owed at the start of the period,
        oldest debt first: exactly the order :meth:`consume` collects in, which is what the
        sheet's live recalculation needs to reproduce the waterfall."""
        owed = []
        for row in self.rows:
            outstanding = row.outstanding or {}
            for key in self._in_collection_order(row, outstanding):
                amount = _as_decimal(outstanding[key])
                if amount <= Decimal('0.00'):
                    continue
                owed.append({
                    'family': self.family_of(row, key),
                    'key': key,
                    'amount': float(amount),
                    'payroll_run_id': row.payroll_run_id,
                })
        return owed

    def owed_items(self):
        """Every separate debt owed at the start of the period, in collection order: what
        HR chooses from when skipping. Call before consuming."""
        items = []
        for row in self.rows:
            outstanding = row.outstanding or {}
            for key in self._in_collection_order(row, outstanding):
                for source, amount in key_items(row, key).items():
                    items.append({
                        'run': row.payroll_run_id,
                        'key': key,
                        'source': source,
                        'family': self.family_of(row, key),
                        'amount': amount,
                        'period_name': row.payroll_run.pay_period.period_name,
                    })
        return items

    def _held_out(self, row, key):
        """``(amount, sources)`` of this key the projection is leaving out."""
        if not self._skips:
            return Decimal('0.00'), frozenset()
        items = key_items(row, key)
        sources = frozenset(source for source in items
                            if (row.payroll_run_id, key, source) in self._skips)
        return sum((items[source] for source in sources), Decimal('0.00')), sources

    def family_of(self, row, key):
        return self.classifier.for_arrears_key(
            key, row.outstanding_families, row.outstanding_sources,
        )

    def _in_collection_order(self, row, outstanding):
        """One row's keys by family priority, so carried TDS is paid before carried advance.

        The stored order is not a choice anyone made: ``outstanding`` is jsonb, which keeps
        keys sorted by length, so "Outstanding Advance Recovery" always came before
        "Outstanding Monthly Tax Deduction From Salary" and a v1 run with 400 left paid
        the advance instead of the tax. Rows still go oldest debt first; this only orders
        keys within one row. Ties keep the stored order (``sorted`` is stable).
        """
        return sorted(
            outstanding.keys(),
            key=lambda key: _COLLECTION_RANK.get(self.family_of(row, key), len(_COLLECTION_RANK)),
        )

    def consume(self, state, line_item_type, families=None, latch=False):
        """Collect arrears of ``families`` (``None`` = every family) from ``state``.

        Oldest debt first, each key in full until the salary runs out; the key that runs out
        is part-paid. With ``latch`` a part-payment sets ``state.carry_forward``, so every
        later stage of the waterfall carries its deductions whole: the same rule
        :func:`waterfall.apply_stage` applies to a current deduction that goes short.

        Returns the arrears line items, one per source drawn (see below).
        """
        from service_payroll.models import EmployeeLoan, SalaryAdvance

        line_items = []
        if state.net_salary <= Decimal('0.00'):
            return line_items

        exhausted = False
        for row in self.rows:
            if exhausted:
                break
            outstanding = row.outstanding or {}
            sources = row.outstanding_sources or {}

            for key in self._in_collection_order(row, outstanding):
                if exhausted:
                    break
                old_amount = _as_decimal(outstanding[key])
                if old_amount <= Decimal('0.00'):
                    continue
                family = self.family_of(row, key)
                if families is not None and family not in families:
                    continue

                held_out, skipped_sources = self._held_out(row, key)
                collectable = old_amount - held_out
                if collectable <= Decimal('0.00'):
                    continue

                amount_paid = min(collectable, state.net_salary)
                if amount_paid <= Decimal('0.00'):
                    exhausted = True
                    break
                if amount_paid < collectable:
                    exhausted = True
                    if latch:
                        state.carry_forward = True

                outstanding[key] = float(old_amount - amount_paid)
                state.net_salary = max(Decimal('0.00'), state.net_salary - amount_paid)
                state.total_deductions += amount_paid
                row.total_outstanding -= amount_paid
                row.outstanding = outstanding
                row.outstanding_sources = sources
                self._changed[row.pk] = row

                # Draw the payment down the key's source allocations, oldest first, and emit
                # one line item per source drawn. Approval settles a balance from the line
                # items that carry its FK, so an arrear collected against an advance has to
                # arrive as its own item with that FK or the advance is never credited for
                # money the employee has actually paid.
                #
                # The items share one description, so they still add up into a single
                # "Paid Outstanding ..." column on the record.
                allocations_paid = _draw_down_allocations(sources, key, amount_paid,
                                                          skip=skipped_sources)
                remaining = old_amount - amount_paid
                if allocations_paid:
                    for allocation in allocations_paid:
                        line_items.append({
                            'line_item_type': line_item_type,
                            'description': key,
                            'amount': _as_decimal(allocation['amount']),
                            'explanation': (
                                f'Paid: {allocation["amount"]} for the outstanding deduction: '
                                f'{key}. Remaining: {remaining}'
                            ),
                            'created_at': _now(),
                            **_source_reference(allocation, SalaryAdvance, EmployeeLoan),
                        })
                    # Whatever the key holds beyond its attributed sources: a key can be
                    # part attributed and part not, and an unattributed remainder is owed too.
                    unattributed = amount_paid - sum(
                        (_as_decimal(a['amount']) for a in allocations_paid), Decimal('0.00'),
                    )
                    if unattributed > Decimal('0.00'):
                        line_items.append({
                            'line_item_type': line_item_type,
                            'description': key,
                            'amount': unattributed,
                            'explanation': (
                                f'Paid: {unattributed} for the outstanding deduction: {key}. '
                                f'Remaining: {remaining}'
                            ),
                            'created_at': _now(),
                        })
                else:
                    line_items.append({
                        'line_item_type': line_item_type,
                        'description': key,
                        'amount': amount_paid,
                        'explanation': (
                            f'Paid: {amount_paid} for the outstanding deduction: {key}. '
                            f'Remaining: {remaining}'
                        ),
                        'created_at': _now(),
                    })

                _record_payment(row, self.payroll_run, key, old_amount, amount_paid,
                                allocations_paid=allocations_paid, family=family)

                if state.net_salary <= Decimal('0.00'):
                    exhausted = True

        return line_items

    def flush(self):
        """Save the pending payments every :meth:`consume` recorded.

        ``payment_history`` only. The balances on these rows are the in-memory view with
        pending payments taken off, and saving them would settle a calculation nobody has
        approved — see :func:`_take_off_pending`.
        """
        for row in self._changed.values():
            row.save(update_fields=['payment_history', 'updated_at'])
        self._changed = {}


def _draw_down_allocations(sources, key, amount_paid, skip=frozenset()):
    """Spend ``amount_paid`` against ``sources[key]``, oldest allocation first.

    Mutates the allocations in place — an allocation drawn to zero is left at zero rather
    than removed, because :func:`reverse_consumption` puts the money back onto it by
    ``(source_type, source_id)``. Returns ``[{source_type, source_id, amount}]`` naming what
    was actually drawn, which is both the line items to emit and the history to record.
    Allocations whose source is in ``skip`` are left untouched.
    """
    allocations = (sources or {}).get(key) or []
    remaining = _as_decimal(amount_paid)
    drawn = []

    for allocation in allocations:
        if remaining <= Decimal('0.00'):
            break
        available = _as_decimal(allocation.get('amount'))
        if available <= Decimal('0.00') or source_token(allocation) in skip:
            continue
        taken = min(available, remaining)
        allocation['amount'] = float(available - taken)
        remaining -= taken
        drawn.append({
            'source_type': allocation.get('source_type'),
            'source_id': allocation.get('source_id'),
            'amount': float(taken),
        })

    return drawn


def _source_reference(allocation, advance_model, loan_model):
    """``{'advance': <SalaryAdvance>}`` or ``{'loan': <EmployeeLoan>}`` for a line item.

    Resolved to an instance because ``PayrollLineItem`` carries real FKs, and those FKs are
    the only thing approval looks at when it decides which balance a collection settles.
    An id that no longer resolves yields no reference rather than an error: the money was
    still collected, and refusing to record it would be worse than recording it unattributed.
    """
    source_type = allocation.get('source_type')
    source_id = allocation.get('source_id')
    if source_id is None:
        return {}

    if source_type == waterfall.SOURCE_ADVANCE:
        advance = advance_model.objects.filter(pk=source_id).first()
        return {'advance': advance} if advance is not None else {}
    if source_type == waterfall.SOURCE_LOAN:
        loan = loan_model.objects.filter(pk=source_id).first()
        return {'loan': loan} if loan is not None else {}
    return {}


def reverse_consumption(payroll_run, employees=None, back_to_pending=False):
    """
    Give back every arrear this payroll run collected, on both the real and mirror rows.

    With ``back_to_pending`` the settled payments are put back into the stored balance but
    their entries are kept, flagged pending again: the run is returning to CALCULATED with
    its records intact, so its collection is once more a proposal awaiting approval rather
    than something that never happened. Without it the entries are removed — a cancelled
    run, or one about to be recalculated, collected nothing.

    Returns the number of rows money was actually given back to, which the reversal
    workflow reports to whoever cancelled the run — a reversal that silently restored
    nothing looks identical to one that had nothing to restore.

    Called before a recalculation, and by ``PayrollReversalUtils.reverse_run``. Without it a
    second calculate collects the same arrears again — see the module docstring.

    ``employees`` narrows the reversal to a subset, which is what the single-record edit path
    needs: recalculating one row must not hand back arrears the other rows are still holding.

    **This must not use :func:`arrears_rows`.** It is driven by ``payment_history``, and it
    has to reach every row this run actually paid — including rows the period predicate now
    refuses to collect from, and payments made before that predicate existed. Narrowing it
    to "rows this run would be allowed to collect today" would strand that money on the row
    forever, with the employee credited for nothing.
    """
    from service_payroll.models import (
        OutstandingDeductions, OutstandingDeductionsSystemGenerated,
    )

    if employees is None:
        employees = list(payroll_run.employees.all())

    rows_restored = 0
    for model in (OutstandingDeductions, OutstandingDeductionsSystemGenerated):
        # Rows this run raised are deleted with its payroll records (the FK cascades), so
        # only rows belonging to *earlier* runs can still hold its payments.
        candidates = model.objects.filter(employee__in=employees).exclude(
            payroll_run=payroll_run
        )
        for record in candidates:
            history = record.payment_history or []
            kept, restored = [], Decimal('0.00')
            outstanding = record.outstanding or {}
            sources = record.outstanding_sources or {}

            for entry in history:
                if not isinstance(entry, dict) or entry.get('payroll_run_id') != payroll_run.pk:
                    kept.append(entry)
                    continue
                if _is_pending(entry):
                    # Never reached the stored balance, so there is nothing to give back.
                    if back_to_pending:
                        kept.append(entry)
                    continue
                key, amount = _entry_payment(entry)
                if key is not None:
                    outstanding[key] = float(_as_decimal(outstanding.get(key, 0)) + amount)
                    # The attribution has to come back with the money, or the next
                    # calculate sees an unattributed arrear and bills the advance a fresh
                    # installment for it — the very double-bill the attribution prevents.
                    _restore_allocations(sources, key, entry.get('allocations_paid'))
                restored += amount
                if back_to_pending:
                    kept.append({**entry, PENDING: True})

            if back_to_pending and restored > Decimal('0.00'):
                record.outstanding = outstanding
                record.outstanding_sources = sources
                record.total_outstanding = record.total_outstanding + restored
                record.payment_history = kept
                record.save()
                rows_restored += 1
                continue

            if restored > Decimal('0.00') or len(kept) != len(history):
                record.outstanding = outstanding
                record.outstanding_sources = sources
                record.total_outstanding = record.total_outstanding + restored
                record.payment_history = kept
                record.save()
                if restored > Decimal('0.00'):
                    rows_restored += 1

    return rows_restored


def settle_consumption(payroll_run, employees=None):
    """
    Move this run's pending arrears payments into the stored balances, on approval.

    The other half of the pending rule (see the module docstring): calculation records what
    it collected, approval is what makes it collected. Idempotent — only entries still
    flagged pending are applied, and each is unflagged as it lands, so a repeated approval
    callback finds nothing left to do. Returns the number of rows settled.

    After this, :func:`reverse_consumption` treats the entries as settled and gives the
    money back, which is what reversing an approved run needs.
    """
    from service_payroll.models import (
        OutstandingDeductions, OutstandingDeductionsSystemGenerated,
    )

    if employees is None:
        employees = list(payroll_run.employees.all())

    rows_settled = 0
    for model in (OutstandingDeductions, OutstandingDeductionsSystemGenerated):
        candidates = model.objects.filter(
            employee__in=employees,
            payment_history__contains=[{'payroll_run_id': payroll_run.pk, PENDING: True}],
        ).exclude(payroll_run=payroll_run)
        for record in candidates:
            outstanding = record.outstanding or {}
            sources = record.outstanding_sources or {}
            taken = Decimal('0.00')

            for entry in record.payment_history or []:
                if not _is_pending(entry) or entry.get('payroll_run_id') != payroll_run.pk:
                    continue
                key, amount = _entry_payment(entry)
                if key is not None:
                    taken += _apply_payment(outstanding, sources, key, amount,
                                            entry.get('allocations_paid'))
                entry.pop(PENDING, None)

            record.outstanding = outstanding
            record.outstanding_sources = sources
            record.total_outstanding = max(
                _as_decimal(record.total_outstanding) - taken, Decimal('0.00'),
            )
            record.save()
            rows_settled += 1

    return rows_settled


def _restore_allocations(sources, key, allocations_paid):
    """Put a reversed payment back onto the allocations it was drawn from.

    Matched by ``(source_type, source_id)`` rather than by position: ``_draw_down_allocations``
    leaves an exhausted allocation in place at zero precisely so this can find it again.
    An entry naming a source the key no longer lists is appended rather than dropped — the
    money is owed either way, and losing which balance owes it is what this whole field
    exists to prevent.
    """
    if not allocations_paid:
        return

    allocations = sources.setdefault(key, [])
    for paid in allocations_paid:
        amount = _as_decimal(paid.get('amount'))
        if amount <= Decimal('0.00'):
            continue
        for allocation in allocations:
            if (allocation.get('source_type') == paid.get('source_type')
                    and allocation.get('source_id') == paid.get('source_id')):
                allocation['amount'] = float(
                    _as_decimal(allocation.get('amount')) + amount
                )
                break
        else:
            allocations.append({
                'source_type': paid.get('source_type'),
                'source_id': paid.get('source_id'),
                'amount': float(amount),
            })


def _entry_payment(entry):
    """``(key, amount)`` for one history entry, structured or legacy.

    A legacy entry has no ``key``; it stores the amount in a display string under the
    outstanding key itself, so the key is whatever field is not one of the known ones.
    """
    amount = _as_decimal(entry.get('amount_paid', 0))
    key = entry.get('key')
    if key is not None:
        return key, amount

    reserved = {'payroll_run_id', 'amount_paid', 'remaining_amount',
                'key', 'old_amount', 'new_amount', PENDING}
    for candidate in entry:
        if candidate not in reserved:
            return candidate, amount
    return None, amount


def _now():
    from django.utils import timezone
    return timezone.now()
