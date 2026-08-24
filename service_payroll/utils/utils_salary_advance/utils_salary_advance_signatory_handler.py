"""
Handler ERP's signatory-callback dispatches to for task_type='salary_advance'.

This is where the effects of an ERP-driven approval decision land back in
HRM: updating the real SalaryAdvance record and notifying people — exactly
the "post-approval logic + notifications live in HRM" split agreed for the
bridge (ERP only knows the approval chain; HRM owns the business record).
"""

import logging
from django.utils import timezone
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from employee.models import EmployeeBasicInformation

logger = logging.getLogger(__name__)


class SalaryAdvanceSignatoryHandler(SignatoryTaskHandler):

    def _get_salary_advance(self, hrm_object_id):
        from ...models import SalaryAdvance
        return SalaryAdvance.objects.select_related('employee', 'employee__employee_company').filter(
            id=hrm_object_id
        ).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        """
        ERP is the only place approval state lives now — no local mirror
        rows to read who's pending, so this is sourced entirely from ERP's
        own webhook payload.
        """
        salary_advance = self._get_salary_advance(hrm_object_id)
        if not salary_advance:
            return
        link = notification_service.generate_link(
            f'salary/salary-advance-management/{salary_advance.pk}?company_id={salary_advance.employee.employee_company.pk}'
        )
        if salary_advance.status == 'REJECTED':
            salary_advance.status = 'PENDING'
            salary_advance.save(update_fields=['status'])

        for approver in pending_approvers:
            notification = notification_service.create_notification(
                title="Approval Required for Salary Advance Request",
                link=link,
                description=(
                    f"Employee, {salary_advance.employee.employee_full_name()}"
                    f"({salary_advance.employee.employee_id}), has a salary advance "
                    f"request of amount: {salary_advance.advance_amount}"
                ),
                company=salary_advance.employee.employee_company,
            )
            notification_service.send_to_user(notification, approver.get('employee_id'))

    def on_approved(self, hrm_object_id, payload):
        salary_advance = self._get_salary_advance(hrm_object_id)
        if not salary_advance or salary_advance.status == 'APPROVED':
            return

        salary_advance.status = 'APPROVED'
        salary_advance.save(update_fields=['status'])
        salary_advance.approved_at = timezone.now()
        salary_advance.approved_by = EmployeeBasicInformation.objects.get(employee_id=payload.get('actor'))
        salary_advance.save(update_fields=['status','approved_at','approved_by'])

        link = notification_service.generate_link(
            f'employees/employee-salary-advance-request/{salary_advance.pk}?company={salary_advance.employee.employee_company.pk}'
        )
        notification = notification_service.create_notification(
            title="Salary Advance Approved",
            description=f"Your salary advance of amount {salary_advance.advance_amount} has been approved.",
            link=link,
            company=salary_advance.employee.employee_company,
        )
        notification_service.send_to_user(notification, salary_advance.employee.employee_id)

        if salary_advance.created_by != salary_advance.employee:
            link = notification_service.generate_link(
                f'salary/salary-advance-management/{salary_advance.pk}?company={salary_advance.employee.employee_company.pk}'
            )
            notification = notification_service.create_notification(
                title="Salary Advance Approved",
                description=f"Salary Advance of Amount {salary_advance.advance_amount} has been Approved for the Employee: {salary_advance.employee.employee_full_name()}({salary_advance.employee.employee_id}).",
                link=link,
                company=salary_advance.employee.employee_company,
            )
            notification_service.send_to_user(notification, salary_advance.created_by.employee_id)

    def on_rejected(self, hrm_object_id, payload):
        from ...models import SalaryAdvance
        salary_advance = self._get_salary_advance(hrm_object_id)
        if not salary_advance or salary_advance.status == 'REJECTED':
            return

        salary_advance.status = 'REJECTED'
        salary_advance.save(update_fields=['status'])

        link = notification_service.generate_link(
            f'employees/employee-salary-advance-request/{salary_advance.pk}?company={salary_advance.employee.employee_company.pk}'
        )
        notification = notification_service.create_notification(
            title="Salary Advance Rejected",
            description=(
                f"Salary Advance for employee, {salary_advance.employee.employee_full_name()}"
                f"({salary_advance.employee.employee_id}) has been rejected."
            ),
            link=link,
            company=salary_advance.employee.employee_company,
        )
        notification_service.send_to_user(notification, salary_advance.employee.employee_id)
        if salary_advance.created_by != salary_advance.employee:
            link = notification_service.generate_link(
                f'salary/salary-advance-management/{salary_advance.pk}?company={salary_advance.employee.employee_company.pk}'
            )
            notification = notification_service.create_notification(
                title="Salary Advance Rejected",
                description=f"Salary Advance of Amount {salary_advance.advance_amount} has been Rejected for the Employee: {salary_advance.employee.employee_full_name()}({salary_advance.employee.employee_id}).",
                link=link,
                company=salary_advance.employee.employee_company,
            )
            notification_service.send_to_user(notification, salary_advance.created_by.employee_id)


def register():
    register_task_handler('salary_advance', SalaryAdvanceSignatoryHandler())
