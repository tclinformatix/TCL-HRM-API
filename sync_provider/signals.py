"""
HRM -> ERP real-time push signals.

Every create/update/delete of a synced entity is recorded in the ``SyncOutbox``
(inside the current DB transaction) and, once that transaction commits, a Celery
task is enqueued to deliver it to ERP. This gives instant propagation without
adding ERP's latency/availability to the HRM save path, and — because the outbox
row is written atomically with the business change — no change is ever silently
lost (a periodic drain + the reconciliation pull are the backstops).

Coverage: companies, locations, employees, skills, salaries, approved leave,
attendance, and current shift assignments. Deletes carry the full serialized
payload so ERP can reverse the right rows.
"""

import logging

from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from business_company.models import Company, CompanyLocation
from employee.models import (
    EmployeeBasicInformation,
    EmployeeSkill,
    EmployeeWorkSchedule,
)
from service_payroll.models import EmployeeSalaryStructure
from service_leave_management.models import LeaveRequest
from attendance.models import AttendanceRecord

from .models import SyncOutbox

logger = logging.getLogger(__name__)


def queue_sync_event(entity_type, entity_id, action, data):
    """
    Record an outbound sync event and schedule its delivery after commit.

    The ``SyncOutbox`` row is created in the caller's transaction (atomic with the
    business change). ``transaction.on_commit`` guarantees we only try to deliver
    once the change is durably committed — never on a rollback.
    """
    try:
        row = SyncOutbox.objects.create(
            entity_type=entity_type,
            entity_id=str(entity_id),
            action=action,
            payload=data,
        )
    except Exception:  # never let sync bookkeeping break a business save
        logger.exception("Failed to enqueue sync event %s:%s", entity_type, entity_id)
        return

    def _dispatch():
        # Imported lazily so signals stay importable without Celery configured.
        from .tasks import deliver_sync_event
        try:
            deliver_sync_event.delay(str(row.id))
        except Exception:
            # Broker unreachable — the drain sweeper will pick the row up later.
            logger.warning("Could not enqueue delivery for %s; left for drain", row.id)

    transaction.on_commit(_dispatch)


# ---------------------------------------------------------------------------
# Master data: companies, locations, employees
# ---------------------------------------------------------------------------

@receiver(post_save, sender=Company)
def company_changed(sender, instance, created, **kwargs):
    from .serializers import CompanySerializer
    action = 'created' if created else 'updated'
    queue_sync_event('company', instance.id, action, CompanySerializer(instance).data)


@receiver(post_delete, sender=Company)
def company_deleted(sender, instance, **kwargs):
    queue_sync_event('company', instance.id, 'deleted', {'id': instance.id})


@receiver(post_save, sender=CompanyLocation)
def location_changed(sender, instance, created, **kwargs):
    from .serializers import CompanyLocationSerializer
    action = 'created' if created else 'updated'
    queue_sync_event('location', instance.id, action, CompanyLocationSerializer(instance).data)


@receiver(post_delete, sender=CompanyLocation)
def location_deleted(sender, instance, **kwargs):
    queue_sync_event('location', instance.id, 'deleted', {'id': instance.id})


@receiver(post_save, sender=EmployeeBasicInformation)
def employee_changed(sender, instance, created, **kwargs):
    from .serializers import EmployeeSerializer
    action = 'created' if created else 'updated'
    queue_sync_event('employee', instance.employee_id, action, EmployeeSerializer(instance).data)


@receiver(post_delete, sender=EmployeeBasicInformation)
def employee_deleted(sender, instance, **kwargs):
    queue_sync_event('employee', instance.employee_id, 'deleted',
                     {'employee_id': instance.employee_id})


# ---------------------------------------------------------------------------
# Planning data: skills, salaries, leave, attendance, shifts
# These map to ERP Resource* rows keyed by the record's own id, so deletes carry
# the full serialized payload to let ERP locate and remove the right rows.
# ---------------------------------------------------------------------------

@receiver(post_save, sender=EmployeeSkill)
def skill_changed(sender, instance, created, **kwargs):
    from .serializers import EmployeeSkillSyncSerializer
    action = 'created' if created else 'updated'
    queue_sync_event('skill', instance.id, action, EmployeeSkillSyncSerializer(instance).data)


@receiver(post_delete, sender=EmployeeSkill)
def skill_deleted(sender, instance, **kwargs):
    from .serializers import EmployeeSkillSyncSerializer
    queue_sync_event('skill', instance.id, 'deleted', EmployeeSkillSyncSerializer(instance).data)


@receiver(post_save, sender=EmployeeSalaryStructure)
def salary_changed(sender, instance, created, **kwargs):
    from .serializers import EmployeeSalarySyncSerializer
    action = 'created' if created else 'updated'
    queue_sync_event('pay_rate', instance.id, action, EmployeeSalarySyncSerializer(instance).data)


@receiver(post_delete, sender=EmployeeSalaryStructure)
def salary_deleted(sender, instance, **kwargs):
    from .serializers import EmployeeSalarySyncSerializer
    queue_sync_event('pay_rate', instance.id, 'deleted', EmployeeSalarySyncSerializer(instance).data)


@receiver(post_save, sender=LeaveRequest)
def leave_changed(sender, instance, created, **kwargs):
    from .serializers import LeaveSyncSerializer
    # ERP only materialises approved leave; a leave leaving 'Approved' becomes a delete.
    if str(instance.status) == 'Approved':
        action = 'created' if created else 'updated'
        queue_sync_event('leave', instance.id, action, LeaveSyncSerializer(instance).data)
    else:
        queue_sync_event('leave', instance.id, 'deleted', LeaveSyncSerializer(instance).data)


@receiver(post_delete, sender=LeaveRequest)
def leave_deleted(sender, instance, **kwargs):
    from .serializers import LeaveSyncSerializer
    queue_sync_event('leave', instance.id, 'deleted', LeaveSyncSerializer(instance).data)


@receiver(post_save, sender=AttendanceRecord)
def attendance_changed(sender, instance, created, **kwargs):
    from .serializers import AttendanceSyncSerializer
    action = 'created' if created else 'updated'
    queue_sync_event('attendance', instance.id, action, AttendanceSyncSerializer(instance).data)


@receiver(post_delete, sender=AttendanceRecord)
def attendance_deleted(sender, instance, **kwargs):
    from .serializers import AttendanceSyncSerializer
    queue_sync_event('attendance', instance.id, 'deleted', AttendanceSyncSerializer(instance).data)


@receiver(post_save, sender=EmployeeWorkSchedule)
def shift_changed(sender, instance, created, **kwargs):
    from .serializers import ShiftSyncSerializer
    # Only the current assignment is synced; a superseded one becomes a delete.
    if instance.is_current:
        action = 'created' if created else 'updated'
        queue_sync_event('shift', instance.id, action, ShiftSyncSerializer(instance).data)
    else:
        queue_sync_event('shift', instance.id, 'deleted', ShiftSyncSerializer(instance).data)


@receiver(post_delete, sender=EmployeeWorkSchedule)
def shift_deleted(sender, instance, **kwargs):
    from .serializers import ShiftSyncSerializer
    queue_sync_event('shift', instance.id, 'deleted', ShiftSyncSerializer(instance).data)
