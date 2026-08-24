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


def _as_decimal(value):
    try:
        return Decimal(str(value))
    except (TypeError, ValueError):
        return Decimal('0.00')


def _record_payment(outstanding_record, payroll_run, key, old_amount, amount_paid):
    """Append one structured history entry.

    The legacy display fields (``<key>`` and ``remaining_amount``) are written alongside the
    structured ones so anything still reading the old shape keeps working — including the
    string-parsing restore in ``update_payroll_record_calculation``.
    """
    new_amount = old_amount - amount_paid
    outstanding_record.payment_history.append({
        'payroll_run_id': payroll_run.pk,
        'key': key,
        'amount_paid': float(amount_paid),
        'old_amount': float(old_amount),
        'new_amount': float(new_amount),
        f'{key}': f'old amount: {float(old_amount)}, new amount: {float(new_amount)}',
        'remaining_amount': float(new_amount),
    })


def consume(model, employee, payroll_run, net_salary, total_deductions, line_item_type):
    """
    Pay down this employee's carried-forward arrears from what is left of their salary.

    Walks the employee's outstanding rows oldest first, paying each key in full until the
    salary runs out; the key that runs out is part-paid and everything after it is left for
    next month. Returns ``{'line_items', 'net_salary', 'total_deductions'}``.

    ``model`` is ``OutstandingDeductions`` or its system-generated mirror, so the real
    waterfall and the untouched "as calculated" one each consume their own rows.
    """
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
            _record_payment(outstanding_record, payroll_run, key, old_amount, amount_paid)

            if net_salary <= Decimal('0.00'):
                exhausted = True

        if changed:
            outstanding_record.outstanding = outstanding
            outstanding_record.save()

    return {'line_items': line_items, 'net_salary': net_salary,
            'total_deductions': total_deductions}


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

            for entry in history:
                if not isinstance(entry, dict) or entry.get('payroll_run_id') != payroll_run.pk:
                    kept.append(entry)
                    continue
                key, amount = _entry_payment(entry)
                if key is not None:
                    outstanding[key] = float(_as_decimal(outstanding.get(key, 0)) + amount)
                restored += amount

            if restored > Decimal('0.00') or len(kept) != len(history):
                record.outstanding = outstanding
                record.total_outstanding = record.total_outstanding + restored
                record.payment_history = kept
                record.save()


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
