"""
Correct the salary location a payroll record was calculated against.

A record's ``payroll_location`` is a snapshot, frozen at calculation so that moving an
employee later does not rewrite the runs they were already paid in. The flip side is that a
snapshot taken from wrong data stays wrong, and an approved or paid run cannot be
recalculated to pick up the fix. July 2026 is that case: some records were snapshotted
against the wrong salary location.

:func:`change_record_payroll_location` is the sanctioned way to correct it in place. It moves
the record and its "as calculated" mirror, leaves an audit row
(``PayrollRecordLocationChange``) and, when the run's accrual voucher is already in ERP,
queues a cost-centre reclass so the ledger follows the record. Nothing else about the record
changes - the location is not an input to any amount.
"""

import logging

from django.core.exceptions import ValidationError
from django.db import transaction

logger = logging.getLogger(__name__)


def _uncovered(payroll_run, location):
    return location is not None and not payroll_run.location.filter(pk=location.pk).exists()


def change_record_payroll_location(record, new_location, reason, user=None,
                                   reclass_date=None, allow_uncovered=False):
    """Move ``record`` to ``new_location``. Returns the ``PayrollRecordLocationChange``.

    Refused when the location belongs to another company, is the one the record already
    has, or the run is cancelled. A location the run does not cover is refused too unless
    ``allow_uncovered``: it is usually a typo, and moving a record out of its run's
    locations makes it disappear from the run's location filters.
    """
    from service_payroll.models import (
        ERPVoucherReference, PayrollRecord, PayrollRecordLocationChange,
        PayrollRecordSystemGenerated,
    )

    reason = (reason or '').strip()
    if not reason:
        raise ValidationError('Give a reason for changing the salary location.')

    with transaction.atomic():
        record = (PayrollRecord.objects.select_for_update(of=('self',))
                  .select_related('payroll_run', 'employee', 'payroll_location')
                  .get(pk=record.pk))
        run = record.payroll_run

        if run.status == 'CANCELLED':
            raise ValidationError(f'Payroll run "{run.run_name}" is cancelled.')
        if new_location is None:
            raise ValidationError('Choose the salary location to move the record to.')
        if new_location.company_id != run.company_id:
            raise ValidationError(f'{new_location} does not belong to {run.company}.')
        if record.payroll_location_id == new_location.pk:
            raise ValidationError(
                f'{record.employee.employee_id} already has {new_location} as its salary location.')
        if _uncovered(run, new_location) and not allow_uncovered:
            raise ValidationError(
                f'{new_location} is not one of the locations of payroll run "{run.run_name}". '
                f'Tick "allow a location outside the run" if that is intended.')

        old_location = record.payroll_location
        # .update(): the field is editable=False and save() would re-run the record's own
        # arithmetic on an approved record. Only the location moves.
        PayrollRecord.objects.filter(pk=record.pk).update(payroll_location=new_location)
        PayrollRecordSystemGenerated.objects.filter(
            payroll_run=run, employee=record.employee,
        ).update(payroll_location=new_location)

        accrual_posted = ERPVoucherReference.objects.filter(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=str(run.pk),
            status__in=ERPVoucherReference.LIVE_STATUSES,
        ).exists()

        change = PayrollRecordLocationChange.objects.create(
            payroll_record=record, payroll_run=run, employee=record.employee,
            old_location=old_location, new_location=new_location, reason=reason,
            changed_by=user if getattr(user, 'pk', None) else None,
            reclass_date=reclass_date or run.pay_period.end_date,
            erp_status=(PayrollRecordLocationChange.ERP_PENDING if accrual_posted
                        else PayrollRecordLocationChange.ERP_NOT_REQUIRED),
        )

        if accrual_posted:
            transaction.on_commit(lambda: queue_reclass(change.pk))

    logger.info('Payroll record %s moved from %s to %s (change %s, ERP %s)',
                record.pk, old_location, new_location, change.pk, change.erp_status)
    return change


def queue_reclass(change_id):
    from service_payroll.tasks import post_payroll_cost_center_reclass
    post_payroll_cost_center_reclass.delay(change_id)


def build_reclass_payload(change):
    """The ERP payload for one location change: the employee's accrual row as it stands,
    and the disbursement batches whose salary payable has to move with it."""
    from service_payroll.models import ERPVoucherReference
    from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
        build_accrual_payload_row,
    )

    record = change.payroll_record
    run = change.payroll_run
    row = build_accrual_payload_row(record)
    # The reclass rebuilds the lines that were posted, so the row has to describe the
    # record as accrued - the old location is what was charged.
    row['payroll_location_id'] = str(change.old_location_id) if change.old_location_id else None

    batches = [
        reference.source_id.split(':', 1)[1]
        for reference in ERPVoucherReference.objects.filter(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id__startswith=f'{run.pk}:',
            status__in=ERPVoucherReference.LIVE_STATUSES,
        )
    ]
    return {
        'company_reference_id': str(run.company_id),
        'payroll_run_id': str(run.pk),
        'payroll_record_id': str(record.pk),
        'change_id': str(change.pk),
        'old_location_id': str(change.old_location_id) if change.old_location_id else None,
        'new_location_id': str(change.new_location_id),
        'reclass_date': (change.reclass_date or run.pay_period.end_date).isoformat(),
        'reason': change.reason,
        'run_label': run.run_name,
        'submitted_by_employee_id': getattr(change.changed_by, 'username', '') or '',
        'accrual_row': row,
        'disbursement_batches': batches,
    }
