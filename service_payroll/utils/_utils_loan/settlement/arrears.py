"""
Taking a payment off loan shortfalls payroll has already carried forward.

A shortfall is the same debt as the balance still on the loan. Money that arrives outside
payroll has to come off both, or a later run collects as arrears what was already paid in.
"""

from decimal import Decimal

from service_payroll.models import OutstandingDeductions, OutstandingDeductionsSystemGenerated
from service_payroll.utils.utils_payroll.calculation import waterfall

ZERO = Decimal('0.00')

#: The payroll record and its system-generated mirror each carry their own copy.
_MODELS = {'real': OutstandingDeductions, 'mirror': OutstandingDeductionsSystemGenerated}


def _amount(value):
    return Decimal(str(value or 0))


def _is_for(allocation, loan):
    return (allocation.get('source_type') == waterfall.SOURCE_LOAN
            and str(allocation.get('source_id')) == str(loan.pk))


def _rows(model, loan):
    return (model.objects.filter(employee_id=loan.employee_id, total_outstanding__gt=0)
            .exclude(payroll_run__status='CANCELLED')
            .order_by('payroll_run__pay_period__start_date', 'created_at', 'pk'))


def _held(row, key, allocation):
    return min(_amount(allocation.get('amount')), _amount((row.outstanding or {}).get(key)))


def owed(loan):
    """What payroll is carrying as arrears for this loan."""
    return sum((
        _held(row, key, allocation)
        for row in _rows(OutstandingDeductions, loan)
        for key, allocations in (row.outstanding_sources or {}).items()
        for allocation in allocations or [] if _is_for(allocation, loan)
    ), ZERO)


def settle(loan, amount, receipt_id):
    """Take up to ``amount`` off this loan's arrears, oldest first. Returns what was taken,
    in the shape :func:`restore` puts back. ``None`` clears them all: the loan is paid."""
    applied = []
    for name, model in _MODELS.items():
        left = None if amount is None else _amount(amount)
        for row in _rows(model, loan).select_for_update(of=('self',)):
            taken_from_row = ZERO
            for key, allocations in (row.outstanding_sources or {}).items():
                for allocation in allocations or []:
                    if not _is_for(allocation, loan):
                        continue
                    held = _held(row, key, allocation)
                    taken = held if left is None else min(held, left)
                    if taken <= ZERO:
                        continue
                    allocation['amount'] = float(_amount(allocation.get('amount')) - taken)
                    row.outstanding[key] = float(_amount(row.outstanding.get(key)) - taken)
                    taken_from_row += taken
                    if left is not None:
                        left -= taken
                    # Beside payroll's own collections, so the row explains its balance.
                    row.payment_history = (row.payment_history or []) + [{
                        'loan_settlement_receipt_id': receipt_id, 'key': key,
                        'amount_paid': float(taken),
                    }]
                    applied.append({'model': name, 'row_id': row.pk, 'key': key,
                                    'amount': str(taken)})
            if taken_from_row > ZERO:
                row.total_outstanding = max(_amount(row.total_outstanding) - taken_from_row, ZERO)
                row.save(update_fields=['outstanding', 'outstanding_sources',
                                        'total_outstanding', 'payment_history', 'updated_at'])
    return applied


def restore(loan, applied, receipt_id):
    """Put back what :func:`settle` took. A row whose payroll has since been recalculated is
    gone, and the recalculation has already worked out its own shortfall."""
    for entry in applied or []:
        row = (_MODELS[entry['model']].objects.select_for_update()
               .filter(pk=entry['row_id']).first())
        if row is None:
            continue
        key, amount = entry['key'], _amount(entry['amount'])
        for allocation in (row.outstanding_sources or {}).get(key) or []:
            if _is_for(allocation, loan):
                allocation['amount'] = float(_amount(allocation.get('amount')) + amount)
                break
        row.outstanding = row.outstanding or {}
        row.outstanding[key] = float(_amount(row.outstanding.get(key)) + amount)
        row.total_outstanding = _amount(row.total_outstanding) + amount
        row.payment_history = [
            item for item in (row.payment_history or [])
            if not (isinstance(item, dict)
                    and item.get('loan_settlement_receipt_id') == receipt_id)]
        row.save(update_fields=['outstanding', 'outstanding_sources', 'total_outstanding',
                                'payment_history', 'updated_at'])
