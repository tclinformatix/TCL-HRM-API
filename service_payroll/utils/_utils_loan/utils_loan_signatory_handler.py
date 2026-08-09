import logging
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from employee.models import EmployeeBasicInformation
from django.utils import timezone
logger = logging.getLogger(__name__)


class EmployeeLoanSignatoryHandler(SignatoryTaskHandler):

    def _get_employee_loan(self, hrm_object_id):
        from ...models import EmployeeLoan
        return EmployeeLoan.objects.select_related('employee', 'employee__employee_company').filter(
            pk=hrm_object_id
        ).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        employee_loan = self._get_employee_loan(hrm_object_id)
        if not employee_loan:
            return
        link = notification_service.generate_link(
            f'loan/loan-management/{employee_loan.pk}?company_id={employee_loan.employee.employee_company.pk}'
        )
        if employee_loan.status == 'REJECTED':
            employee_loan.status = 'PENDING'
            employee_loan.save(update_fields=['status'])
            
        for approver in pending_approvers:
            notification = notification_service.create_notification(
                title="Approval Required for Loan Request",
                link=link,
                description=(
                    f"Employee, {employee_loan.employee.employee_full_name()}"
                    f"({employee_loan.employee.employee_id}), has a Loan "
                    f"request of amount: {employee_loan.loan_amount}"
                ),
                company=employee_loan.employee.employee_company,
            )
            notification_service.send_to_user(notification, approver.get('employee_id'))

    def on_approved(self, hrm_object_id, payload):
        employee_loan = self._get_employee_loan(hrm_object_id)
        if not employee_loan or employee_loan.status == 'APPROVED':
            return

        employee_loan.status = 'APPROVED'
        employee_loan.approved_at = timezone.now()
        employee_loan.approved_by = EmployeeBasicInformation.objects.get(employee_id=payload.get('actor'))
        employee_loan.save(update_fields=['status','approved_at','approved_by'])

        link = notification_service.generate_link(
            f'employees/employee-loan-request/{employee_loan.pk}?company_id={employee_loan.employee.employee_company.pk}'
        )
        notification = notification_service.create_notification(
            title="Loan Request Approved",
            description=f"Your loan request of amount {employee_loan.loan_amount} has been approved.",
            link=link,
            company=employee_loan.employee.employee_company,
        )
        notification_service.send_to_user(notification, employee_loan.employee.employee_id)

        if employee_loan.created_by != employee_loan.employee:
            link = notification_service.generate_link(
                f'loan/loan-management/{employee_loan.pk}?company={employee_loan.employee.employee_company.pk}'
            )
            notification = notification_service.create_notification(
                title="Loan Request Approved",
                description=f"Loan Request of Amount {employee_loan.loan_amount} has been Approved for the Employee: {employee_loan.employee.employee_full_name()}({employee_loan.employee.employee_id}).",
                link=link,
                company=employee_loan.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_loan.created_by.employee_id)

    def on_rejected(self, hrm_object_id, payload):
        employee_loan = self._get_employee_loan(hrm_object_id)
        if not employee_loan or employee_loan.status == 'REJECTED':
            return

        employee_loan.status = 'REJECTED'
        employee_loan.save(update_fields=['status'])

        link = notification_service.generate_link(
            f'employees/employee-loan-request/{employee_loan.pk}?company_id={employee_loan.employee.employee_company.pk}'
        )
        notification = notification_service.create_notification(
            title="Loan Rejected",
            description=(
                f"Loan Request for employee, {employee_loan.employee.employee_full_name()}"
                f"({employee_loan.employee.employee_id}) has been rejected."
            ),
            link=link,
            company=employee_loan.employee.employee_company,
        )
        notification_service.send_to_user(notification, employee_loan.employee.employee_id)
        if employee_loan.created_by != employee_loan.employee:
            link = notification_service.generate_link(
                f'loan/loan-management/{employee_loan.pk}?company={employee_loan.employee.employee_company.pk}'
            )
            notification = notification_service.create_notification(
                title="Loan Request Rejected",
                description=f"Loan Request of Amount {employee_loan.loan_amount} has been Rpproved for the Employee: {employee_loan.employee.employee_full_name()}({employee_loan.employee.employee_id}).",
                link=link,
                company=employee_loan.employee.employee_company,
            )
            notification_service.send_to_user(notification, employee_loan.created_by.employee_id)


def register():
    register_task_handler('employee_loan', EmployeeLoanSignatoryHandler())
