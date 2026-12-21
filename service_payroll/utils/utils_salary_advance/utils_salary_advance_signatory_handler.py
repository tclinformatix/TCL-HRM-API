"""
Handler ERP's signatory-callback dispatches to for task_type='salary_advance'.

This is where the effects of an ERP-driven approval decision land back in
HRM: updating the real SalaryAdvance record and notifying people — exactly
the "post-approval logic + notifications live in HRM" split agreed for the
bridge (ERP only knows the approval chain; HRM owns the business record).
"""

import logging

from django.db import transaction
from django.utils import timezone

from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import (
    ERP_CANCELLED, ERP_COMPLETED, ERP_DISBURSED, register_status_sync,
)

logger = logging.getLogger(__name__)

TASK_TYPE = 'salary_advance'


class SalaryAdvanceSignatoryHandler(SignatoryTaskHandler):

    APPROVABLE_STATUSES = ('PENDING', 'REJECTED')
    REJECTABLE_STATUSES = ('PENDING', 'APPROVED')
    #: Paid out (PAID is the retired name for DISBURSED) or fully recovered. See
    #: EmployeeLoanSignatoryHandler.MONEY_MOVED_STATUSES for what the old guards allowed.
    MONEY_MOVED_STATUSES = ('PARTIALLY_DISBURSED', 'DISBURSED', 'PAID', 'RECOVERED')

    def _get_salary_advance(self, hrm_object_id, lock=False):
        from ...models import SalaryAdvance
        queryset = SalaryAdvance.objects.select_related('employee', 'employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(id=hrm_object_id).first()

    def approval_refusal(self, hrm_object_id):
        from ..utils_emergency_advance_payout.rules import reapproval_refusal
        from .utils_advance_salary_paid import salary_paid_reason

        salary_advance = self._get_salary_advance(hrm_object_id)
        if not salary_advance or salary_advance.status in self.MONEY_MOVED_STATUSES:
            return None
        return (salary_paid_reason(salary_advance) or reapproval_refusal(salary_advance)
                or self._headroom_refusal(salary_advance))

    def rejection_refusal(self, hrm_object_id):
        salary_advance = self._get_salary_advance(hrm_object_id)
        if salary_advance and salary_advance.status in self.MONEY_MOVED_STATUSES:
            return (f'This advance is {salary_advance.get_status_display().lower()}. Void its '
                    'disbursement before rejecting it.')
        return None

    @staticmethod
    def _headroom_refusal(salary_advance):
        """Approval is the commitment point, so the caps are checked against a fresh
        projection — attendance and other advances may have moved since submission.

        Only a real cap violation refuses. A projection that cannot run, a period that has
        moved on since submission, or a missing salary structure are not cap questions and
        must not wedge the approval chain — the same stance ERP's own precheck takes when
        HRM cannot be reached.
        """
        from ..utils_emergency_advance_payout.rules import uncapped
        from .utils_advance_headroom import AdvanceHeadroom, is_capped_advance

        if not is_capped_advance(salary_advance) or uncapped(salary_advance):
            return None
        try:
            evaluation = AdvanceHeadroom(
                salary_advance.employee, salary_advance.recovery_start_period,
                exclude_pk=salary_advance.pk, use_cache=False,
            ).evaluate()
            if evaluation['headroom'] is None:
                if evaluation['scenario'] == 'ERROR':
                    logger.warning('Advance headroom unavailable for advance %s; allowing '
                                   'approval', salary_advance.pk)
                return None
            return AdvanceHeadroom.refusal_message(evaluation, salary_advance.advance_amount)
        except Exception:
            logger.exception('Advance headroom check failed for advance %s; allowing approval',
                             salary_advance.pk)
            return None

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        """
        ERP is the only place approval state lives now — no local mirror
        rows to read who's pending, so this is sourced entirely from ERP's
        own webhook payload.
        """
        salary_advance = self._get_salary_advance(hrm_object_id)
        if not salary_advance:
            return
        if salary_advance.status == 'REJECTED':
            salary_advance.status = 'PENDING'
            salary_advance.save(update_fields=['status'])

        link = notification_service.generate_link(
            f'salary/salary-advance-management/{salary_advance.pk}?company_id={salary_advance.employee.employee_company.pk}'
        )
        for approver in pending_approvers:
            def send(approver=approver):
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
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        from ..utils_emergency_advance_payout.rules import reapproval_refusal

        with transaction.atomic():
            salary_advance = self._get_salary_advance(hrm_object_id, lock=True)
            if not salary_advance:
                return
            if salary_advance.status not in self.APPROVABLE_STATUSES:
                if salary_advance.status != 'APPROVED':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', salary_advance.status)
                return
            # Asked again here: ERP's precheck goes ahead when it cannot reach HRM.
            reason = reapproval_refusal(salary_advance)
            if reason:
                self.refuse(TASK_TYPE, hrm_object_id, 'approval', salary_advance.status, reason)
                return

            # One write, not two: the status used to be saved on its own first, so a failure
            # resolving the approver left the advance APPROVED with nobody recorded as
            # having approved it.
            salary_advance.status = 'APPROVED'
            salary_advance.approved_at = timezone.now()
            salary_advance.approved_by = self.actor_employee(payload)
            salary_advance.save(update_fields=['status', 'approved_at', 'approved_by'])

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved',
                           lambda: self._notify_decision(salary_advance, approved=True))

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            salary_advance = self._get_salary_advance(hrm_object_id, lock=True)
            if not salary_advance:
                return
            if salary_advance.status in self.MONEY_MOVED_STATUSES:
                self.refuse(TASK_TYPE, hrm_object_id, 'rejection', salary_advance.status,
                            "The advance has been paid out; reverse the disbursement first.")
                return
            if salary_advance.status not in self.REJECTABLE_STATUSES:
                return

            update_fields = ['status']
            if salary_advance.status == 'APPROVED':
                salary_advance.approved_at = None
                salary_advance.approved_by = None
                update_fields += ['approved_at', 'approved_by']
            salary_advance.status = 'REJECTED'
            salary_advance.save(update_fields=update_fields)

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected',
                           lambda: self._notify_decision(salary_advance, approved=False))

    @staticmethod
    def _notify_decision(salary_advance, approved):
        employee = salary_advance.employee
        company = employee.employee_company
        word = 'Approved' if approved else 'Rejected'

        link = notification_service.generate_link(
            f'salary/my-advances/{salary_advance.pk}'
        )
        if approved:
            title = "Salary Advance Approved"
            description = f"Your salary advance of amount {salary_advance.advance_amount} has been approved."
        else:
            title = "Salary Advance Rejected"
            description = (
                f"Salary Advance for employee, {employee.employee_full_name()}"
                f"({employee.employee_id}) has been rejected."
            )
        notification = notification_service.create_notification(
            title=title, description=description, link=link, company=company,
        )
        notification_service.send_to_user(notification, employee.employee_id)

        if salary_advance.created_by_id and salary_advance.created_by_id != employee.pk:
            link = notification_service.generate_link(
                f'salary/salary-advance-management/{salary_advance.pk}?company={company.pk}'
            )
            notification = notification_service.create_notification(
                title=f"Salary Advance {word}",
                description=(
                    f"Salary Advance of Amount {salary_advance.advance_amount} has been {word} "
                    f"for the Employee: {employee.employee_full_name()}({employee.employee_id})."
                ),
                link=link,
                company=company,
            )
            notification_service.send_to_user(notification, salary_advance.created_by.employee_id)


def register():
    from ...models import SalaryAdvance

    register_task_handler(TASK_TYPE, SalaryAdvanceSignatoryHandler())
    register_status_sync(
        TASK_TYPE, SalaryAdvance,
        {
            'DRAFT': 'draft',
            'PENDING': 'pending',
            'APPROVED': 'approved',
            'REJECTED': 'rejected',
            'PARTIALLY_DISBURSED': ERP_DISBURSED,
            'DISBURSED': ERP_DISBURSED,
            'PAID': ERP_DISBURSED,
            'RECOVERED': ERP_COMPLETED,
            'CANCELLED': ERP_CANCELLED,
        },
        company_getter=lambda advance: advance.employee.employee_company_id,
    )
