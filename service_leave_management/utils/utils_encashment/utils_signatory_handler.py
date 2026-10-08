import logging
from decimal import Decimal
from django.db import transaction
from django.utils import timezone
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, register_status_sync
from .utils_encashment_calculations import get_earned_leave_balance, get_earned_leave_policy, salary_per_day_for

logger = logging.getLogger(__name__)

TASK_TYPE = 'leave_encashment'


class LeaveEncashmentSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('Pending', 'Rejected')
    REJECTABLE_STATUSES = ('Pending', 'Approved')

    def _get_encashment_request(self, hrm_object_id, lock=False):
        from ...models import EncashmentRequest
        queryset = EncashmentRequest.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        encashment_request = self._get_encashment_request(hrm_object_id)
        if not encashment_request:
            return
        if encashment_request.status == 'Rejected':
            encashment_request.status = 'Pending'
            encashment_request.save(update_fields=['status'])

        employee = encashment_request.employee
        link = notification_service.generate_link(
            f'leave-management/employee-encashment/{encashment_request.pk}?company={employee.employee_company_id}'
        )
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title="Encashment Approval Required",
                    link=link,
                    description=(
                        f"Employee, {employee.employee_full_name()}({employee.employee_id}), has an "
                        f"encashment request for {encashment_request.number_of_days_requested} days."
                    ),
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            # Locked, so a retried delivery waits for this one and then sees 'Approved',
            # instead of both deducting the days from the earned leave balance.
            encashment_request = self._get_encashment_request(hrm_object_id, lock=True)
            if not encashment_request:
                return None
            if encashment_request.status not in self.APPROVABLE_STATUSES:
                if encashment_request.status != 'Approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', encashment_request.status)
                return None

            leave_balance = self._get_earned_leave_balance(encashment_request)
            if leave_balance is None:
                self.refuse(TASK_TYPE, hrm_object_id, 'approval', encashment_request.status,
                            "The employee has no earned leave balance for this year to encash from.")
                return None

            # Re-checked now: days may have been taken since the request was raised.
            if leave_balance.get_available_balance() < encashment_request.number_of_days_requested:
                self.refuse(TASK_TYPE, hrm_object_id, 'approval', encashment_request.status,
                            f"The earned leave balance is now {leave_balance.get_available_balance()} days, "
                            f"less than the {encashment_request.number_of_days_requested} requested.")
                return None

            leave_balance.leave_balance -= encashment_request.number_of_days_requested
            leave_balance.save(update_fields=['leave_balance'])

            salary_per_day = self._salary_per_day(encashment_request.employee)
            encashment_request.status = 'Approved'
            encashment_request.total_amount_encashed = salary_per_day * encashment_request.number_of_days_requested
            encashment_request.save(update_fields=['status', 'total_amount_encashed'])

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved',
                           lambda: self._notify_decision(encashment_request, approved=True))

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            encashment_request = self._get_encashment_request(hrm_object_id, lock=True)
            if not encashment_request or encashment_request.status not in self.REJECTABLE_STATUSES:
                return

            update_fields = ['status']
            if encashment_request.status == 'Approved':
                self.revert_earned_leave_balance(encashment_request)
                encashment_request.total_amount_encashed = Decimal('0')
                update_fields.append('total_amount_encashed')

            encashment_request.status = 'Rejected'
            encashment_request.save(update_fields=update_fields)

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected',
                           lambda: self._notify_decision(encashment_request, approved=False))

    def revert_earned_leave_balance(self, encashment_request):
        """
        Gives back the days on_approved deducted, when an already-approved encashment is
        rejected afterwards (a signatory can reverse a prior approval).
        """
        leave_balance = self._get_earned_leave_balance(encashment_request)
        if leave_balance is None:
            logger.warning(
                "No earned leave balance found for %s; %s days of rejected encashment %s were not restored.",
                encashment_request.employee.employee_id,
                encashment_request.number_of_days_requested, encashment_request.pk,
            )
            return
        leave_balance.leave_balance += encashment_request.number_of_days_requested
        leave_balance.save(update_fields=['leave_balance'])

    @staticmethod
    def _get_earned_leave_balance(encashment_request):
        employee = encashment_request.employee
        policy = get_earned_leave_policy(employee)
        return get_earned_leave_balance(
            employee, policy, encashment_request.balance_year or encashment_request.created_at.year, lock=True,
        )

    @staticmethod
    def _salary_per_day(employee):
        """
        An employee with no salary structure or payroll settings encashes at 0 with a warning,
        rather than failing the approval ERP has already recorded.
        """
        rate = salary_per_day_for(employee)
        if rate is None:
            logger.warning(
                "Cannot price encashment for %s: missing salary structure or payroll settings; amount recorded as 0.",
                employee.employee_id,
            )
            return Decimal('0')
        return rate

    @staticmethod
    def _notify_decision(encashment_request, approved):
        employee = encashment_request.employee
        word = 'approved' if approved else 'rejected'
        link = notification_service.generate_link(
            f'leave-management/my-encashment-requests/{encashment_request.pk}'
        )
        notification = notification_service.create_notification(
            title=f"Encashment request {word}",
            description=f"Your encashment request for {encashment_request.number_of_days_requested} days got {word}.",
            link=link,
            company=employee.employee_company,
        )
        notification_service.send_to_user(notification, employee.employee_id)


def register():
    from ...models import EncashmentRequest

    register_task_handler(TASK_TYPE, LeaveEncashmentSignatoryHandler())
    # A cancellation closes ERP's chain, so no signatory can act on it afterwards.
    register_status_sync(
        TASK_TYPE, EncashmentRequest,
        {
            'Draft': 'draft',
            'Pending': 'pending',
            'Approved': 'approved',
            'Rejected': 'rejected',
            'Cancelled': ERP_CANCELLED,
        },
        company_getter=lambda encashment_request: encashment_request.employee.employee_company_id,
    )
