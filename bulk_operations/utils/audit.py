"""
Audit trail hook for job bodies.

`system_manager.utils.audit_log.AuditLogMixin.log_action` expects an HTTP
request (it reads `request.user` and passes `request` straight to
`PrivateUserData._get_client_ip`, which does `request.META.get(...)`). Job
bodies run outside a request — on a Celery worker or a background thread —
so `BulkAuditRequestStub` stands in for one with just enough surface for
`log_action` to work: a `.user` (resolved from the job's acting employee)
and an empty `.META`. `log_action` never raises on a failed write (it logs a
warning and moves on), so a stub that's missing something merely produces a
quieter warning — it can never fail the import it's recording.
"""
import logging

from system_manager.utils.audit_log import AuditLogMixin

logger = logging.getLogger(__name__)


class BulkAuditRequestStub:
    """Minimal request-like object for `AuditLogMixin.log_action` outside a request."""

    def __init__(self, user=None):
        self.user = user
        self.META = {}


class _AuditLogger(AuditLogMixin):
    """Bare host for the mixin — job bodies have no viewset to hang it off."""


_audit_logger = _AuditLogger()


def audit_request_stub(job):
    """The stub `log_bulk_action` passes as `request` for one job's actions."""
    user = None
    employee = job.created_by
    hrm_user = getattr(employee, 'user_account', None) if employee else None
    if hrm_user is not None:
        user = hrm_user
    return BulkAuditRequestStub(user=user)


def bulk_operation_label(job, verb):
    """'Created via bulk upload (job 1a2b…, file "staff.xlsx")' — the history headline."""
    parts = [f'job {job.pk}']
    if getattr(job, 'original_filename', ''):
        parts.append(f'file "{job.original_filename}"')
    return f'{verb} via bulk upload ({", ".join(parts)})'


def bulk_changes(old_data, new_data):
    """Field-level {'field': {'old', 'new'}} diff, or None if nothing changed."""
    return _audit_logger._get_changes(dict(old_data or {}), dict(new_data or {}))


def log_bulk_action(job, action, instance, changes=None, record_id=None, operation=None):
    """Write one audit entry for a bulk-created/updated record."""
    request_stub = audit_request_stub(job)
    if operation is None:
        verb = {'CREATE': 'Created', 'UPDATE': 'Updated', 'DELETE': 'Deleted'}.get(action, action.title())
        operation = bulk_operation_label(job, verb)
    _audit_logger.log_action(
        request=request_stub,
        action=action,
        model_name=type(instance).__name__,
        record_id=str(record_id if record_id is not None else getattr(instance, 'pk', instance)),
        changes=changes,
        operation=operation,
    )


def log_job_event(request, job, action, operation, changes=None):
    """
    Audit a user's action on the job itself (upload / commit / cancel).

    Runs inside the HTTP request, so the real request is passed through and
    the entry carries the caller's IP and user agent.
    """
    _audit_logger.log_action(
        request=request,
        action=action,
        model_name='BulkUploadJob',
        record_id=str(job.pk),
        changes=changes,
        operation=operation,
    )
