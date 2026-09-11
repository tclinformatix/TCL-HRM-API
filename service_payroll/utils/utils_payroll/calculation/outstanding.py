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
"""

from decimal import Decimal

from . import waterfall


def _as_decimal(value):
    try:
        return Decimal(str(value))
    except (TypeError, ValueError):
        return Decimal('0.00')


def _record_payment(outstanding_record, payroll_run, key, old_amount, amount_paid,
                    allocations_paid=None):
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
    }
    if allocations_paid:
        entry['allocations_paid'] = allocations_paid
    outstanding_record.payment_history.append(entry)


def live_arrears_by_source(model, employee, company):
    """``{(source_type, source_id): Decimal}`` still owed as arrears by this employee.

    What a deduction must **not** bill again. An advance short-paid in an earlier run has
    its shortfall sitting in an arrears row, and that row will be collected by
    :func:`consume` this run — so re-deriving a fresh installment from
    ``remaining_balance``, which the shortfall never left, bills the same taka twice.

    Company-scoped for the same reason :func:`consume` is: arrears raised by another
    company's payroll are not this run's to collect, so they are not this run's to net off
    either.
    """
    totals = {}
    rows = model.objects.filter(
        employee=employee,
        total_outstanding__gt=0,
        employee__employee_company=company,
    ).values_list('outstanding', 'outstanding_sources')

    for outstanding, sources in rows:
        outstanding = outstanding or {}
        for key, allocations in (sources or {}).items():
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
    Pay down this employee's carried-forward arrears from what is left of their salary.

    Walks the employee's outstanding rows oldest first, paying each key in full until the
    salary runs out; the key that runs out is part-paid and everything after it is left for
    next month. Returns ``{'line_items', 'net_salary', 'total_deductions'}``.

    ``model`` is ``OutstandingDeductions`` or its system-generated mirror, so the real
    waterfall and the untouched "as calculated" one each consume their own rows.

    Where a key names the advance or loan it came out of (``outstanding_sources``), the
    payment is drawn down those sources and emitted as one line item per source, carrying
    the FK — which is what lets approval credit the balance for arrears the employee has
    actually paid.
    """
    from service_payroll.models import EmployeeLoan, SalaryAdvance

    line_items = []
    exhausted = False

    # Scoped to the run's company: an employee's arrears from a different company's payroll
    # are not this run's to collect. The lookup had no company filter at all.
    outstanding_records = model.objects.filter(
        employee=employee,
        total_outstanding__gt=0,
        employee__employee_company=payroll_run.company,
    ).order_by('created_at', 'pk')

    if net_salary <= Decimal('0.00'):
        return {'line_items': line_items, 'net_salary': net_salary,
                'total_deductions': total_deductions}

    for outstanding_record in outstanding_records:
        if exhausted:
            break
        outstanding = outstanding_record.outstanding or {}
        sources = outstanding_record.outstanding_sources or {}
        changed = False

        for key in list(outstanding.keys()):
            if exhausted:
                break
            old_amount = _as_decimal(outstanding[key])
            if old_amount <= Decimal('0.00'):
                continue

            amount_paid = min(old_amount, net_salary)
            if amount_paid <= Decimal('0.00'):
                exhausted = True
                break
            if amount_paid < old_amount:
                exhausted = True

            outstanding[key] = float(old_amount - amount_paid)
            net_salary = max(Decimal('0.00'), net_salary - amount_paid)
            total_deductions += amount_paid
            outstanding_record.total_outstanding -= amount_paid
            changed = True

            # Draw the payment down the key's source allocations, oldest first, and emit one
            # line item per source drawn. Approval settles a balance from the line items that
            # carry its FK, so an arrear collected against an advance has to arrive as its
            # own item with that FK or the advance is never credited for money the employee
            # has actually paid — which is how the same 5,000 came to sit in
            # `remaining_balance` for months after it was collected.
            #
            # The items share one description, so they still add up into a single
            # "Paid Outstanding ..." column on the record.
            allocations_paid = _draw_down_allocations(
                sources, key, amount_paid,
            )
            if allocations_paid:
                for allocation in allocations_paid:
                    line_items.append({
                        'line_item_type': line_item_type,
                        'description': key,
                        'amount': _as_decimal(allocation['amount']),
                        'explanation': (
                            f'Paid: {allocation["amount"]} for the outstanding deduction: '
                            f'{key}. Remaining: {old_amount - amount_paid}'
                        ),
                        'created_at': _now(),
                        **_source_reference(allocation, SalaryAdvance, EmployeeLoan),
                    })
                # Whatever the key holds beyond its attributed sources — a key can be part
                # attributed and part not, and an unattributed remainder is still owed.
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
                            f'Remaining: {old_amount - amount_paid}'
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
                        f'Remaining: {old_amount - amount_paid}'
                    ),
                    'created_at': _now(),
                })

            _record_payment(outstanding_record, payroll_run, key, old_amount, amount_paid,
                            allocations_paid=allocations_paid)

            if net_salary <= Decimal('0.00'):
                exhausted = True

        if changed:
            outstanding_record.outstanding = outstanding
            outstanding_record.outstanding_sources = sources
            outstanding_record.save()

    return {'line_items': line_items, 'net_salary': net_salary,
            'total_deductions': total_deductions}


def _draw_down_allocations(sources, key, amount_paid):
    """Spend ``amount_paid`` against ``sources[key]``, oldest allocation first.

    Mutates the allocations in place — an allocation drawn to zero is left at zero rather
    than removed, because :func:`reverse_consumption` puts the money back onto it by
    ``(source_type, source_id)``. Returns ``[{source_type, source_id, amount}]`` naming what
    was actually drawn, which is both the line items to emit and the history to record.
    """
    allocations = (sources or {}).get(key) or []
    remaining = _as_decimal(amount_paid)
    drawn = []

    for allocation in allocations:
        if remaining <= Decimal('0.00'):
            break
        available = _as_decimal(allocation.get('amount'))
        if available <= Decimal('0.00'):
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


def reverse_consumption(payroll_run, employees=None):
    """
    Give back every arrear this payroll run collected, on both the real and mirror rows.

    Called before a recalculation. Without it a second calculate collects the same arrears
    again — see the module docstring.

    ``employees`` narrows the reversal to a subset, which is what the single-record edit path
    needs: recalculating one row must not hand back arrears the other rows are still holding.
    """
    from service_payroll.models import (
        OutstandingDeductions, OutstandingDeductionsSystemGenerated,
    )

    if employees is None:
        employees = list(payroll_run.employees.all())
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
                key, amount = _entry_payment(entry)
                if key is not None:
                    outstanding[key] = float(_as_decimal(outstanding.get(key, 0)) + amount)
                    # The attribution has to come back with the money, or the next
                    # calculate sees an unattributed arrear and bills the advance a fresh
                    # installment for it — the very double-bill the attribution prevents.
                    _restore_allocations(sources, key, entry.get('allocations_paid'))
                restored += amount

            if restored > Decimal('0.00') or len(kept) != len(history):
                record.outstanding = outstanding
                record.outstanding_sources = sources
                record.total_outstanding = record.total_outstanding + restored
                record.payment_history = kept
                record.save()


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
                'key', 'old_amount', 'new_amount'}
    for candidate in entry:
        if candidate not in reserved:
            return candidate, amount
    return None, amount


def _now():
    from django.utils import timezone
    return timezone.now()
