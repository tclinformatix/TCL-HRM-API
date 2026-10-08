import json
import logging
from datetime import datetime, time
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import ClockedSchedule, PeriodicTask
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, register_status_sync

logger = logging.getLogger(__name__)

TASK_TYPE = 'employee_working_location_transfer'

# The transfer takes effect at this local time on its transfer date.
TRANSFER_APPLY_TIME = time(hour=1, minute=0)

class EmployeeWorkingLocationTransferSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('Pending', 'Rejected')
    REJECTABLE_STATUSES = ('Pending', 'Approved')

    def _get_transfer_request(self, hrm_object_id, lock=False):
        from ...models import EmployeeWorkingLocationTransferRequest
        queryset = EmployeeWorkingLocationTransferRequest.objects.select_related(
            'employee', 'employee__employee_company', 'current_location', 'transferred_location', 'initiated_by'
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    @staticmethod
    def _management_link(transfer_request):
        return notification_service.generate_link(
            f''
        )

    @staticmethod
    def _request_link(transfer_request):
        return notification_service.generate_link(
            f''
        )

    def _notify_requester(self, transfer_request, title, description, label):
        """The employee always hears the outcome; HR who filed it on their behalf does too."""
        def send():
            employee = transfer_request.employee
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=self._request_link(transfer_request),
                company=employee.employee_company,
            )
            notification_service.send_to_user(notification, employee.employee_id)
            initiator = transfer_request.initiated_by
            if initiator and initiator.pk != employee.pk:
                notification = notification_service.create_notification(
                    title=title,
                    description=description,
                    link=self._management_link(transfer_request),
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, initiator.employee_id)
        self.notify_safely(label, send)

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        transfer_request = self._get_transfer_request(hrm_object_id)
        if not transfer_request:
            return
        if transfer_request.status == 'Rejected':
            transfer_request.status = 'Pending'
            transfer_request.save(update_fields=['status'])

        employee = transfer_request.employee
        link = self._management_link(transfer_request)
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"Approval Required for Working Location Transfer Request for Employee {employee.employee_full_name()}({employee.employee_id})",
                    link=link,
                    description=(
                        f"Employee, {employee.employee_full_name()}({employee.employee_id}), has a working location "
                        f"transfer request from {transfer_request.current_location.name} to "
                        f"{transfer_request.transferred_location.name} effective {transfer_request.transfer_date}."
                    ),
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            transfer_request = self._get_transfer_request(hrm_object_id, lock=True)
            if not transfer_request:
                return None
            if transfer_request.status not in self.APPROVABLE_STATUSES:
                if transfer_request.status != 'Approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', transfer_request.status)
                return None

            transfer_request.status = 'Approved'
            transfer_request.save(update_fields=['status'])
            self.schedule_transfer(transfer_request)

        self._notify_requester(
            transfer_request,
            title="Working Location Transfer Request Approved",
            description=(
                f"Working location transfer request for {transfer_request.employee.employee_full_name()}"
                f"({transfer_request.employee.employee_id}) to {transfer_request.transferred_location.name} "
                f"has been approved. It takes effect on {transfer_request.transfer_date}."
            ),
            label=f'{TASK_TYPE}:{hrm_object_id} approved',
        )

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            transfer_request = self._get_transfer_request(hrm_object_id, lock=True)
            if not transfer_request or transfer_request.status not in self.REJECTABLE_STATUSES:
                return

            if transfer_request.status == 'Approved':
                self.revert_transfer(transfer_request)

            transfer_request.status = 'Rejected'
            transfer_request.save(update_fields=['status'])

        self._notify_requester(
            transfer_request,
            title="Working Location Transfer Request Rejected",
            description=(
                f"Working location transfer request for {transfer_request.employee.employee_full_name()}"
                f"({transfer_request.employee.employee_id}) to {transfer_request.transferred_location.name} "
                f"has been rejected."
            ),
            label=f'{TASK_TYPE}:{hrm_object_id} rejected',
        )

    @staticmethod
    def _transfer_task_name(transfer_request):
        return f"PK:{transfer_request.pk}-{transfer_request.employee.employee_id}: Employee Working Location Transfer"

    def schedule_transfer(self, transfer_request):
        """
        Apply the transfer on its transfer date, or straight after this commit when that
        date has already come. The task re-checks the status, so a rejection landing
        before it runs cancels it.
        """
        from ...tasks import apply_employee_working_location_transfer

        if transfer_request.transfer_date <= timezone.localdate():
            transfer_request_id = str(transfer_request.pk)
            transaction.on_commit(lambda: apply_employee_working_location_transfer.delay(transfer_request_id))
            return

        run_at = timezone.make_aware(datetime.combine(transfer_request.transfer_date, TRANSFER_APPLY_TIME))
        clocked, _ = ClockedSchedule.objects.get_or_create(clocked_time=run_at)
        PeriodicTask.objects.update_or_create(
            name=self._transfer_task_name(transfer_request),
            defaults={
                'task': 'employee.tasks.apply_employee_working_location_transfer',
                'clocked': clocked,
                'args': json.dumps([str(transfer_request.pk)]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,
                'description': f'Update Employee Working Location: {transfer_request}',
            }
        )

    @transaction.atomic
    def revert_transfer(self, transfer_request):
        from ...models import EmployeeBasicInformation

        PeriodicTask.objects.filter(name=self._transfer_task_name(transfer_request)).delete()
        if not transfer_request.transfer_applied:
            return

        employee = EmployeeBasicInformation.objects.select_for_update().get(pk=transfer_request.employee_id)
        # Only undo our own move: if the employee has been moved again since, leave them there.
        if employee.employee_working_location_id == transfer_request.transferred_location_id:
            employee.employee_working_location_id = transfer_request.current_location_id
            employee.save(update_fields=['employee_working_location'])
        else:
            logger.warning(
                "Reverting %s:%s — employee %s is no longer at the transferred location, working location left unchanged.",
                TASK_TYPE, transfer_request.pk, employee.employee_id,
            )
        transfer_request.transfer_applied = False
        transfer_request.save(update_fields=['transfer_applied'])


def register():
    from ...models import EmployeeWorkingLocationTransferRequest

    register_task_handler(TASK_TYPE, EmployeeWorkingLocationTransferSignatoryHandler())
    # A cancellation closes ERP's chain, so no signatory can act on it afterwards.
    register_status_sync(
        TASK_TYPE, EmployeeWorkingLocationTransferRequest,
        {
            'Draft': 'draft',
            'Pending': 'pending',
            'Approved': 'approved',
            'Rejected': 'rejected',
            'Cancelled': ERP_CANCELLED,
        },
        company_getter=lambda transfer_request: transfer_request.employee.employee_company_id,
    )
