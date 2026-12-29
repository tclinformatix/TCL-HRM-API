import logging

from django.db import transaction
from django.utils import timezone

from employee.models import EmployeeOnboardingRequest
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler

from .decisions import record_decisions, user_of
from .runner import connect_trial_guard
from .service import (
    TASK_TYPE,
    apply,
    approval_problem,
    explain,
    log_event,
    request_as,
    section_labels,
)

logger = logging.getLogger(__name__)

Request = EmployeeOnboardingRequest


class ApplyFailed(Exception):
    """Approved by the signatories, but the employee could not be written."""


class EmployeeOnboardingSignatoryHandler(SignatoryTaskHandler):

    def _get(self, hrm_object_id, lock=False):
        queryset = Request.objects.select_related('company', 'submitted_by', 'bulk_job')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    @staticmethod
    def _link(request_obj):
        return notification_service.generate_link(
            f'employee-onboarding/onboarding-requests/{request_obj.pk}?company={request_obj.company_id}'
        )

    def _notify(self, request_obj, employee_code, title, description, label):
        if not employee_code:
            return

        def send():
            notification = notification_service.create_notification(
                title=title, description=description,
                link=self._link(request_obj), company=request_obj.company,
            )
            notification_service.send_to_user(notification, employee_code)
        self.notify_safely(f'{TASK_TYPE}:{request_obj.pk} {label}', send)

    def _notify_submitter(self, request_obj, outcome, extra=''):
        submitter = request_obj.submitted_by
        profile = getattr(submitter, 'employee_profile', None) if submitter else None
        self._notify(
            request_obj, profile.employee_id if profile else None,
            title=f'Employee Onboarding Request {outcome}',
            description=(
                f'{request_obj.request_type} request for {request_obj.employee_name}'
                f'({request_obj.employee_code}) has been {outcome.lower()}.{extra}'
            ),
            label=outcome.lower(),
        )

    # ── ERP events ───────────────────────────────────────────────────────────

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        request_obj = self._get(hrm_object_id)
        if not request_obj:
            return
        # The first call arrives while the chain is being opened: nobody has decided yet.
        if request_obj.routed_at:
            record_decisions(request_obj.pk)
        # ERP also sends this after the last approval, when nobody is left to act.
        if request_obj.status != Request.STATUS_PENDING:
            return
        for approver in pending_approvers:
            self._notify(
                request_obj, approver.get('employee_id'),
                title='Approval Required for Employee Onboarding Request',
                description=(
                    f'{request_obj.request_type} request for {request_obj.employee_name}'
                    f"({request_obj.employee_code}): {', '.join(section_labels(request_obj))}."
                ),
                label='approver',
            )

    def on_approved(self, hrm_object_id, payload):
        actor = self.actor_employee(payload)
        actor_code = str((payload or {}).get('actor') or '')
        actor_name = actor.employee_full_name() if actor else actor_code
        audit_request = request_as(user_of(actor_code))
        problem = None

        with transaction.atomic():
            request_obj = self._get(hrm_object_id, lock=True)
            # Already applied: a repeated delivery must not write anything again.
            if not request_obj or request_obj.status == Request.STATUS_APPROVED:
                return
            try:
                with transaction.atomic():
                    apply(request_obj, actor_name)
            except Exception as error:
                logger.exception('Onboarding request %s was approved but not applied', request_obj.pk)
                problem = explain(error)

            request_obj.decided_by_code = actor_code
            request_obj.decided_by_name = actor_name
            request_obj.decided_at = timezone.now()
            repeated = problem is not None and request_obj.apply_error == problem
            request_obj.apply_error = problem or ''
            if problem is None:
                request_obj.status = Request.STATUS_APPROVED
                log_event(
                    audit_request, request_obj,
                    f'Approved by {actor_name or "unknown"} and applied to employee '
                    f"{request_obj.employee_code}: {', '.join(section_labels(request_obj))}",
                    changes=[{'field_name': 'Status', 'old_value': 'Pending', 'new_value': 'Approved'}],
                )
            elif not repeated:
                log_event(audit_request, request_obj, f'Approved, but could not be applied: {problem}')
            request_obj.save()

        record_decisions(request_obj.pk)
        if problem is not None:
            if not repeated:
                self._notify_submitter(
                    request_obj, 'Approved', f' It could not be applied yet: {problem}')
            # ERP then knows it was not carried out, and reconciliation can retry it.
            raise ApplyFailed(problem)
        self._notify_submitter(request_obj, 'Approved')

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            request_obj = self._get(hrm_object_id, lock=True)
            if not request_obj or request_obj.status != Request.STATUS_PENDING:
                return
            request_obj.status = Request.STATUS_REJECTED
            request_obj.decided_at = timezone.now()
            request_obj.apply_error = ''
            request_obj.save(update_fields=['status', 'decided_at', 'apply_error', 'updated_at'])

        rejection = next(
            (d for d in reversed(record_decisions(request_obj.pk)) if d['status'] == 'Rejected'), None)
        if rejection:
            request_obj.decided_by_code = str(rejection['code'] or '')
            request_obj.decided_by_name = rejection['name'] or ''
            request_obj.decision_comment = rejection['comment'] or ''
            request_obj.save(update_fields=['decided_by_code', 'decided_by_name', 'decision_comment'])
        self._notify_submitter(
            request_obj, 'Rejected',
            f' Reason: {request_obj.decision_comment}' if request_obj.decision_comment else '')

    # ── Asked before ERP records a decision ──────────────────────────────────

    def approval_refusal(self, hrm_object_id):
        request_obj = self._get(hrm_object_id)
        if not request_obj:
            return 'This onboarding request no longer exists.'
        if request_obj.status == Request.STATUS_APPROVED:
            return 'This onboarding request has already been applied.'
        return approval_problem(request_obj)

    def rejection_refusal(self, hrm_object_id):
        request_obj = self._get(hrm_object_id)
        if request_obj and request_obj.status == Request.STATUS_APPROVED:
            return 'This onboarding request has already been applied to the employee, so it cannot be rejected.'
        return None


handler = EmployeeOnboardingSignatoryHandler()


def register():
    register_task_handler(TASK_TYPE, handler)
    connect_trial_guard()
