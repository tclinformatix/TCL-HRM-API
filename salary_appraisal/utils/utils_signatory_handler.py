import logging

from django.db import transaction
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, register_status_sync

from .utils_notifications import notify_hr_of_request
from .utils_schedule import apply_on, cancel, increment_task_name

logger = logging.getLogger(__name__)

TASK_TYPE = 'salary_increment_request'

MANAGEMENT_LINK = 'salary-appraisal/employee-salary-increment-management/{pk}?company={company_id}'
EMPLOYEE_LINK = 'salary-appraisal/employee-salary-increment-request/{pk}?company={company_id}'


def schedule_increment(salary_increment_request):
    """Apply an approved increment on its effective date (today or earlier: straight away)."""
    from ..tasks import apply_salary_increment
    return apply_on(
        apply_salary_increment,
        increment_task_name(salary_increment_request),
        salary_increment_request.pk,
        salary_increment_request.effective_from,
        f'Apply salary increment for employee {salary_increment_request.employee.employee_id} '
        f'on {salary_increment_request.effective_from}',
    )


class SalaryIncrementRequestSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('pending', 'rejected')

    def _get_request(self, hrm_object_id, lock=False):
        from ..models import SalaryIncrementRequest
        queryset = SalaryIncrementRequest.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    @staticmethod
    def _link(template, salary_increment_request):
        return notification_service.generate_link(template.format(
            pk=salary_increment_request.pk,
            company_id=salary_increment_request.employee.employee_company_id,
        ))

    def _notify_employee(self, salary_increment_request, title, description, label):
        def send():
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=self._link(EMPLOYEE_LINK, salary_increment_request),
                company=salary_increment_request.employee.employee_company,
            )
            notification_service.send_to_user(notification, salary_increment_request.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{salary_increment_request.pk} {label}', send)

    def rejection_refusal(self, hrm_object_id):
        record = self._get_request(hrm_object_id)
        if record and record.is_applied:
            return "This salary increment has already been applied to the employee. Cannot reject now."
        return None

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        salary_increment_request = self._get_request(hrm_object_id)
        if not salary_increment_request:
            return
        # A chain reset after a rejection puts the request back in front of the signatories.
        if salary_increment_request.status == 'rejected':
            salary_increment_request.status = 'pending'
            salary_increment_request.save(update_fields=['status'])

        employee = salary_increment_request.employee
        link = self._link(MANAGEMENT_LINK, salary_increment_request)
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"Salary Increment Approval Required for {employee.employee_full_name()}({employee.employee_id})",
                    link=link,
                    description=(
                        f"Employee {employee.employee_full_name()}({employee.employee_id}) has a salary increment "
                        f"request of {salary_increment_request.increment_percentage}%."
                    ),
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            salary_increment_request = self._get_request(hrm_object_id, lock=True)
            if not salary_increment_request:
                return None
            if salary_increment_request.status not in self.APPROVABLE_STATUSES:
                if salary_increment_request.status != 'approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', salary_increment_request.status)
                return None

            salary_increment_request.status = 'approved'
            salary_increment_request.save(update_fields=['status'])
            outcome = schedule_increment(salary_increment_request)

        when = (
            'is being applied now' if outcome == 'applied'
            else f'will be applied on {salary_increment_request.effective_from}'
        )
        self._notify_employee(
            salary_increment_request,
            "Salary Increment Approved",
            f"Your salary increment of {salary_increment_request.increment_percentage}% has been approved and {when}.",
            'approved',
        )
        notify_hr_of_request(salary_increment_request, 'approved', actor=(payload or {}).get('actor'))

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            salary_increment_request = self._get_request(hrm_object_id, lock=True)
            if not salary_increment_request:
                return
            if salary_increment_request.status == 'approved' and salary_increment_request.is_applied:
                self.refuse(
                    TASK_TYPE, hrm_object_id, 'rejection', 'approved and applied',
                    'The increment is already on the employee; reverse it with a salary appraisal instead.',
                )
                return
            if salary_increment_request.status not in ('pending', 'approved'):
                return

            # Approved but not yet in effect: drop the scheduled application.
            cancel(increment_task_name(salary_increment_request))
            salary_increment_request.status = 'rejected'
            salary_increment_request.save(update_fields=['status'])

        self._notify_employee(
            salary_increment_request,
            "Salary Increment Rejected",
            "Your salary increment request has been rejected.",
            'rejected',
        )
        notify_hr_of_request(salary_increment_request, 'rejected', actor=(payload or {}).get('actor'))


def register():
    from ..models import SalaryIncrementRequest

    register_task_handler(TASK_TYPE, SalaryIncrementRequestSignatoryHandler())
    # An HR cancellation of a pending request closes ERP's chain, so no signatory can act on it.
    register_status_sync(
        TASK_TYPE, SalaryIncrementRequest,
        {
            'draft': 'draft',
            'pending': 'pending',
            'approved': 'approved',
            'rejected': 'rejected',
            'cancelled': ERP_CANCELLED,
        },
        company_getter=lambda salary_increment_request: salary_increment_request.employee.employee_company_id,
    )
