"""
Push an HRM record into ERP's generic HRMTaskSnapshot table so it can be
routed through the ERP signatory engine.

Reuses the same transactional-outbox path (SyncOutbox + Celery delivery +
retry/dead-letter) as every other HRM -> ERP sync — this is a matter of
extending sync_provider's existing 'entity_type' router with one more type
('hrm_task'), not a new delivery mechanism. See sync_provider/signals.py
(queue_sync_event) and sync_consumer's WebhookService._ROUTES on the ERP side
(upsert_hrm_task) for the receiving end.
"""

from sync_provider.signals import queue_sync_event


def build_hrm_task_data(task_type, hrm_object_id, company_id, submitter_employee_id=None,
                        status='pending', payload=None, status_only=False):
    """The ``hrm_task`` event body, shared by the outbox push and inline delivery."""
    data = {
        'task_type': task_type,
        'hrm_object_id': str(hrm_object_id),
        'company_id': str(company_id) if company_id is not None else None,
        'submitter_employee_id': submitter_employee_id,
        'status': status,
        'payload': payload or {},
    }
    if status_only:
        # ERP updates the status of a snapshot that already exists and touches nothing
        # else. Without this the upsert rewrites the payload create_approvals stored (the
        # amount the approver reads) with {} and creates a snapshot for a record that was
        # never submitted — see signatory_bridge.status_sync.
        data['status_only'] = True
    return data


def push_hrm_task(task_type, hrm_object_id, action, company_id, submitter_employee_id=None,
                   status='pending', payload=None, status_only=False):
    """
    Args:
        task_type: registered HRMTaskType key, e.g. "salary_advance"
        hrm_object_id: pk of the real HRM record
        action: 'created' | 'updated' | 'deleted'
        company_id: HRM Company.id (resolved to CompanyModelSnapShot on the ERP side)
        submitter_employee_id: employee_id of whoever submitted the record
        status: one of hrm_bridge.models.TASK_STATUS_CHOICES keys on the ERP side
        payload: arbitrary JSON-serializable dict the signatory UI wants to display
        status_only: update only the status of an existing snapshot (never create one)
    """
    data = build_hrm_task_data(
        task_type, hrm_object_id, company_id, submitter_employee_id,
        status=status, payload=payload, status_only=status_only,
    )
    # Composite entity_id keeps the outbox log unambiguous across task types
    # (two workflows could otherwise both have a record with id=1).
    queue_sync_event('hrm_task', f"{task_type}:{hrm_object_id}", action, data)
