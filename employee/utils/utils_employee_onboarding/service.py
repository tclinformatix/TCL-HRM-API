"""
The life of an employee onboarding request: submit, route to the signatories, resubmit,
apply. Used by the Add Employee form, bulk upload, the employee profile and the Employee
Salary Structures page alike.
"""

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from employee.models import (
    EmployeeBasicInformation,
    EmployeeOnboardingDocument,
    EmployeeOnboardingRequest,
)
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from utils.storage_helpers import delete_field_file, delete_field_file_on_commit

from .runner import (
    OperationError,
    document_files,
    placeholder_for,
    run_operations,
    stored_copy_of,
    try_operations,
)
from .sections import SECTIONS, UPDATE, number, pending_key, snapshot, without_blank_sections

logger = logging.getLogger(__name__)

TASK_TYPE = 'employee_onboarding'
AUDIT_MODEL = 'EmployeeOnboardingRequest'

Request = EmployeeOnboardingRequest

_audit = AuditLogMixin()


class NoChanges(ValidationError):
    """The submitted values are the ones already stored."""

    def __init__(self):
        super().__init__('Nothing was changed, so there is nothing to send for approval.')


def user_name(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return 'System'
    employee = getattr(user, 'employee_profile', None)
    return employee.employee_full_name() if employee else user.username


def log_event(actor_request, request_obj, operation, changes=None, action='UPDATE'):
    """One audit entry on the request. ``actor_request`` carries who did it."""
    _audit.log_action(
        request=actor_request, action=action, model_name=AUDIT_MODEL,
        record_id=request_obj.pk, changes=changes or None, operation=operation,
    )


def request_as(user):
    """An audit actor outside an HTTP request (an ERP callback)."""
    from bulk_operations.utils.audit import BulkAuditRequestStub
    return BulkAuditRequestStub(user=user)


def changed_values(changes):
    """The request's changes as audit entries: ``[{field_name, old_value, new_value}]``."""
    return [
        {
            'field': f"{change['section']}.{field['name']}",
            'field_name': ' - '.join(filter(None, (
                change['label'], change.get('object_label'), field['label']))),
            'old_value': field['old']['display'],
            'new_value': field['new']['display'],
        }
        for change in changes for field in change['fields']
    ]


def section_labels(request_obj):
    return list(dict.fromkeys(change['label'] for change in request_obj.changes))


# ── Submission ───────────────────────────────────────────────────────────────

def _check_new_employee_code(employee_code, exclude_pk=None):
    if EmployeeBasicInformation.objects.filter(employee_id__iexact=employee_code).exists():
        raise ValidationError({'employee_id': ['An employee with this ID already exists.']})
    pending = Request.objects.filter(
        employee_code__iexact=employee_code, request_type=Request.TYPE_NEW,
        status=Request.STATUS_PENDING,
    ).exclude(pk=exclude_pk).first()
    if pending:
        raise ValidationError({'employee_id': [
            f'Employee ID {employee_code} is already waiting for approval in onboarding '
            f'request #{pending.pk}.'
        ]})


def _check_nothing_pending(employee, operations):
    wanted = {pending_key(item): item for item in operations}
    wanted.pop(None, None)
    pending = Request.objects.filter(
        employee=employee, request_type=Request.TYPE_UPDATE, status=Request.STATUS_PENDING)
    for request_obj in pending:
        for item in request_obj.operations:
            if pending_key(item) in wanted:
                raise ValidationError(
                    f"{SECTIONS[item['section']].label} of {employee.employee_id} already has a "
                    f'change waiting for approval in onboarding request #{request_obj.pk}.'
                )


def _keep_only_changes(operations, files, changes):
    """
    Reduce an update to the fields it really changes.

    The profile forms post every field of a tab. Storing them all would, on approval,
    also write back values that someone else has changed in the meantime.
    """
    by_index = {change['index']: change for change in changes}
    kept, kept_files, kept_changes = [], {}, []
    for item in operations:
        change = by_index[item['index']]
        changed = {field['name'] for field in change['fields']}
        if item['action'] == UPDATE:
            if not changed:
                continue
            keep = changed.union(SECTIONS[item['section']].inputs)
            item = {**item, 'data': {k: v for k, v in item['data'].items() if k in keep}}
        new_index = len(kept)
        for (index, name), uploaded in files.items():
            if index == item['index']:
                kept_files[(new_index, name)] = uploaded
        kept.append(dict(item))
        kept_changes.append({**change, 'index': new_index})
    return number(kept), kept_files, kept_changes


def _store_documents(request_obj, files):
    documents = []
    for (index, name), uploaded in files.items():
        uploaded.seek(0)
        documents.append(EmployeeOnboardingDocument.objects.create(
            request=request_obj, operation_index=index, field_name=name, file=uploaded,
            original_name=(uploaded.name or name)[:255],
            content_type=(getattr(uploaded, 'content_type', '') or '')[:120],
        ))
    return documents


def _value_after(operations, section_key, name, default=None):
    for item in operations:
        if item['section'] == section_key and name in item['data']:
            return item['data'][name]
    return default


def _full_name(operations):
    return ' '.join(
        str(part).strip() for part in (
            _value_after(operations, 'basic_information', 'employee_first_name'),
            _value_after(operations, 'basic_information', 'employee_middle_name'),
            _value_after(operations, 'basic_information', 'employee_last_name'),
        ) if part and str(part).strip()
    )


def submit(*, user, actor_request, source, operations, files=None, employee=None,
           employee_code=None, bulk_job=None, route=True):
    """
    Validate a change and file it for approval.

    ``employee`` for a change to an existing employee, ``employee_code`` for a new one.
    With ``route=False`` the caller sends it to the signatories later (bulk upload does,
    after its rows are committed).
    """
    files = files or {}
    is_new = employee is None
    employee_code = str(employee_code or '').strip() if is_new else employee.employee_id
    if is_new and not employee_code:
        raise ValidationError({'employee_id': ['Employee ID is required.']})
    number(operations)

    with transaction.atomic():
        if is_new:
            _check_new_employee_code(employee_code)
        else:
            # Two submissions for one employee wait for each other here, so both cannot
            # pass the check below.
            EmployeeBasicInformation.objects.select_for_update().get(pk=employee.pk)

        changes = try_operations(operations, files, employee_code, user)
        if is_new:
            changes = without_blank_sections(changes)
        else:
            operations, files, changes = _keep_only_changes(operations, files, changes)
            if not operations:
                raise NoChanges()
            _check_nothing_pending(employee, operations)

        if is_new:
            name = _full_name(operations)
            company_id = _value_after(operations, 'basic_information', 'employee_company')
            location_id = _value_after(operations, 'basic_information', 'employee_working_location')
        else:
            name = employee.employee_full_name()
            company_id = employee.employee_company_id
            location_id = employee.employee_working_location_id
        if not company_id:
            raise ValidationError('The employee has no company, so no signatories can be found.')

        request_obj = Request.objects.create(
            request_type=Request.TYPE_NEW if is_new else Request.TYPE_UPDATE,
            source=source,
            employee_code=employee_code,
            employee_name=name,
            employee=employee,
            company_id=company_id,
            working_location_id=location_id or None,
            operations=operations,
            changes=changes,
            submitted_by=user if getattr(user, 'is_authenticated', False) else None,
            submitted_by_name=user_name(user),
            bulk_job=bulk_job,
        )
        _store_documents(request_obj, files)

        origin = request_obj.get_source_display()
        if bulk_job is not None:
            origin += f' (job {bulk_job.pk}, file "{bulk_job.original_filename}")'
        log_event(
            actor_request, request_obj,
            f'{request_obj.request_type} request for {employee_code} submitted from {origin}: '
            f"{', '.join(section_labels(request_obj))}",
            changes=changed_values(changes), action='CREATE',
        )

    if route:
        try:
            send_to_signatories(request_obj, actor_request)
        except ERPSignatoryError as error:
            _discard(request_obj)
            raise ValidationError(f'Could not send for approval: {error}')
    return request_obj


def _discard(request_obj):
    """Drop a request the signatories never received. Its audit entries stay."""
    documents = [document.file for document in request_obj.documents.all()]
    pk = request_obj.pk
    request_obj.delete()
    for stored in documents:
        delete_field_file(stored)
    try:
        # ERP may have opened the chain and only its answer got lost.
        ERPSignatoryClient().delete_approvals(TASK_TYPE, pk)
    except Exception as error:
        logger.info('No ERP chain removed for discarded %s:%s (%s)', TASK_TYPE, pk, error)


# ── Routing ──────────────────────────────────────────────────────────────────

def erp_payload(request_obj):
    """Display-only in ERP's Approval Center."""
    return {
        'employee_id': request_obj.employee_code,
        'employee_name': request_obj.employee_name,
        'request_type': 'New employee' if request_obj.request_type == Request.TYPE_NEW else 'Employee update',
        'sections': ', '.join(section_labels(request_obj)),
        'source': request_obj.get_source_display(),
    }


def send_to_signatories(request_obj, actor_request):
    """
    Open the approval chain. Raises ERPSignatoryError with ERP's reason.

    Call it with the request committed: ERP calls back within this very call, and a
    request that is not visible yet would leave the approvers without a notification.
    """
    submitter = request_obj.submitted_by
    profile = getattr(submitter, 'employee_profile', None) if submitter else None
    try:
        ERPSignatoryClient().create_approvals(
            task_type=TASK_TYPE,
            hrm_object_id=request_obj.pk,
            company_id=request_obj.company_id,
            submitter_employee_id=profile.employee_id if profile else None,
            status='pending',
            payload=erp_payload(request_obj),
            replace_stale=True,
        )
    except ERPSignatoryError as error:
        Request.objects.filter(pk=request_obj.pk).update(routing_error=str(error))
        request_obj.routing_error = str(error)
        log_event(actor_request, request_obj, f'Could not be sent to the signatories: {error}')
        raise
    now = timezone.now()
    Request.objects.filter(pk=request_obj.pk).update(routed_at=now, routing_error='')
    request_obj.routed_at, request_obj.routing_error = now, ''
    log_event(actor_request, request_obj, 'Sent to the signatories')


def send_bulk_job(job, actor_request):
    """Send a bulk upload's requests; one that fails keeps its reason and can be resent."""
    for request_obj in Request.objects.filter(
            bulk_job=job, status=Request.STATUS_PENDING, routed_at__isnull=True).order_by('pk'):
        try:
            send_to_signatories(request_obj, actor_request)
        except ERPSignatoryError:
            continue


# ── Resubmission ─────────────────────────────────────────────────────────────

_RESUBMITTED_FIELDS = (
    'status', 'employee_code', 'employee_name', 'company_id', 'working_location_id',
    'operations', 'changes', 'resubmitted_at', 'decided_by_code', 'decided_by_name',
    'decided_at', 'decision_comment', 'apply_error',
)


def _compare_versions(old_changes, new_changes):
    def flatten(changes):
        return {
            entry['field_name']: entry['new_value'] for entry in changed_values(changes)
        }
    old, new = flatten(old_changes), flatten(new_changes)
    return [
        {'field': name, 'field_name': name, 'old_value': old.get(name), 'new_value': new.get(name)}
        for name in dict.fromkeys([*old, *new]) if old.get(name) != new.get(name)
    ]


def resubmit(pk, *, user, actor_request, employee_code, operations, files, removed_documents=()):
    """
    Replace a rejected New request's contents and start a new approval round.

    Documents already uploaded are kept unless replaced or named in
    ``removed_documents`` (their ids).
    """
    removed = {str(document_id) for document_id in removed_documents}
    employee_code = str(employee_code or '').strip()
    number(operations)

    with transaction.atomic():
        request_obj = Request.objects.select_for_update().get(pk=pk)
        if request_obj.request_type != Request.TYPE_NEW or request_obj.status != Request.STATUS_REJECTED:
            raise ValidationError('Only a rejected new-employee request can be edited and resubmitted.')
        previous = {name: getattr(request_obj, name) for name in _RESUBMITTED_FIELDS}

        # The same block may sit at another position now, so documents follow their
        # section. Emergency contacts, the only repeated section, carry no files.
        old_sections = {item['index']: item['section'] for item in request_obj.operations}
        new_index = {item['section']: item['index'] for item in operations}
        superseded, kept, moved = [], {}, []
        for document in request_obj.documents.all():
            index = new_index.get(old_sections.get(document.operation_index))
            if (index is None or str(document.pk) in removed
                    or (index, document.field_name) in files):
                superseded.append(document)
                continue
            kept[(index, document.field_name)] = placeholder_for(document)
            if index != document.operation_index:
                moved.append((document, document.operation_index))
                document.operation_index = index
                document.save(update_fields=['operation_index'])

        _check_new_employee_code(employee_code, exclude_pk=request_obj.pk)
        changes = without_blank_sections(
            try_operations(operations, {**kept, **files}, employee_code, user))

        request_obj.status = Request.STATUS_PENDING
        request_obj.employee_code = employee_code
        request_obj.employee_name = _full_name(operations)
        request_obj.company_id = _value_after(operations, 'basic_information', 'employee_company')
        request_obj.working_location_id = _value_after(
            operations, 'basic_information', 'employee_working_location') or None
        request_obj.operations = operations
        request_obj.changes = changes
        request_obj.resubmitted_at = timezone.now()
        request_obj.decided_by_code = request_obj.decided_by_name = ''
        request_obj.decided_at = None
        request_obj.decision_comment = request_obj.apply_error = ''
        request_obj.save()
        added = _store_documents(request_obj, files)

    try:
        ERPSignatoryClient().reset_approvals(TASK_TYPE, request_obj.pk)
    except ERPSignatoryError as error:
        with transaction.atomic():
            for name, value in previous.items():
                setattr(request_obj, name, value)
            request_obj.save()
            for document, index in moved:
                document.operation_index = index
                document.save(update_fields=['operation_index'])
            for document in added:
                delete_field_file_on_commit(document.file)
                document.delete()
        log_event(actor_request, request_obj, f'Resubmission could not be sent to the signatories: {error}')
        raise ValidationError(f'Could not send for approval: {error}')

    with transaction.atomic():
        for document in superseded:
            delete_field_file_on_commit(document.file)
            document.delete()
    log_event(
        actor_request, request_obj, 'Edited after rejection and resubmitted for approval',
        changes=_compare_versions(previous['changes'], request_obj.changes),
    )
    return request_obj


# ── Applying ─────────────────────────────────────────────────────────────────

def stale_reason(request_obj):
    """
    Why the change no longer fits what is stored, or None.

    The approver was shown "current value -> requested value". If the current value has
    moved since, applying would silently undo someone's later change.
    """
    if request_obj.request_type != Request.TYPE_UPDATE:
        return None
    if not EmployeeBasicInformation.objects.filter(pk=request_obj.employee_code).exists():
        return f'Employee {request_obj.employee_code} no longer exists.'
    for change in request_obj.changes:
        if change['action'] == 'create':
            continue
        section = SECTIONS[change['section']]
        current = snapshot(section, section.find(request_obj.employee_code, change['object_id']))
        for field in change['fields']:
            if current[field['name']]['value'] != field['old']['value']:
                return (
                    f"{change['label']} - {field['label']} has changed since this was submitted "
                    f"(it was {field['old']['display'] or 'not set'} and is now "
                    f"{current[field['name']]['display'] or 'not set'}). Reject this request and "
                    f'ask for a new one.'
                )
    return None


def explain(error):
    if isinstance(error, OperationError):
        return f'{error.section.label}: {flatten_error(error)}'
    return flatten_error(error)


def approval_problem(request_obj):
    """Why the request could not be applied right now, or None. Changes nothing."""
    reason = stale_reason(request_obj)
    if reason:
        return reason
    try:
        try_operations(
            request_obj.operations, document_files(request_obj, placeholder_for),
            request_obj.employee_code, request_obj.submitted_by,
        )
    except Exception as error:
        logger.info('Onboarding request %s cannot be approved: %s', request_obj.pk, error)
        return explain(error)
    return None


def apply(request_obj, approver_name):
    """Create or change the employee. The caller holds the request's row lock."""
    reason = stale_reason(request_obj)
    if reason:
        raise ValidationError(reason)
    source = ''
    if request_obj.bulk_job_id:
        source = f' (bulk upload "{request_obj.bulk_job.original_filename}")'
    headline = (
        f'Applied from onboarding request #{request_obj.pk}{source}, requested by '
        f"{request_obj.submitted_by_name or 'unknown'}, approved by {approver_name or 'unknown'}"
    )
    run_operations(
        request_obj.operations, document_files(request_obj, stored_copy_of),
        request_obj.employee_code, request_obj.submitted_by, headline=headline,
    )
    if request_obj.request_type == Request.TYPE_NEW:
        request_obj.employee_id = request_obj.employee_code
