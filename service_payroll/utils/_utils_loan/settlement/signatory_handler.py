"""ERP's decisions on a settlement. Approving one lets Finance record money; it moves none."""

from django.db import transaction
from django.utils import timezone

from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, ERP_COMPLETED, register_status_sync

from . import notifications

TASK_TYPE = 'loan_settlement'


class LoanSettlementSignatoryHandler(SignatoryTaskHandler):

    #: Money has arrived, or nothing is left to decide.
    CLOSED = ('PARTIALLY_RECEIVED', 'COMPLETED', 'CANCELLED')

    @staticmethod
    def _get(pk, lock=False):
        from service_payroll.models import LoanSettlement
        queryset = LoanSettlement.objects.select_related(
            'loan__employee__employee_company', 'loan__loan_type', 'created_by')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=pk).first()

    @staticmethod
    def _blocked(settlement):
        """Why a rejected settlement cannot be taken up again, or None."""
        from service_payroll.models import EmployeeLoan, LoanSettlement
        if settlement.loan.status not in EmployeeLoan.RECOVERABLE_STATUSES:
            return 'Nothing is owed on the loan any more.'
        if LoanSettlement.objects.filter(
                loan_id=settlement.loan_id, status__in=LoanSettlement.OPEN_STATUSES,
        ).exclude(pk=settlement.pk).exists():
            return 'Another settlement has since been opened on the loan.'
        return None

    def approval_refusal(self, hrm_object_id):
        settlement = self._get(hrm_object_id)
        if settlement is None or settlement.status in self.CLOSED:
            return 'This loan settlement is closed.' if settlement else None
        return self._blocked(settlement)

    def rejection_refusal(self, hrm_object_id):
        settlement = self._get(hrm_object_id)
        if settlement and settlement.status in ('PARTIALLY_RECEIVED', 'COMPLETED'):
            return ('A payment has already been received on this settlement. Void it in Loan '
                    'Repayments first.')
        return None

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        # ERP calls this while submit() still holds the row lock and waits for ERP's answer,
        # so locking here unconditionally deadlocks the two services until they time out.
        settlement = self._get(hrm_object_id)
        if not settlement:
            return
        if settlement.status == 'REJECTED':
            with transaction.atomic():
                settlement = self._get(hrm_object_id, lock=True)
                if not settlement:
                    return
                if settlement.status == 'REJECTED':
                    blocked = self._blocked(settlement)
                    if blocked:
                        self.refuse(TASK_TYPE, hrm_object_id, 'layer', settlement.status, blocked)
                        return
                    settlement.status = 'PENDING'
                    settlement.save(update_fields=['status', 'updated_at'])

        employee = settlement.loan.employee
        for approver in pending_approvers:
            notifications.send(
                settlement, approver.get('employee_id'), 'Loan Settlement Approval Required',
                f'{employee.employee_full_name()} ({employee.employee_id}) asks to pay '
                f'{settlement.amount} against their {settlement.loan.loan_type.loan_name}.',
                notifications.admin_link(settlement))

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            settlement = self._get(hrm_object_id, lock=True)
            if not settlement or settlement.status == 'APPROVED':
                return
            if settlement.status not in ('PENDING', 'REJECTED') or self._blocked(settlement):
                self.refuse(TASK_TYPE, hrm_object_id, 'approval', settlement.status,
                            self._blocked(settlement) or '')
                return
            settlement.status = 'APPROVED'
            settlement.approved_at = timezone.now()
            settlement.approved_by = self.actor_employee(payload)
            settlement.save(update_fields=['status', 'approved_at', 'approved_by', 'updated_at'])
        self._tell(settlement, 'Approved', 'The payment can now be made.')

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            settlement = self._get(hrm_object_id, lock=True)
            if not settlement:
                return
            if settlement.status in self.CLOSED:
                self.refuse(TASK_TYPE, hrm_object_id, 'rejection', settlement.status)
                return
            if settlement.status not in ('PENDING', 'APPROVED'):
                return
            settlement.status = 'REJECTED'
            settlement.approved_at = settlement.approved_by = None
            settlement.save(update_fields=['status', 'approved_at', 'approved_by', 'updated_at'])
        self._tell(settlement, 'Rejected', '')

    @staticmethod
    def _tell(settlement, word, extra):
        employee = settlement.loan.employee
        verb = f'has been {word.lower()}.'
        notifications.tell_employee_and_creator(
            settlement, f'Loan Settlement {word}',
            f'Your request to pay {settlement.amount} against your loan {verb} {extra}'.strip(),
            f'The loan settlement of {settlement.amount} for {employee.employee_full_name()} '
            f'({employee.employee_id}) {verb}')


def register():
    from service_payroll.models import LoanSettlement

    register_task_handler(TASK_TYPE, LoanSettlementSignatoryHandler())
    register_status_sync(
        TASK_TYPE, LoanSettlement,
        {
            'DRAFT': 'draft', 'PENDING': 'pending', 'APPROVED': 'approved',
            'REJECTED': 'rejected',
            # Money is in: signatories have nothing left to decide.
            'PARTIALLY_RECEIVED': ERP_COMPLETED, 'COMPLETED': ERP_COMPLETED,
            'CANCELLED': ERP_CANCELLED,
        },
        company_getter=lambda settlement: settlement.loan.employee.employee_company_id,
    )
