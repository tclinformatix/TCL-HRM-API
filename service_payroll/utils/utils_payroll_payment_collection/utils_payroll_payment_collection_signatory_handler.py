import logging
from django.utils import timezone
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from employee.models import EmployeeBasicInformation

logger = logging.getLogger(__name__)


class PayrollPaymentCollectionSignatoryHandler(SignatoryTaskHandler):

    def _get_payroll_payment_collection(self, hrm_object_id):
        from ...models import PayrollPaymentCollection
        return PayrollPaymentCollection.objects.select_related('employee', 'employee__employee_company').filter(
            id=hrm_object_id
        ).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        payroll_payment_collection = self._get_payroll_payment_collection(hrm_object_id)
        if not payroll_payment_collection:
            return
        link = notification_service.generate_link(
            f''
        )
        if payroll_payment_collection.status == 'REJECTED':
            payroll_payment_collection.status = 'PENDING'
            payroll_payment_collection.save(update_fields=['status'])

        for approver in pending_approvers:
            notification = notification_service.create_notification(
                title="Approval Required for Payroll Payment Collection",
                link=link,
                description=(
                    f"Employee, {payroll_payment_collection.employee.employee_full_name()}"
                    f"({payroll_payment_collection.employee.employee_id}), has a payroll payment collection "
                    f"request of amount: {payroll_payment_collection.amount}"
                ),
                company=payroll_payment_collection.employee.employee_company,
            )
            notification_service.send_to_user(notification, approver.get('employee_id'))

    def on_approved(self, hrm_object_id, payload):
        payroll_payment_collection = self._get_payroll_payment_collection(hrm_object_id)
        if not payroll_payment_collection or payroll_payment_collection.status == 'APPROVED':
            return

        payroll_payment_collection.status = 'APPROVED'
        payroll_payment_collection.save(update_fields=['status'])
        payroll_payment_collection.approved_at = timezone.now()
        payroll_payment_collection.approved_by = EmployeeBasicInformation.objects.get(employee_id=payload.get('actor'))
        payroll_payment_collection.save(update_fields=['status','approved_at','approved_by'])

        link = notification_service.generate_link(
            f''
        )
        notification = notification_service.create_notification(
            title="Payroll Payment Collection Approved",
            description=f"Your payroll payment collection of amount {payroll_payment_collection.amount} has been approved.",
            link=link,
            company=payroll_payment_collection.employee.employee_company,
        )
        notification_service.send_to_user(notification, payroll_payment_collection.employee.employee_id)

        if payroll_payment_collection.created_by != payroll_payment_collection.employee:
            link = notification_service.generate_link(
                f''
            )
            notification = notification_service.create_notification(
                title="Payroll Payment Collection Approved",
                description=f"Payroll Payment Collection of Amount {payroll_payment_collection.amount} has been Approved for the Employee: {payroll_payment_collection.employee.employee_full_name()}({payroll_payment_collection.employee.employee_id}).",
                link=link,
                company=payroll_payment_collection.employee.employee_company,
            )
            notification_service.send_to_user(notification, payroll_payment_collection.created_by.employee_id)

    def on_rejected(self, hrm_object_id, payload):
        from ...models import PayrollPaymentCollection
        payroll_payment_collection = self._get_payroll_payment_collection(hrm_object_id)
        if not payroll_payment_collection or payroll_payment_collection.status == 'REJECTED':
            return

        payroll_payment_collection.status = 'REJECTED'
        payroll_payment_collection.save(update_fields=['status'])

        link = notification_service.generate_link(
            f''
        )
        notification = notification_service.create_notification(
            title="Payroll Payment Collection Rejected",
            description=(
                f"Payroll Payment Collection for employee, {payroll_payment_collection.employee.employee_full_name()}"
                f"({payroll_payment_collection.employee.employee_id}) has been rejected."
            ),
            link=link,
            company=payroll_payment_collection.employee.employee_company,
        )
        notification_service.send_to_user(notification, payroll_payment_collection.employee.employee_id)
        if payroll_payment_collection.created_by != payroll_payment_collection.employee:
            link = notification_service.generate_link(
                f''
            )
            notification = notification_service.create_notification(
                title="Payroll Payment Collection Rejected",
                description=f"Payroll Payment Collection of Amount {payroll_payment_collection.amount} has been Rejected for the Employee: {payroll_payment_collection.employee.employee_full_name()}({payroll_payment_collection.employee.employee_id}).",
                link=link,
                company=payroll_payment_collection.employee.employee_company,
            )
            notification_service.send_to_user(notification, payroll_payment_collection.created_by.employee_id)


def register():
    register_task_handler('payroll_payment_collection', PayrollPaymentCollectionSignatoryHandler())
