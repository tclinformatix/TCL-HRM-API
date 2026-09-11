import logging
from django.db import transaction
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from service_payroll.tasks import post_payroll_accrual
from service_payroll.utils.utils_payroll.utils_payroll_approval import PayrollApprovalUtil

logger = logging.getLogger(__name__)


class PayrollSignatoryHandler(SignatoryTaskHandler):

    def _get_payroll(self, hrm_object_id):
        from ...models import PayrollRun
        return PayrollRun.objects.select_related('company','pay_period').filter(
            id=hrm_object_id
        ).first()

    @staticmethod
    def _notify_payroll_watchers(payroll, title, description):
        """Tell everyone who runs payroll that this run was approved or rejected.

        Swallows its own failures deliberately. These handlers are called by ERP over
        HTTP, and everything that matters — the status, the loan and advance decrements,
        the mess fooding collection, the queued accrual — is already committed by the time
        this runs. Letting a notification error escape turns a finished approval into a 500
        for ERP, which then records the signatory request as failed while HRM has the run
        APPROVED and the money moved: the two services disagree about whether payroll
        happened, and nothing retries because the work is done.

        That was not hypothetical. The query below asked for `actions__name__in` after
        `Permission` was refactored from an M2M `actions` to a single `action` FK, so it
        raised FieldError on *every* approval and *every* rejection.
        """
        try:
            link = notification_service.generate_link(
                f'payroll/payroll-run-management/{payroll.pk}?company={payroll.company.pk}'
            )
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=link,
                company=payroll.company,
            )
            permissions = Permission.objects.filter(
                feature__name='payroll-run-management',
                action__name__in=['calculate', 'finalize'],
            )
            users = ManagePermission.get_users_with_permission(permissions)
            notification_service.send_to_multiple_users(notification=notification, users=users)
        except Exception:
            logger.exception(
                "Payroll run %s: could not notify watchers (%s). The run's own state is "
                "already committed and is unaffected.",
                payroll.pk, title,
            )

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        payroll = self._get_payroll(hrm_object_id)
        if not payroll:
            return
        link = notification_service.generate_link(
            f'payroll/payroll-run-management/{payroll.pk}?company={payroll.company.pk}'
        )
        if payroll.status == 'CALCULATED':
            payroll.status = 'FINALIZED'
            payroll.save(update_fields=['status'])

        for approver in pending_approvers:
            notification = notification_service.create_notification(
                title=f"Payroll Approval Required - Month: {payroll.pay_period.start_date.strftime('%B')} {payroll.pay_period.start_date.year}",
                link=link,
                description=(
                    f"Payroll run for {payroll.pay_period.period_name} requires your approval."
                ),
                company=payroll.company,
            )
            notification_service.send_to_user(notification, approver.get('employee_id'))

    def on_approved(self, hrm_object_id, payload):
        payroll = self._get_payroll(hrm_object_id)
        if not payroll or payroll.status == 'APPROVED':
            return

        # The status flip and the financial updates are one decision and must commit or fail
        # together. Without this they did not: a failure partway through
        # _process_financial_updates left the run APPROVED with only some loans decremented,
        # and re-approving would decrement them again.
        with transaction.atomic():
            payroll.status = 'APPROVED'
            payroll.save(update_fields=['status'])

            payroll_util = PayrollApprovalUtil()
            payroll_util._process_financial_updates(payroll)

            # Whoever signed the last layer. Carried to ERP so the voucher it raises has a
            # submitter: ERP's approval chain notifies the submitter when the voucher is
            # posted, and dereferences that row without checking it exists.
            approver = str(payload.get('actor') or '') if payload else ''

            # Queued rather than called: this handler runs inside a blocking HTTP call ERP
            # made to HRM, so posting from here would re-enter ERP and need a second free
            # ERP worker to answer. See post_payroll_accrual for the full reasoning.
            # on_commit, so nothing is posted for an approval that then rolls back.
            transaction.on_commit(
                lambda: post_payroll_accrual.delay(str(payroll.pk), approver)
            )

        self._notify_payroll_watchers(
            payroll,
            title=f"Payroll Approved for the Month {payroll.pay_period.start_date.strftime('%B')}",
            description=f"Payroll Run for the Month of {payroll.pay_period.start_date.strftime('%B')} has been approved.",
        )

    def on_rejected(self, hrm_object_id, payload):
        payroll = self._get_payroll(hrm_object_id)
        if not payroll or payroll.status == 'CALCULATED':
            return

        if payroll.status == 'APPROVED':
            # A rejection arriving after final approval has to undo what approval did, not
            # just relabel the run. `_process_financial_updates` has already decremented
            # every loan and advance balance, written a LoanRepayment / AdvanceRecovery row
            # per deduction, marked overtime and bonuses PAID, collected mess fooding, and
            # queued the accrual voucher.
            #
            # Flipping the status back and leaving all of that written is what produced the
            # duplicate-recovery corruption: the next approval ran the same writes a second
            # time, so balances were decremented twice and each recovery row existed twice.
            # Four reject/approve cycles on one run left every advance recorded as four
            # times recovered and the accrual refusing to post, because an employee's
            # credits no longer matched their earnings.
            #
            # `release_key=True` frees ERP's idempotency keys: a rejected run is expected to
            # be corrected and approved again, and that re-approval must be able to post a
            # fresh voucher rather than finding the reversed one.
            from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
                PayrollReversalUtils,
            )

            summary = PayrollReversalUtils().reverse_run(
                payroll,
                reason=f"Payroll run {payroll.pk} rejected during approval",
                release_key=True,
                set_status='CALCULATED',
            )
            needs_attention = summary.get('needs_attention') or []
            if needs_attention:
                logger.warning(
                    "Payroll run %s rejected; reversal needs manual attention: %s",
                    payroll.pk, needs_attention,
                )
        else:
            # FINALIZED (or anything earlier) never reached `_process_financial_updates`,
            # so there is nothing to unwind — only the label changes.
            payroll.status = 'CALCULATED'
            payroll.save(update_fields=['status'])

        self._notify_payroll_watchers(
            payroll,
            title=f"Payroll Rejected for the Month {payroll.pay_period.start_date.strftime('%B')}",
            description=f"Payroll Run for the Month of {payroll.pay_period.start_date.strftime('%B')} has been rejected.",
        )


def register():
    register_task_handler('payroll_run', PayrollSignatoryHandler())
