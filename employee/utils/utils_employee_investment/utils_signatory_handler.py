import logging
from django.db import transaction
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, register_status_sync

logger = logging.getLogger(__name__)

TASK_TYPE = 'employee_investment'

class EmployeeInvestmentSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('Pending', 'Rejected')
    REJECTABLE_STATUSES = ('Pending', 'Approved')

    def _get_employee_investment(self, hrm_object_id, lock=False):
        from ...models import EmployeeInvestments
        queryset = EmployeeInvestments.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    @staticmethod
    def _management_link(employee_investment):
        return notification_service.generate_link(
            f'investment/employee-investment-management/{employee_investment.pk}?company={employee_investment.employee.employee_company_id}'
        )

    @staticmethod
    def _request_link(employee_investment):
        return notification_service.generate_link(
            f'investment/my-investment-requests/{employee_investment.pk}?company={employee_investment.employee.employee_company_id}'
        )

    def _notify_employee(self, employee_investment, title, description, label):
        def send():
            employee = employee_investment.employee
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=self._request_link(employee_investment),
                company=employee.employee_company,
            )
            notification_service.send_to_user(notification, employee.employee_id)
        self.notify_safely(label, send)

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        employee_investment = self._get_employee_investment(hrm_object_id)
        if not employee_investment:
            return
        if employee_investment.declaration_status == 'Rejected':
            employee_investment.declaration_status = 'Pending'
            employee_investment.save(update_fields=['declaration_status'])

        employee = employee_investment.employee
        link = self._management_link(employee_investment)
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"Approval Required for Investment Declaration for Employee {employee.employee_full_name()}({employee.employee_id})",
                    link=link,
                    description=(
                        f"Employee, {employee.employee_full_name()}({employee.employee_id}), has declared an investment "
                        f"of type {employee_investment.get_investment_type_display()} amounting to "
                        f"{employee_investment.investment_amount} for fiscal year {employee_investment.fiscal_year}."
                    ),
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_investment = self._get_employee_investment(hrm_object_id, lock=True)
            if not employee_investment:
                return None
            if employee_investment.declaration_status not in self.APPROVABLE_STATUSES:
                if employee_investment.declaration_status != 'Approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', employee_investment.declaration_status)
                return None

            employee_investment.declaration_status = 'Approved'
            employee_investment.save(update_fields=['declaration_status'])

        self._notify_employee(
            employee_investment,
            title="Investment Declaration Approved",
            description=(
                f"Your investment declaration of type {employee_investment.get_investment_type_display()} "
                f"for fiscal year {employee_investment.fiscal_year} has been approved."
            ),
            label=f'{TASK_TYPE}:{hrm_object_id} approved',
        )

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            employee_investment = self._get_employee_investment(hrm_object_id, lock=True)
            if not employee_investment or employee_investment.declaration_status not in self.REJECTABLE_STATUSES:
                return

            employee_investment.declaration_status = 'Rejected'
            employee_investment.save(update_fields=['declaration_status'])

        self._notify_employee(
            employee_investment,
            title="Investment Declaration Rejected",
            description=(
                f"Your investment declaration of type {employee_investment.get_investment_type_display()} "
                f"for fiscal year {employee_investment.fiscal_year} has been rejected."
            ),
            label=f'{TASK_TYPE}:{hrm_object_id} rejected',
        )


def register():
    from ...models import EmployeeInvestments

    register_task_handler(TASK_TYPE, EmployeeInvestmentSignatoryHandler())
    # A cancellation closes ERP's chain, so no signatory can act on it afterwards.
    register_status_sync(
        TASK_TYPE, EmployeeInvestments,
        {
            'Draft': 'draft',
            'Pending': 'pending',
            'Approved': 'approved',
            'Rejected': 'rejected',
            'Cancelled': ERP_CANCELLED,
        },
        company_getter=lambda employee_investment: employee_investment.employee.employee_company_id,
        status_field='declaration_status',
    )
