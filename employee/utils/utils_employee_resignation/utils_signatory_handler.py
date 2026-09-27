import json
import logging
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import ClockedSchedule, PeriodicTask
from attendance.shift_resolver import resolve_window
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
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
        link = notification_service.generate_link(f'')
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
                f''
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
                self.revert_employee_resignation(employee_resignation)

            employee_resignation.status = 'rejected'
            employee_resignation.save(update_fields=['status'])

        def send():
            link = notification_service.generate_link(
                f''
            )
            notification = notification_service.create_notification(
                title="Resingation Request Rejected",
                description=f"Your resignation request has been rejected.",
                link=link,
                company=employee_resignation.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_resignation.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected', send)

    @staticmethod
    def _resignation_task_name(employee_resignation):
        return f"PK:{employee_resignation.pk}-{employee_resignation.employee.employee_id}: Employee Resignation"

    def revert_employee_resignation(self, employee_resignation):
        PeriodicTask.objects.filter(name=self._resignation_task_name(employee_resignation)).delete()

        employee = employee_resignation.employee
        if employee.employee_status == 'Resigned':
            employee.employee_status = 'Active'
            employee.employee_resigned_date = None
            employee.save(update_fields=['employee_status', 'employee_resigned_date'])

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
    register_task_handler(TASK_TYPE, EmployeeResignationSignatoryHandler())
