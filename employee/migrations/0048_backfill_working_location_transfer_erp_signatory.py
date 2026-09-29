"""
One-time backfill: push every existing EmployeeWorkingLocationTransferSignatoryApprovalLayer
row's actual historical state into ERP's signatory engine (via
HRMSignatoryImportApprovalsView / ERPSignatoryClient.import_approvals), so
pre-existing transfer requests are connected to ERP the same way newly-submitted
ones are — without pretending their approval history never happened.

Unlike the salary-advance backfill, this one is NOT opt-in: the next migration
(0049) drops the legacy signatory tables, so skipping this step would silently
lose the approval history. Instead:
  - it runs on every `migrate`; on a fresh database there are no legacy rows,
    so it makes no ERP calls at all;
  - any task that fails to import raises at the end, which rolls this migration
    back and stops `migrate` before 0049 deletes anything. Fix the cause (usually
    ERP unreachable, or the `employee_working_location_transfer` HRMTaskType row
    missing in ERP) and re-run `migrate`;
  - tasks ERP already has approvals for are skipped, so a re-run after a partial
    import only imports what is still missing;
  - to deliberately drop the legacy history without importing it, set
    SKIP_WORKING_LOCATION_TRANSFER_ERP_BACKFILL=true for that `migrate` run.

It also repairs two things the legacy flow left behind:
  - a Pending request with no approval layers (its company had no signatory
    layer configured) could never be approved. It goes back to Draft so it can
    be submitted into the ERP chain.
  - an Approved, not-yet-applied request was scheduled with its task arguments
    in the wrong order, so the legacy task would have failed. Its legacy
    PeriodicTask is replaced with one for apply_employee_working_location_transfer.
    Requests whose transfer date has already passed are only logged: moving
    employees' locations from inside a migration would surprise whoever runs it.
"""

import logging
import os

from django.db import migrations

logger = logging.getLogger(__name__)

SKIP_ENV_VAR = 'SKIP_WORKING_LOCATION_TRANSFER_ERP_BACKFILL'
TASK_TYPE = 'employee_working_location_transfer'

# EmployeeWorkingLocationTransferRequest.STATUS_CHOICES -> hrm_bridge.models.TASK_STATUS_CHOICES (ERP-side)
_HRM_TO_ERP_STATUS = {
    'Draft': 'draft',
    'Pending': 'pending',
    'Approved': 'approved',
    'Rejected': 'rejected',
    'Cancelled': 'cancelled',
}


def _comments_text(comments):
    if not comments:
        return ''
    if isinstance(comments, str):
        return comments
    if isinstance(comments, dict) and isinstance(comments.get('comments'), str):
        return comments['comments']
    return str(comments)


def _build_layers(transfer_request):
    """One ERP layer per legacy approval row, in signatory-layer order."""
    # A decided request's untouched layers were never going to be acted on.
    task_decided = transfer_request.status != 'Pending'
    layers = []
    approvals = transfer_request.approval_layers.select_related('signatory', 'action_by').order_by(
        'signatory__signatory_layer', 'pk'
    )
    for approval in approvals:
        approver_ids = list(approval.signatory.signatory.values_list('employee_id', flat=True))
        if not approver_ids:
            continue
        layer_status = approval.status
        if layer_status == 'Pending' and task_decided:
            layer_status = 'Bypassed'
        acted = approval.action_by_id is not None
        layers.append({
            'role_type': 'signatory',
            'approver_employee_ids': approver_ids,
            'status': layer_status,
            'action_by_employee_id': approval.action_by.employee_id if acted else None,
            'comments': _comments_text(approval.comments),
            # updated_at is the closest available proxy for "when this layer was
            # acted on" — the legacy rows don't track an action timestamp.
            'action_at': approval.updated_at.isoformat() if (acted and approval.updated_at) else None,
        })
    for sequence, layer in enumerate(layers, start=1):
        layer['sequence'] = sequence
    return layers


def _reschedule_approved_transfers(TransferRequest):
    from django.utils import timezone
    from django_celery_beat.models import PeriodicTask
    from employee.models import EmployeeWorkingLocationTransferRequest
    from employee.utils.utils_employee_working_location_transfer.utils_signatory_handler import (
        EmployeeWorkingLocationTransferSignatoryHandler,
    )

    handler = EmployeeWorkingLocationTransferSignatoryHandler()
    today = timezone.localdate()
    overdue = []
    # Every legacy schedule points at the removed task, applied or not.
    PeriodicTask.objects.filter(task='employee.tasks.update_employee_working_location').delete()

    for legacy in TransferRequest.objects.filter(status='Approved', transfer_applied=False):
        if legacy.transfer_date <= today:
            overdue.append(legacy.pk)
            continue
        handler.schedule_transfer(
            EmployeeWorkingLocationTransferRequest.objects.select_related('employee').get(pk=legacy.pk)
        )
    if overdue:
        logger.warning(
            "Working location transfer backfill: approved transfers %s are past their transfer date but "
            "were never applied. Apply them with employee.tasks.apply_employee_working_location_transfer "
            "once confirmed.", overdue,
        )


def backfill_erp_signatory(apps, schema_editor):
    TransferRequest = apps.get_model('employee', 'EmployeeWorkingLocationTransferRequest')

    stuck = TransferRequest.objects.filter(status='Pending', approval_layers__isnull=True)
    stuck_ids = list(stuck.values_list('pk', flat=True))
    if stuck_ids:
        TransferRequest.objects.filter(pk__in=stuck_ids).update(status='Draft')
        logger.warning(
            "Working location transfer backfill: pending requests %s had no approval layers and were "
            "moved back to Draft for resubmission.", stuck_ids,
        )

    _reschedule_approved_transfers(TransferRequest)

    transfers = TransferRequest.objects.filter(approval_layers__isnull=False).distinct().select_related(
        'employee', 'initiated_by', 'current_location', 'transferred_location',
    )
    if not transfers.exists():
        return

    if os.environ.get(SKIP_ENV_VAR, '').lower() in ('1', 'true', 'yes'):
        logger.warning(
            "Skipping working location transfer ERP-signatory backfill (%s is set): the legacy approval "
            "history of %s request(s) will be dropped by the next migration.",
            SKIP_ENV_VAR, transfers.count(),
        )
        return

    # Needs a live outbound call to ERP — not something the frozen historical
    # models can do, so this imports the real application module.
    from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

    client = ERPSignatoryClient()
    imported, skipped, failed = 0, 0, []

    for transfer_request in transfers:
        employee = transfer_request.employee
        company_id = employee.employee_company_id if employee else None
        layers = _build_layers(transfer_request)
        if not company_id or not layers:
            skipped += 1
            continue

        try:
            if client.check_existing_layers(TASK_TYPE, transfer_request.pk):
                skipped += 1
                continue
            client.import_approvals(
                task_type=TASK_TYPE,
                hrm_object_id=transfer_request.pk,
                company_id=company_id,
                submitter_employee_id=transfer_request.initiated_by.employee_id if transfer_request.initiated_by_id else None,
                status=_HRM_TO_ERP_STATUS.get(transfer_request.status, 'pending'),
                payload={
                    'employee_id': employee.employee_id,
                    'employee_name': ' '.join(filter(None, [
                        employee.employee_first_name, employee.employee_middle_name, employee.employee_last_name,
                    ])),
                    'current_location': transfer_request.current_location.name,
                    'transferred_location': transfer_request.transferred_location.name,
                    'transfer_date': str(transfer_request.transfer_date),
                    'reason': transfer_request.reason,
                },
                layers=layers,
            )
            imported += 1
        except ERPSignatoryError as e:
            failed.append(transfer_request.pk)
            logger.warning("Working location transfer ERP-signatory backfill: request %s failed: %s", transfer_request.pk, e)
        except Exception:
            failed.append(transfer_request.pk)
            logger.exception("Working location transfer ERP-signatory backfill: request %s raised unexpectedly", transfer_request.pk)

    logger.info(
        "Working location transfer ERP-signatory backfill complete: %s imported, %s skipped, %s failed.",
        imported, skipped, len(failed),
    )
    if failed:
        raise RuntimeError(
            f"Working location transfer ERP-signatory backfill failed for request(s) {failed}. "
            f"Nothing has been deleted; fix the cause and re-run migrate, or set {SKIP_ENV_VAR}=true "
            f"to drop their legacy approval history."
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0047_alter_employeeworkinglocationtransferrequest_status'),
        ('django_celery_beat', '0018_improve_crontab_helptext'),
    ]

    operations = [
        migrations.RunPython(backfill_erp_signatory, noop_reverse),
    ]
