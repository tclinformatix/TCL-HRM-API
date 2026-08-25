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


def log_bulk_action(job, action, instance, changes=None):
    """Write one audit entry for a bulk-created/updated record."""
    request_stub = audit_request_stub(job)
    _audit_logger.log_action(
        request=request_stub,
        action=action,
        model_name=type(instance).__name__,
        record_id=str(getattr(instance, 'pk', instance)),
        changes=changes,
    )
