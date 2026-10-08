import json
import logging
from django.db import transaction
from django.utils import timezone
from attendance.shift_resolver import resolve_window
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, register_status_sync
from django_celery_beat.models import ClockedSchedule, PeriodicTask

logger = logging.getLogger(__name__)

TASK_TYPE = 'employee_termination'

class EmployeeTerminationSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('pending', 'rejected')
    REJECTABLE_STATUSES = ('pending', 'approved')

    def _get_employee_termination(self, hrm_object_id, lock=False):
        from ...models import CompanyTermination
        queryset = CompanyTermination.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        employee_termination = self._get_employee_termination(hrm_object_id)
        if not employee_termination:
            return
        link = notification_service.generate_link(
            f'offboarding/employee-termination-management/{employee_termination.pk}?company={employee_termination.employee.employee_company_id}'
        )
        if employee_termination.status == 'rejected':
            employee_termination.status = 'pending'
            employee_termination.save(update_fields=['status'])

        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"Approval Required for Termination Request for Employee {employee_termination.employee.employee_full_name()}({employee_termination.employee.employee_id})",
                    link=link,
                    description=(
                        f"Employee, {employee_termination.employee.employee_full_name()}"
                        f"({employee_termination.employee.employee_id}), has a termination request"
                    ),
                    company=employee_termination.employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_termination = self._get_employee_termination(hrm_object_id, lock=True)
            if not employee_termination:
                return None
            if employee_termination.status not in self.APPROVABLE_STATUSES:
                if employee_termination.status != 'approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', employee_termination.status)
                return None

            employee_termination.status = 'approved'
            employee_termination.save(update_fields=['status'])
            self.update_employee_status(employee_termination)

        def send():
            link = notification_service.generate_link(
                f'offboarding/employee-termination-management/{employee_termination.pk}?company={employee_termination.employee.employee_company_id}'
            )
            notification = notification_service.create_notification(
                title="Termination Request Approved",
                description=f"Termination Request for Employee {employee_termination.employee.employee_full_name()}({employee_termination.employee.employee_id}) has been approved.",
                link=link,
                company=employee_termination.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_termination.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved', send)

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_termination = self._get_employee_termination(hrm_object_id, lock=True)
            if not employee_termination or employee_termination.status not in self.REJECTABLE_STATUSES:
                return

            if employee_termination.status == 'approved':
                self.revert_employee_termination(employee_termination,payload)

            employee_termination.status = 'rejected'
            employee_termination.save(update_fields=['status'])

        def send():
            link = notification_service.generate_link(
                f'offboarding/employee-termination-management/{employee_termination.pk}?company={employee_termination.employee.employee_company_id}'
            )
            notification = notification_service.create_notification(
                title="Termination Request Rejected",
                description=f"Termination Request for Employee {employee_termination.employee.employee_full_name()}({employee_termination.employee.employee_id}) has been rejected.",
                link=link,
                company=employee_termination.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_termination.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected', send)

    @transaction.atomic
    def revert_employee_termination(self, employee_termination, payload=None):
        from ...models import EmployeeBasicInformation, EmployeeStatusChangeAudit

        PeriodicTask.objects.filter(name=self._termination_task_name(employee_termination)).delete()

        employee = EmployeeBasicInformation.objects.select_for_update().get(pk=employee_termination.employee_id)
        if employee.employee_status == 'Terminated':
            old_status_date = employee.employee_termination_date
            employee.employee_status = 'Active'
            employee.employee_termination_date = None
            employee.save(update_fields=['employee_status', 'employee_termination_date'])

            actor_employee = self.actor_employee(payload)
            actor_id = (payload or {}).get('actor')
            EmployeeStatusChangeAudit.objects.create(
                employee=employee,
                old_status='Terminated',
                new_status='Active',
                old_status_date=old_status_date,
                new_status_date=None,
                changed_by=getattr(actor_employee, 'user_account', None) if actor_employee else None,
                changed_by_employee=actor_employee,
                changed_by_name=(
                    actor_employee.employee_full_name() if actor_employee else str(actor_id or 'System')
                ),
            )
    

    def update_employee_status(self, employee_termination):
        last_working_day = employee_termination.last_working_day or timezone.localdate()
        run_at = resolve_window(employee_termination.employee, last_working_day).end_dt

        clocked, _ = ClockedSchedule.objects.get_or_create(clocked_time=run_at)
        PeriodicTask.objects.update_or_create(
            name=self._termination_task_name(employee_termination),
            defaults={
                'task': 'employee.tasks.apply_employee_termination',
                'clocked': clocked,
                'args': json.dumps([str(employee_termination.pk)]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,
                'description': f'Update Employee Status to Terminated: {employee_termination}',
            }
        )

    @staticmethod
    def _termination_task_name(employee_termination):
        return f"PK:{employee_termination.pk}-{employee_termination.employee.employee_id}: Employee Termination"


def register():
    from ...models import CompanyTermination

    register_task_handler(TASK_TYPE, EmployeeTerminationSignatoryHandler())
    # A cancellation closes ERP's chain, so no signatory can act on it afterwards.
    register_status_sync(
        TASK_TYPE, CompanyTermination,
        {
            'draft': 'draft',
            'pending': 'pending',
            'approved': 'approved',
            'rejected': 'rejected',
            'cancelled': ERP_CANCELLED,
        },
        company_getter=lambda employee_termination: employee_termination.employee.employee_company_id,
    )
