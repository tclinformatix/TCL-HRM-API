"""What the signatories did, read back from ERP and written to the audit log once."""

import logging

from django.db import transaction

from employee.models import EmployeeOnboardingRequest
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

from .service import TASK_TYPE, log_event, request_as

logger = logging.getLogger(__name__)

_VERBS = {'Approved': 'approved', 'Rejected': 'rejected', 'Overridden': 'overridden', 'Bypassed': 'bypassed'}


def user_of(employee_code):
    from authentication.models import HRMUser
    if not employee_code:
        return None
    return (HRMUser.objects.filter(employee_profile_id=employee_code).first()
            or HRMUser.objects.filter(username=employee_code).first())


def rows_of(details):
    """Every signatory row of a signatory-details payload, in layer order."""
    layers = (details or {}).get('data') or {}
    return [
        row for _sequence, rows in sorted(layers.items(), key=lambda pair: int(pair[0]))
        for row in rows
    ]


def own_turn(details, employee_code, action):
    """
    The row this employee may approve/reject right now as its own signatory, or None.

    ERP also says yes to someone who may override another signatory's layer; that is a
    deliberate step on the detail page, never part of a bulk action.
    """
    for row in rows_of(details):
        approver = (row.get('sequence_approver_informtion') or {}).get('id')
        if (row.get('status') == 'Pending' and row.get(f'can_{action}')
                and str(approver) == str(employee_code)):
            return row
    return None


def record_decisions(pk):
    """
    Log each layer decision not logged yet and return them.

    ERP's callback says that a chain moved, not who moved it, so the chain itself is
    read. Safe to repeat. Never raises: the decision has already been acted on.
    """
    try:
        details = ERPSignatoryClient().get_signatory_details(TASK_TYPE, pk, all_false=True)
    except ERPSignatoryError as error:
        logger.warning('Could not read the decisions on %s:%s: %s', TASK_TYPE, pk, error)
        return []
    except Exception:
        logger.exception('Could not read the decisions on %s:%s', TASK_TYPE, pk)
        return []

    recorded = []
    with transaction.atomic():
        request_obj = EmployeeOnboardingRequest.objects.select_for_update().filter(pk=pk).first()
        if request_obj is None:
            return []
        log = dict(request_obj.signatory_log or {})
        seen = list(log.get('seen') or [])
        logged_layers = set()
        for row in rows_of(details):
            status = row.get('status')
            if status not in _VERBS or not row.get('action_at'):
                continue
            key = f"{row.get('pk')}:{status}:{row['action_at']}"
            if key in seen:
                continue
            seen.append(key)

            actor = row.get('action_by_information') or {}
            extra = row.get('extra_informations') or {}
            actor_code = actor.get('id') or extra.get('original_action_by_employee_id') or ''
            actor_name = actor.get('full_name') or extra.get('original_action_by_name') or actor_code
            # Approving for a layer settles every other signatory in it; one entry says so.
            layer = (row.get('sequence_no'), status, actor_code)
            if layer in logged_layers:
                continue
            logged_layers.add(layer)

            approver = row.get('sequence_approver_informtion') or {}
            comment = approver.get('comments') or ''
            notes = []
            if approver.get('id') and str(approver['id']) != str(actor_code):
                notes.append(f"for {approver.get('full_name') or approver['id']}")
            if log.get('bulk_by') and str(log['bulk_by']) == str(actor_code):
                notes.append('bulk action')
            log_event(
                request_as(user_of(actor_code)), request_obj,
                f"Layer {row.get('sequence_no')} {_VERBS[status]} by {actor_name or 'unknown'}"
                f"{' (' + ', '.join(notes) + ')' if notes else ''}"
                f"{': ' + comment if comment else ''}",
                changes=[
                    {'field_name': 'Decision', 'old_value': 'Pending', 'new_value': status},
                    {'field_name': 'Comment', 'old_value': None, 'new_value': comment or None},
                ],
            )
            recorded.append({
                'status': status, 'comment': comment, 'code': actor_code, 'name': actor_name,
            })
        if recorded or seen != list(log.get('seen') or []):
            log['seen'] = seen
            EmployeeOnboardingRequest.objects.filter(pk=pk).update(signatory_log=log)
    return recorded
