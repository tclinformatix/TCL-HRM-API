"""
Disbursing a loan or an advance: create the record, post the voucher, flip the parent.

Loans and advances differ only in which model is being paid out and what the amount field
is called, so the sequence lives here once. ``_utils_loan/utils_loan_disbursement.py`` and
``utils_salary_advance/utils_salary_advance_disbursement.py`` are the two thin subclasses,
kept where their siblings live so they are found the way every other utils module is.

**The ERP call is blocking and comes before the parent is flipped.** Everything runs in one
transaction: if ERP refuses or is unreachable, the exception leaves the block, the
disbursement row and the status change roll back, and the loan stays APPROVED. A loan
marked disbursed with no voucher is money out of the business with no accounting record —
the same guarantee mark_as_paid gives payroll, for the same reason.

Voiding reverses rather than deletes, and is refused once any recovery has been taken:
by then payroll has already credited the receivable, and unwinding that is a payroll
correction, not a disbursement one.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import ERPVoucherReference
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    as_link, get_reference, record_posted, record_reversed,
)

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')


class DisbursementUtilsBase:
    """
    Shared disburse / void flow. Subclasses supply the model and its vocabulary.

    Subclass contract:
      ``model``               the disbursement model (LoanDisbursement / AdvanceDisbursement)
      ``parent_model``        EmployeeLoan / SalaryAdvance
      ``parent_field``        'loan' / 'advance'
      ``amount_field``        'loan_amount' / 'advance_amount'
      ``recovered_field``     'total_paid' / 'total_recovered'
      ``source_type``         ERPVoucherReference.SOURCE_*
      ``erp_post``            the ERPAccountingClient method to call
      ``id_key``              the payload key ERP keys idempotency on
      ``label``               human wording for messages
    """

    model = None
    parent_model = None
    parent_field = None
    amount_field = None
    recovered_field = None
    source_type = None
    id_key = None
    label = 'disbursement'

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    # ------------------------------------------------------------------ hooks

    def erp_post(self, client, payload):
        raise NotImplementedError

    def parent_company(self, parent):
        return parent.employee.employee_company

    # --------------------------------------------------------------- helpers

    def _get_parent(self, pk):
        parent = self.parent_model.objects.select_related('employee').filter(pk=pk).first()
        if not parent:
            raise ValidationError(f"No {self.label} found with id {pk}.")
        PrivateUserData.can_action(self.request, self.parent_company(parent).pk)
        return parent

    def _posted_total(self, parent):
        from django.db.models import Sum

        return self.model.objects.filter(
            **{self.parent_field: parent}, status=self.model.STATUS_POSTED,
        ).aggregate(total=Sum('disbursed_amount'))['total'] or ZERO

    def outstanding_to_disburse(self, parent):
        """How much of the approved amount has not been paid out yet."""
        return Decimal(getattr(parent, self.amount_field)) - self._posted_total(parent)

    # ---------------------------------------------------------------- actions

    @transaction.atomic
    def disburse(self, pk, data):
        """
        Pay out (part of) an approved loan or advance and post the ERP voucher.

        Returns ``(disbursement, erp_response)``.
        """
        parent = self._get_parent(pk)

        if parent.status not in ('APPROVED', 'DISBURSED'):
            raise ValidationError(
                f"This {self.label} is {parent.status}. Only an approved {self.label} can "
                f"be disbursed."
            )

        amount = self._clean_amount(data.get('disbursed_amount'), parent)
        disbursement_date = data.get('disbursement_date') or timezone.localdate()

        disbursement = self.model(
            **{self.parent_field: parent},
            disbursed_amount=amount,
            disbursement_date=disbursement_date,
            erp_bank_account_id=str(data.get('erp_bank_account_id') or ''),
            payment_method=str(data.get('payment_method') or 'BANK').upper(),
            reference_no=data.get('reference_no') or '',
            remarks=data.get('remarks') or '',
            disbursed_by=self._acting_employee(),
        )
        disbursement.full_clean(exclude=[self.parent_field])
        disbursement.save()

        response = self._post_to_erp(parent, disbursement)

        # Only after ERP has the voucher. A failure above leaves this untouched, and the
        # rollback takes the disbursement row with it.
        parent.status = 'DISBURSED'
        parent.save()

        self.audit_logger.log_action(
            request=self.request, action='CREATE',
            model_name=self.model.__name__, record_id=str(disbursement.pk),
            changes={
                'action': 'DISBURSE',
                self.parent_field: str(parent.pk),
                'employee_id': parent.employee_id,
                'disbursed_amount': str(amount),
                'disbursement_date': str(disbursement_date),
                'voucher_no': response.get('voucher_no'),
            },
        )
        return disbursement, response

    @transaction.atomic
    def void_disbursement(self, pk, data):
        """
        Undo a disbursement: reverse the voucher, void the row, return the parent to APPROVED.

        Refused once recovery has started, because payroll has by then credited the
        receivable this voucher debited. Reversing only the disbursement would leave the
        employee's sub-ledger showing a repayment against a loan that was never paid out.
        """
        disbursement = (
            self.model.objects
            .select_related(self.parent_field, f'{self.parent_field}__employee')
            .filter(pk=pk).first()
        )
        if not disbursement:
            raise ValidationError(f"No {self.label} disbursement found with id {pk}.")

        parent = getattr(disbursement, self.parent_field)
        PrivateUserData.can_action(self.request, self.parent_company(parent).pk)

        if disbursement.status == self.model.STATUS_VOIDED:
            raise ValidationError("This disbursement has already been voided.")

        recovered = Decimal(getattr(parent, self.recovered_field) or 0)
        if recovered > ZERO:
            raise ValidationError(
                f"{recovered} has already been recovered from this {self.label} through "
                f"payroll, so its disbursement cannot be voided. Reverse the payroll run "
                f"that took the recovery first."
            )

        reason = data.get('reason') or f"Disbursement voided for {self.label} {parent.pk}"
        response = ERPAccountingClient().reverse_voucher(
            company_reference_id=self.parent_company(parent).pk,
            source_type=self.source_type,
            hrm_object_id=disbursement.pk,
            reversal_date=data.get('reversal_date'),
            reason=reason,
            # Free the key so a corrected disbursement of the same loan can post again —
            # voiding exists precisely because the first one was wrong.
            release_key=True,
        )
        record_reversed(
            source_type=self.source_type, source_id=disbursement.pk,
            response=response, reason=reason,
        )

        disbursement.status = self.model.STATUS_VOIDED
        disbursement.save(update_fields=['status', 'updated_at'])

        # Back to APPROVED only if nothing else is still paid out.
        if self._posted_total(parent) == ZERO:
            parent.status = 'APPROVED'
            parent.save()

        self.audit_logger.log_action(
            request=self.request, action='UPDATE',
            model_name=self.model.__name__, record_id=str(disbursement.pk),
            changes={
                'action': 'VOID_DISBURSEMENT',
                'outcome': response.get('outcome'),
                'reversed_by_voucher_no': response.get('voucher_no'),
                'reason': reason,
            },
        )
        return disbursement, response

    def fetch_disbursements(self, pk):
        """Every disbursement against one loan or advance, with its voucher."""
        parent = self._get_parent(pk)
        rows = []
        for disbursement in self.model.objects.filter(**{self.parent_field: parent}):
            reference = get_reference(self.source_type, disbursement.pk)
            rows.append({
                'id': disbursement.pk,
                'disbursed_amount': str(disbursement.disbursed_amount),
                'disbursement_date': str(disbursement.disbursement_date),
                'payment_method': disbursement.payment_method,
                'reference_no': disbursement.reference_no,
                'remarks': disbursement.remarks,
                'status': disbursement.status,
                'is_legacy_backfill': disbursement.is_legacy_backfill,
                'disbursed_by': getattr(disbursement.disbursed_by, 'employee_id', None),
                'voucher_no': reference.voucher_no if reference else None,
                'voucher_status': reference.status if reference else None,
                # What the frontend links on: ERP addresses a voucher by its journal entry,
                # not by the document number a human reads.
                'voucher': as_link(reference),
            })
        return {
            'id': parent.pk,
            'status': parent.status,
            'approved_amount': str(getattr(parent, self.amount_field)),
            'disbursed_total': str(self._posted_total(parent)),
            'outstanding_to_disburse': str(self.outstanding_to_disburse(parent)),
            'disbursements': rows,
        }

    # --------------------------------------------------------------- internal

    def _clean_amount(self, raw, parent):
        if raw in (None, ''):
            # Paying the whole outstanding amount is what almost every disbursement does,
            # so it is the default rather than something to retype.
            amount = self.outstanding_to_disburse(parent)
        else:
            try:
                amount = Decimal(str(raw))
            except Exception:
                raise ValidationError(f"'{raw}' is not a valid amount.")

        amount = amount.quantize(Decimal('0.01'))
        if amount <= ZERO:
            raise ValidationError(
                f"A disbursement must be for a positive amount (got {amount})."
            )
        outstanding = self.outstanding_to_disburse(parent)
        if amount > outstanding:
            raise ValidationError(
                f"Only {outstanding} of this {self.label} is left to disburse; "
                f"{amount} was requested."
            )
        return amount

    def _acting_employee(self):
        from employee.models import EmployeeBasicInformation

        username = getattr(getattr(self.request, 'user', None), 'username', None)
        if not username:
            return None
        return EmployeeBasicInformation.objects.filter(employee_id=username).first()

    def _post_to_erp(self, parent, disbursement):
        payload = {
            'company_reference_id': str(self.parent_company(parent).pk),
            self.id_key: str(disbursement.pk),
            'employee_id': parent.employee_id,
            'amount': str(disbursement.disbursed_amount),
            'disbursement_date': str(disbursement.disbursement_date),
            'payment_method': disbursement.payment_method,
            'erp_bank_account_id': disbursement.erp_bank_account_id or None,
            'reference': disbursement.reference_no or str(disbursement.pk),
        }
        response = self.erp_post(ERPAccountingClient(), payload)
        record_posted(
            source_type=self.source_type, source_id=disbursement.pk,
            response=response, company=self.parent_company(parent),
        )
        return response


class LoanDisbursementUtilsBase(DisbursementUtilsBase):
    """Loan half of the contract. Subclassed where the other loan utils live."""

    parent_field = 'loan'
    amount_field = 'loan_amount'
    recovered_field = 'total_paid'
    source_type = ERPVoucherReference.SOURCE_EMP_LOAN_DISB
    id_key = 'loan_disbursement_id'
    label = 'loan'

    def erp_post(self, client, payload):
        return client.post_loan_disbursement(payload)


class AdvanceDisbursementUtilsBase(DisbursementUtilsBase):
    """Advance half of the contract."""

    parent_field = 'advance'
    amount_field = 'advance_amount'
    recovered_field = 'total_recovered'
    source_type = ERPVoucherReference.SOURCE_EMP_ADV_DISB
    id_key = 'advance_disbursement_id'
    label = 'salary advance'

    def erp_post(self, client, payload):
        return client.post_advance_disbursement(payload)
