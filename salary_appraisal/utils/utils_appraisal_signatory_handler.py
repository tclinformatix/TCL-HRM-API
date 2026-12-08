"""
ERP's decisions on the appraisals HR raises. Automated appraisals never come here.

Only signatories and HR are notified: employees have no page for an appraisal.
"""
import logging

from django.db import transaction

from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler

from .utils_notifications import HR_PAGE, notify_hr_of_appraisal, page_link
from .utils_schedule import appraisal_task_name, apply_on, cancel

logger = logging.getLogger(__name__)

TASK_TYPE = 'salary_appraisal'


def schedule_appraisal(salary_appraisal):
    """Apply an approved appraisal on its effective date (today or earlier: straight away)."""
    from ..tasks import apply_salary_appraisal
    return apply_on(
        apply_salary_appraisal,
        appraisal_task_name(salary_appraisal),
        salary_appraisal.pk,
        salary_appraisal.effective_from,
        f'Apply salary appraisal for employee {salary_appraisal.employee.employee_id} '
        f'on {salary_appraisal.effective_from}',
    )


def apply_exclusion(salary_appraisal):
    """Put the employee on the yearly policy's skip list, or take them off, as HR chose."""
    from ..models import CompanySalaryAppraisalSettings
    if salary_appraisal.exclude_from_policy is None:
        return
    settings = CompanySalaryAppraisalSettings.objects.filter(company_id=salary_appraisal.company_id).first()
    if settings is None:
        return
    if salary_appraisal.exclude_from_policy:
        settings.skip_employees.add(salary_appraisal.employee)
    else:
        settings.skip_employees.remove(salary_appraisal.employee)


class SalaryAppraisalSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('pending', 'rejected')
    REJECTABLE_STATUSES = ('pending', 'approved')

    def _get_appraisal(self, hrm_object_id, lock=False):
        from ..models import SalaryAppraisal
        queryset = SalaryAppraisal.objects.select_related('employee', 'employee__employee_company').filter(auto_created=False)
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    @staticmethod
    def _set_status(salary_appraisal, status):
        salary_appraisal.approval_status = status
        salary_appraisal.save(update_fields=['approval_status', 'updated_at'])

    def rejection_refusal(self, hrm_object_id):
        record = self._get_appraisal(hrm_object_id)
        if record and record.is_applied:
            return "This salary appraisal has already been applied to the employee. Cannot reject now."
        return None

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        salary_appraisal = self._get_appraisal(hrm_object_id)
        if not salary_appraisal:
            return
        # A chain reset after a rejection puts the appraisal back in front of the signatories.
        if salary_appraisal.approval_status == 'rejected':
            self._set_status(salary_appraisal, 'pending')

        employee = salary_appraisal.employee
        name = f"{employee.employee_full_name()}({employee.employee_id})"
        action = salary_appraisal.get_action_type_display()
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"{action} Approval Required for {name}",
                    link=page_link(HR_PAGE, employee.employee_company_id, salary_appraisal.pk),
                    description=f"A {action.lower()} for employee {name} is waiting for your approval.",
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            salary_appraisal = self._get_appraisal(hrm_object_id, lock=True)
            if not salary_appraisal:
                return
            if salary_appraisal.approval_status not in self.APPROVABLE_STATUSES:
                if salary_appraisal.approval_status != 'approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', salary_appraisal.approval_status)
                return

            self._set_status(salary_appraisal, 'approved')
            apply_exclusion(salary_appraisal)
            schedule_appraisal(salary_appraisal)

        notify_hr_of_appraisal(salary_appraisal, 'approved', actor=(payload or {}).get('actor'))

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            salary_appraisal = self._get_appraisal(hrm_object_id, lock=True)
            if not salary_appraisal:
                return
            if salary_appraisal.is_applied:
                self.refuse(
                    TASK_TYPE, hrm_object_id, 'rejection', 'approved and applied',
                    'The change is already on the employee; reverse it with another appraisal instead.',
                )
                return
            if salary_appraisal.approval_status not in self.REJECTABLE_STATUSES:
                return

            # Approved but not yet in effect: drop the scheduled application.
            cancel(appraisal_task_name(salary_appraisal))
            self._set_status(salary_appraisal, 'rejected')

        notify_hr_of_appraisal(salary_appraisal, 'rejected', actor=(payload or {}).get('actor'))


def register():
    register_task_handler(TASK_TYPE, SalaryAppraisalSignatoryHandler())
