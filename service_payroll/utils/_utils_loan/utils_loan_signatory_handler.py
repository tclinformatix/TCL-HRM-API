import logging

from django.db import transaction
from django.utils import timezone

from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import (
    ERP_CANCELLED, ERP_COMPLETED, ERP_DISBURSED, register_status_sync,
)

logger = logging.getLogger(__name__)

TASK_TYPE = 'employee_loan'


class EmployeeLoanSignatoryHandler(SignatoryTaskHandler):

    #: A loan ERP may approve: awaiting a decision, or rejected at a layer and re-decided.
    APPROVABLE_STATUSES = ('PENDING', 'REJECTED')
    #: A loan ERP may reject: awaiting a decision, or approved but not yet paid out.
    REJECTABLE_STATUSES = ('PENDING', 'APPROVED')
    #: Money has left, or the loan is finished. Neither decision may touch it. The guards
    #: used to be a single ``== 'APPROVED'`` / ``== 'REJECTED'`` check, so a late approval
    #: regressed a DISBURSED loan to APPROVED and a late rejection relabelled a loan being
    #: recovered from payroll as REJECTED while its installments kept being deducted.
    MONEY_MOVED_STATUSES = ('DISBURSED', 'ACTIVE', 'COMPLETED')

    def _get_employee_loan(self, hrm_object_id, lock=False):
        from ...models import EmployeeLoan
        queryset = EmployeeLoan.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        employee_loan = self._get_employee_loan(hrm_object_id)
        if not employee_loan:
            return
        if employee_loan.status == 'REJECTED':
            # A fresh round after a rejection: the loan is back in front of approvers.
            employee_loan.status = 'PENDING'
            employee_loan.save(update_fields=['status'])

        link = notification_service.generate_link(
            f'loan/loan-management/{employee_loan.pk}?company_id={employee_loan.employee.employee_company.pk}'
        )
        for approver in pending_approvers:
            def send(approver=approver):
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
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_loan = self._get_employee_loan(hrm_object_id, lock=True)
            if not employee_loan:
                return
            if employee_loan.status not in self.APPROVABLE_STATUSES:
                if employee_loan.status != 'APPROVED':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', employee_loan.status)
                return

            employee_loan.status = 'APPROVED'
            employee_loan.approved_at = timezone.now()
            employee_loan.approved_by = self.actor_employee(payload)
            employee_loan.save(update_fields=['status', 'approved_at', 'approved_by'])

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved',
                           lambda: self._notify_decision(employee_loan, approved=True))

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_loan = self._get_employee_loan(hrm_object_id, lock=True)
            if not employee_loan:
                return
            if employee_loan.status in self.MONEY_MOVED_STATUSES:
                self.refuse(TASK_TYPE, hrm_object_id, 'rejection', employee_loan.status,
                            "The loan has been paid out; reverse the disbursement first.")
                return
            if employee_loan.status not in self.REJECTABLE_STATUSES:
                # Already REJECTED, or DRAFT/CANCELLED — nothing to decide.
                return

            update_fields = ['status']
            if employee_loan.status == 'APPROVED':
                # Rejected after approval, before any money moved: the approval no longer
                # stands, so neither should the record of who gave it.
                employee_loan.approved_at = None
                employee_loan.approved_by = None
                update_fields += ['approved_at', 'approved_by']
            employee_loan.status = 'REJECTED'
            employee_loan.save(update_fields=update_fields)

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected',
                           lambda: self._notify_decision(employee_loan, approved=False))

    @staticmethod
    def _notify_decision(employee_loan, approved):
        employee = employee_loan.employee
        company = employee.employee_company
        word = 'Approved' if approved else 'Rejected'

        link = notification_service.generate_link(
            f'employees/employee-loan-request/{employee_loan.pk}?company_id={company.pk}'
        )
        if approved:
            description = f"Your loan request of amount {employee_loan.loan_amount} has been approved."
            title = "Loan Request Approved"
        else:
            description = (
                f"Loan Request for employee, {employee.employee_full_name()}"
                f"({employee.employee_id}) has been rejected."
            )
            title = "Loan Rejected"
        notification = notification_service.create_notification(
            title=title, description=description, link=link, company=company,
        )
        notification_service.send_to_user(notification, employee.employee_id)

        if employee_loan.created_by_id and employee_loan.created_by_id != employee.pk:
            link = notification_service.generate_link(
                f'loan/loan-management/{employee_loan.pk}?company={company.pk}'
            )
            notification = notification_service.create_notification(
                title=f"Loan Request {word}",
                description=(
                    f"Loan Request of Amount {employee_loan.loan_amount} has been {word} for "
                    f"the Employee: {employee.employee_full_name()}({employee.employee_id})."
                ),
                link=link,
                company=company,
            )
            notification_service.send_to_user(notification, employee_loan.created_by.employee_id)


def register():
    from ...models import EmployeeLoan

    register_task_handler(TASK_TYPE, EmployeeLoanSignatoryHandler())
    register_status_sync(
        TASK_TYPE, EmployeeLoan,
        {
            'DRAFT': 'draft',
            'PENDING': 'pending',
            'APPROVED': 'approved',
            'REJECTED': 'rejected',
            'DISBURSED': ERP_DISBURSED,
            'ACTIVE': ERP_DISBURSED,
            'COMPLETED': ERP_COMPLETED,
            'CANCELLED': ERP_CANCELLED,
        },
        company_getter=lambda loan: loan.employee.employee_company_id,
    )
