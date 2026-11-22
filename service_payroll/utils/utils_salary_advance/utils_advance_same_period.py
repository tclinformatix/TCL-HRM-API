"""
One open request per employee per pay period.

An advance recovers from a single period (``recovery_start_period``), and an emergency record
and an early-payout request are each about one period too. Two open requests for the same
period double-count the same salary: the headroom of the second is computed while the first
is still undecided, and the payroll that recovers them sees two claims on one month.

So a new advance is refused only when *the same period* already has something not yet paid
out - a draft, pending, approved or part-disbursed advance, an early-payout request still
in flight, or an open emergency record (which raises its own advance). Advances against
other periods are allowed whatever their state; the old rule refused any new request while
any advance at all was pending.
"""

IN_FLIGHT_ADVANCE_STATUSES = ('DRAFT', 'PENDING', 'APPROVED', 'PARTIALLY_DISBURSED')
IN_FLIGHT_COLLECTION_STATUSES = ('DRAFT', 'PENDING', 'APPROVED')


def same_period_conflict(employee, period, *, exclude_advance_pk=None, exclude_record_pk=None):
    """Why ``employee`` cannot open another advance for ``period``, or ``None``."""
    from service_payroll.models import (
        EmergencyAdvancePayout, PayrollPaymentCollection, SalaryAdvance,
    )

    if employee is None or period is None:
        return None

    advances = SalaryAdvance.objects.filter(
        employee=employee, recovery_start_period=period, status__in=IN_FLIGHT_ADVANCE_STATUSES)
    if exclude_advance_pk:
        advances = advances.exclude(pk=exclude_advance_pk)
    advance = advances.order_by('created_at').first()
    if advance:
        return (f'Advance #{advance.pk} for {period.period_name} is still '
                f'{advance.get_status_display().lower()}. An employee can have one advance per '
                f'pay period that is not yet disbursed; finish or cancel that one first.')

    collection = (PayrollPaymentCollection.objects
                  .filter(employee=employee, payroll_run__pay_period=period,
                          status__in=IN_FLIGHT_COLLECTION_STATUSES)
                  .order_by('created_at').first())
    if collection:
        return (f'An early salary payout request for {period.period_name} is still '
                f'{collection.get_status_display().lower()} (#{collection.pk}).')

    records = EmergencyAdvancePayout.objects.filter(
        employee=employee, pay_period=period, status__in=EmergencyAdvancePayout.OPEN_STATUSES)
    if exclude_record_pk:
        records = records.exclude(pk=exclude_record_pk)
    record = records.first()
    if record:
        return (f'Emergency record #{record.pk} is open for {period.period_name}. '
                f'Raise the advance from that record instead.')
    return None
