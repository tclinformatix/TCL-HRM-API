"""
One-time backfill: push every existing SalaryAdvanceSignatoryApprovalLayer
row's actual historical state into ERP's signatory engine (via
HRMSignatoryImportApprovalsView / ERPSignatoryClient.import_approvals), so
pre-existing salary advances are connected to ERP the same way newly-created
ones are — without pretending their approval history never happened.

This does NOT touch or drop SalaryAdvanceSignatoryLayer /
SalaryAdvanceSignatoryApprovalLayer — those tables and their data stay
exactly as they are, just no longer written to going forward (see
SalaryAdvanceUtils._push_erp_signatory / signatory_bridge).

Opt-in only: a bare `manage.py migrate` never performs the backfill. It only
runs when BACKFILL_SALARY_ADVANCE_ERP_SIGNATORY is set in the environment for
the process that applies this migration, so:
  - a fresh environment (or one that already ran it) is unaffected by re-running
    `migrate` normally
  - anyone who later needs to run this backfill (e.g. a different deployment,
    or after fixing data) can do so explicitly with:
        BACKFILL_SALARY_ADVANCE_ERP_SIGNATORY=true python manage.py migrate service_payroll 0081
    or, since it's already applied, by calling backfill_erp_signatory directly
    from a shell with the same env var set.
  - the import endpoint itself refuses (no-ops) per-task if approvals already
    exist for it, so this is safe to re-run over a partially-imported dataset.
"""

import logging
import os

from django.db import migrations

logger = logging.getLogger(__name__)

BACKFILL_ENV_VAR = 'BACKFILL_SALARY_ADVANCE_ERP_SIGNATORY'

# SalaryAdvance.STATUS_CHOICES -> hrm_bridge.models.TASK_STATUS_CHOICES (ERP-side)
_HRM_TO_ERP_STATUS = {
    'PENDING': 'pending',
    'APPROVED': 'approved',
    'PAID': 'approved',
    'RECOVERED': 'approved',
    'REJECTED': 'rejected',
    'CANCELLED': 'cancelled',
}


def _group_layers(layers):
    """Group rows by (layer_order, layer_type), preserving ascending
    layer_order order — this becomes the ERP sequence order."""
    groups = {}
    order = []
    for layer in layers:
        key = (layer.layer_order, layer.layer_type)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(layer)
    return [groups[key] for key in sorted(order)]


def _resolve_group(group):
    """Build one ERP `layers` entry from one (layer_order, layer_type) group."""
    layer_type = group[0].layer_type

    if layer_type == 'LINE_MANAGER':
        approver_ids = [g.line_manager_lead.employee_id for g in group if g.line_manager_lead_id]
        role_type = 'line_manager'
    elif layer_type == 'DEPARTMENT_HEAD':
        approver_ids = [g.department_lead.employee_id for g in group if g.department_lead_id]
        role_type = 'department_head'
    else:  # SIGNATORY — one row per config layer; eligible approvers come
        # from the layer config's own M2M, not from separate rows per person.
        approver_ids = []
        if group[0].signatory_id:
            approver_ids = list(group[0].signatory.signatory.values_list('employee_id', flat=True))
        role_type = 'signatory'

    if not approver_ids:
        return None

    statuses = {g.status for g in group}
    if 'Approved' in statuses:
        resolved_status = 'Approved'
    elif 'Rejected' in statuses:
        resolved_status = 'Rejected'
    elif statuses == {'Bypassed'}:
        resolved_status = 'Bypassed'
    else:
        resolved_status = 'Pending'

    actor = next((g for g in group if g.action_by_id), None)
    comments = ''
    if actor and actor.comments:
        comments = actor.comments if isinstance(actor.comments, str) else str(actor.comments)

    return {
        'role_type': role_type,
        'approver_employee_ids': approver_ids,
        'status': resolved_status,
        'action_by_employee_id': actor.action_by.employee_id if (actor and actor.action_by_id) else None,
        'comments': comments,
        # updated_at is the closest available proxy for "when this layer was
        # last acted on" — these rows don't separately track an action
        # timestamp distinct from their last modification.
        'action_at': actor.updated_at.isoformat() if (actor and actor.updated_at) else None,
    }


def backfill_erp_signatory(apps, schema_editor):
    if os.environ.get(BACKFILL_ENV_VAR, '').lower() not in ('1', 'true', 'yes'):
        logger.info(
            "Skipping salary-advance ERP-signatory backfill (%s not set to a truthy "
            "value) — this is expected on a normal migrate.",
            BACKFILL_ENV_VAR,
        )
        return

    SalaryAdvance = apps.get_model('service_payroll', 'SalaryAdvance')

    # Needs a live outbound call to ERP — not something the frozen historical
    # models can do, so this imports the real application module.
    from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

    client = ERPSignatoryClient()

    advances = SalaryAdvance.objects.filter(approval_layers__isnull=False).distinct()
    imported, skipped, failed = 0, 0, 0

    for advance in advances:
        employee = advance.employee
        company = getattr(employee, 'employee_company', None) if employee else None
        if not employee or not company:
            skipped += 1
            continue

        groups = _group_layers(list(advance.approval_layers.all().order_by('layer_order', 'pk')))
        layers_payload = [entry for entry in (_resolve_group(g) for g in groups) if entry]
        if not layers_payload:
            skipped += 1
            continue

        for i, entry in enumerate(layers_payload, start=1):
            entry['sequence'] = i

        try:
            client.import_approvals(
                task_type='salary_advance',
                hrm_object_id=advance.pk,
                company_id=company.id,
                submitter_employee_id=employee.employee_id,
                status=_HRM_TO_ERP_STATUS.get(advance.status, 'pending'),
                payload={
                    'advance_amount': str(advance.advance_amount),
                    'reason': advance.reason,
                },
                layers=layers_payload,
            )
            imported += 1
        except ERPSignatoryError as e:
            failed += 1
            logger.warning("Salary advance ERP-signatory backfill: advance %s failed: %s", advance.pk, e)
        except Exception:
            failed += 1
            logger.exception("Salary advance ERP-signatory backfill: advance %s raised unexpectedly", advance.pk)

    logger.info(
        "Salary advance ERP-signatory backfill complete: %s imported, %s skipped, %s failed.",
        imported, skipped, failed,
    )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0080_loansignatorylayer_loansignatoryapprovallayer_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill_erp_signatory, noop_reverse),
    ]
