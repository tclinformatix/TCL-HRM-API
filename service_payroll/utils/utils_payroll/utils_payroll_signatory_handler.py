import logging
from service_payroll.utils.utils_payroll.utils_payroll_attendance_lock import lock_attendance_for_run
from service_payroll.utils.utils_payroll import run_summary
from django.db import transaction
from django.utils import timezone
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, ERP_PAID, register_status_sync
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from service_payroll.tasks import post_payroll_accrual
from service_payroll.utils.utils_payroll.utils_payroll_approval import PayrollApprovalUtil

logger = logging.getLogger(__name__)

TASK_TYPE = 'payroll_run'


class PayrollSignatoryHandler(SignatoryTaskHandler):

    #: A run ERP may approve: finalized and awaiting a decision, or rejected back to
    #: CALCULATED and re-decided within an engine's time limit.
    #:
    #: The guard used to be ``status == 'APPROVED'`` alone. A PAID run is not APPROVED, so an
    #: approval arriving for one — run 313 was PAID with its ERP chain still open — flipped it
    #: back to APPROVED and ran ``_process_financial_updates`` a second time: every loan and
    #: advance decremented twice, a second set of recovery rows, another accrual queued.
    APPROVABLE_STATUSES = ('FINALIZED', 'CALCULATED')

    def _get_payroll(self, hrm_object_id, lock=False):
        from ...models import PayrollRun
        queryset = PayrollRun.objects.select_related('company', 'pay_period')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(id=hrm_object_id).first()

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
        if payroll.status == 'CALCULATED':
            payroll.status = 'FINALIZED'
            payroll.save(update_fields=['status'])

        link = notification_service.generate_link(
            f'payroll/payroll-run-management/{payroll.pk}?company={payroll.company.pk}'
        )
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title=f"Payroll Approval Required - Month: {payroll.pay_period.start_date.strftime('%B')} {payroll.pay_period.start_date.year}",
                    link=link,
                    description=(
                        f"Payroll run for {payroll.pay_period.period_name} requires your approval."
                    ),
                    company=payroll.company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        # The status flip and the financial updates are one decision and must commit or fail
        # together. Without this they did not: a failure partway through
        # _process_financial_updates left the run APPROVED with only some loans decremented,
        # and re-approving would decrement them again.
        #
        # The row lock is what makes a *repeated* delivery safe. ERP retries a callback it
        # did not see answered, and an approval of a large run can outlast that timeout; the
        # second delivery waits here for the first to commit and then finds APPROVED.
        with transaction.atomic():
            payroll = self._get_payroll(hrm_object_id, lock=True)
            if not payroll:
                return
            if payroll.status not in self.APPROVABLE_STATUSES:
                if payroll.status != 'APPROVED':
                    self.refuse(
                        TASK_TYPE, hrm_object_id, 'approval', payroll.status,
                        "Approval runs the financial updates, which this run has either "
                        "already had (PAID) or must not have (DRAFT/CANCELLED).",
                    )
                return

            # Stamped like a loan or an advance approval: the run page's timeline and the
            # lifecycle stepper read the date, and it used to stay empty for every run.
            payroll.status = 'APPROVED'
            payroll.approved_at = timezone.now()
            payroll.approved_by = self.actor_employee(payload)
            payroll.save(update_fields=['status', 'approved_at', 'approved_by'])

            # The statement the approvers signed: freeze each record's bank/cash split so the
            # run's Summary keeps reading the same after an employee's bank details change.
            run_summary.snapshot_payment_details(payroll)

            payroll_util = PayrollApprovalUtil()
            payroll_util._process_financial_updates(payroll)
            lock_attendance_for_run(payroll)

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
        with transaction.atomic():
            payroll = self._get_payroll(hrm_object_id, lock=True)
            if not payroll or payroll.status in ('CALCULATED', 'DRAFT', 'CANCELLED'):
                return

            if payroll.status == 'PAID':
                # Money has been paid out against this run and posted to the ledger as
                # disbursement vouchers. The branch below that used to catch it relabelled a
                # PAID run CALCULATED and undid nothing — salaries paid, balances decremented,
                # vouchers standing, and a run that read as never approved. Unwinding a paid
                # run is the reversal workflow's job, done deliberately from the run itself.
                self.refuse(
                    TASK_TYPE, hrm_object_id, 'rejection', payroll.status,
                    "A paid run cannot be rejected through the signatory chain; reverse it "
                    "from the payroll run instead.",
                )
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
                # FINALIZED never reached `_process_financial_updates`, so there is nothing
                # to unwind — only the label changes.
                payroll.status = 'CALCULATED'
                payroll.save(update_fields=['status'])

        self._notify_payroll_watchers(
            payroll,
            title=f"Payroll Rejected for the Month {payroll.pay_period.start_date.strftime('%B')}",
            description=f"Payroll Run for the Month of {payroll.pay_period.start_date.strftime('%B')} has been rejected.",
        )


def register():
    from ...models import PayrollRun

    register_task_handler(TASK_TYPE, PayrollSignatoryHandler())
    register_status_sync(
        TASK_TYPE, PayrollRun,
        {
            'DRAFT': 'draft',
            # A run reversed out of PAID lands here and must stay unapprovable until it is
            # finalized again, which resets the ERP chain to pending.
            'CALCULATED': 'calculated',
            'FINALIZED': 'pending',
            'APPROVED': 'approved',
            'PAID': ERP_PAID,
            'CANCELLED': ERP_CANCELLED,
        },
        company_getter=lambda run: run.company_id,
    )
