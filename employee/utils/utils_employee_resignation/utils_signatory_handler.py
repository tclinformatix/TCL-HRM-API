import json
import logging
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import ClockedSchedule, PeriodicTask
from attendance.shift_resolver import resolve_window
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, register_status_sync
logger = logging.getLogger(__name__)

TASK_TYPE = 'employee_resignation'

class EmployeeResignationSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('pending', 'rejected')
    REJECTABLE_STATUSES = ('pending', 'approved')

    def _get_employee_resignation(self, hrm_object_id, lock=False):
        from ...models import EmployeeResignation
        queryset = EmployeeResignation.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        employee_resignation = self._get_employee_resignation(hrm_object_id)
        if not employee_resignation:
            return
        link = notification_service.generate_link(
            f'offboarding/employee-resignation-management/{employee_resignation.pk}?company={employee_resignation.employee.employee_company_id}'
        )
        if employee_resignation.status == 'rejected':
            employee_resignation.status = 'pending'
            employee_resignation.save(update_fields=['status'])

        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"Approval Required for Resignation Request for Employee {employee_resignation.employee.employee_full_name()}({employee_resignation.employee.employee_id})",
                    link=link,
                    description=(
                        f"Employee, {employee_resignation.employee.employee_full_name()}"
                        f"({employee_resignation.employee.employee_id}), has a resigantion request"
                    ),
                    company=employee_resignation.employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_resignation = self._get_employee_resignation(hrm_object_id, lock=True)
            if not employee_resignation:
                return None
            if employee_resignation.status not in self.APPROVABLE_STATUSES:
                if employee_resignation.status != 'approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', employee_resignation.status)
                return None

            employee_resignation.status = 'approved'
            employee_resignation.save(update_fields=['status'])
            self.update_employee_status(employee_resignation)

        def send():
            link = notification_service.generate_link(
                f'offboarding/my-resignation-requests/{employee_resignation.pk}?company={employee_resignation.employee.employee_company_id}'
            )
            notification = notification_service.create_notification(
                title="Resignation Request Approved",
                description=f"Your resignation request has been approved.",
                link=link,
                company=employee_resignation.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_resignation.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved', send)

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_resignation = self._get_employee_resignation(hrm_object_id, lock=True)
            if not employee_resignation or employee_resignation.status not in self.REJECTABLE_STATUSES:
                return

            if employee_resignation.status == 'approved':
                self.revert_employee_resignation(employee_resignation, payload)

            employee_resignation.status = 'rejected'
            employee_resignation.save(update_fields=['status'])

        def send():
            link = notification_service.generate_link(
                f'offboarding/my-resignation-requests/{employee_resignation.pk}?company={employee_resignation.employee.employee_company_id}'
            )
            notification = notification_service.create_notification(
                title="Resignation Request Rejected",
                description=f"Your resignation request has been rejected.",
                link=link,
                company=employee_resignation.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_resignation.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected', send)

    @staticmethod
    def _resignation_task_name(employee_resignation):
        return f"PK:{employee_resignation.pk}-{employee_resignation.employee.employee_id}: Employee Resignation"

    @transaction.atomic
    def revert_employee_resignation(self, employee_resignation, payload=None):
        from ...models import EmployeeBasicInformation, EmployeeStatusChangeAudit

        PeriodicTask.objects.filter(name=self._resignation_task_name(employee_resignation)).delete()

        employee = EmployeeBasicInformation.objects.select_for_update().get(pk=employee_resignation.employee_id)
        if employee.employee_status == 'Resigned':
            old_status_date = employee.employee_resigned_date
            employee.employee_status = 'Active'
            employee.employee_resigned_date = None
            employee.save(update_fields=['employee_status', 'employee_resigned_date'])

            actor_employee = self.actor_employee(payload)
            actor_id = (payload or {}).get('actor')
            EmployeeStatusChangeAudit.objects.create(
                employee=employee,
                old_status='Resigned',
                new_status='Active',
                old_status_date=old_status_date,
                new_status_date=None,
                changed_by=getattr(actor_employee, 'user_account', None) if actor_employee else None,
                changed_by_employee=actor_employee,
                changed_by_name=(
                    actor_employee.employee_full_name() if actor_employee else str(actor_id or 'System')
                ),
            )

    def update_employee_status(self, employee_resignation):
        last_working_day = employee_resignation.last_working_day or timezone.localdate()
        run_at = resolve_window(employee_resignation.employee, last_working_day).end_dt

        clocked, _ = ClockedSchedule.objects.get_or_create(clocked_time=run_at)
        PeriodicTask.objects.update_or_create(
            name=self._resignation_task_name(employee_resignation),
            defaults={
                'task': 'employee.tasks.apply_employee_resignation',
                'clocked': clocked,
                'args': json.dumps([str(employee_resignation.pk)]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,
                'description': f'Update Employee Status to Resigned: {employee_resignation}',
            }
        )


def register():
    from ...models import EmployeeResignation

    register_task_handler(TASK_TYPE, EmployeeResignationSignatoryHandler())
    # A cancellation closes ERP's chain, so no signatory can act on it afterwards.
    register_status_sync(
        TASK_TYPE, EmployeeResignation,
        {
            'draft': 'draft',
            'pending': 'pending',
            'approved': 'approved',
            'rejected': 'rejected',
            'cancelled': ERP_CANCELLED,
        },
        company_getter=lambda employee_resignation: employee_resignation.employee.employee_company_id,
    )
