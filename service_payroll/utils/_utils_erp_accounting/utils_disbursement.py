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


class SharedVoucherRefusal(ValidationError):
    """A void refused because the voucher also pays other disbursements.

    Carries those disbursements so the UI can name them and ask to void them all, rather than
    leaving the caller to parse a sentence. Resend with ``void_siblings`` to go ahead.
    """

    code = 'SHARED_VOUCHER'

    def __init__(self, message, *, voucher_no, siblings):
        super().__init__(message)
        self.message = message
        self.voucher_no = voucher_no
        self.siblings = siblings

    def response_data(self):
        return {
            'error': self.message,
            'code': self.code,
            'voucher_no': self.voucher_no,
            'siblings': self.siblings,
        }
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    as_link, get_reference, record_posted, record_posted_batch, record_reversed,
    refresh_statuses,
)

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')


def _truthy(value):
    """A request flag, however the client spelled it."""
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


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

    def erp_post_batch(self, client, payload):
        raise NotImplementedError

    def parent_company(self, parent):
        return parent.employee.employee_company

    def assert_disbursable(self, parent):
        """Refuse, with a ValidationError, a parent that may not be paid out for a reason of
        its own. Runs after the status check; the default has none."""

    #: Statuses a disbursement may be made from.
    disbursable_statuses = ('APPROVED', 'DISBURSED')

    def status_after_disburse(self, parent):
        """The parent's status once a disbursement is recorded against it."""
        return 'DISBURSED'

    def refresh_parent_totals(self, parent):
        """Copy what the disbursement rows now say onto the parent, before it is saved."""

    def status_after_void(self, parent):
        """The parent's status once a disbursement is voided: back to APPROVED only if
        nothing else is still paid out."""
        return 'APPROVED' if self._posted_total(parent) == ZERO else parent.status

    # --------------------------------------------------------------- helpers

    def _get_parent(self, pk, lock=False):
        """``lock`` holds the row until the transaction ends, so two payments against the
        same parent cannot both pass the outstanding check and overpay it."""
        queryset = self.parent_model.objects.select_related('employee')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        parent = queryset.filter(pk=pk).first()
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
        parent = self._get_parent(pk, lock=True)

        if parent.status not in self.disbursable_statuses:
            raise ValidationError(
                f"This {self.label} is {parent.status}. Only an approved {self.label} can "
                f"be disbursed."
            )
        self.assert_disbursable(parent)

        amount = self._clean_amount(data.get('disbursed_amount'), parent)
        disbursement_date = data.get('disbursement_date') or timezone.localdate()
        method = str(data.get('payment_method') or 'BANK').upper()
        cheque = data.get('cheque') or {}

        disbursement = self.model(
            **{self.parent_field: parent},
            disbursed_amount=amount,
            disbursement_date=disbursement_date,
            payment_method=method,
            reference_no=data.get('reference_no') or '',
            remarks=data.get('remarks') or '',
            disbursed_by=self._acting_employee(),

            # Where the money comes from. Which of these matters depends on the method, and
            # the model's clean() is what enforces that — see DisbursementBase.clean.
            erp_bank_account_id=str(data.get('erp_bank_account_id') or ''),
            erp_cash_account_id=str(data.get('erp_cash_account_id') or ''),
            erp_cost_center_id=str(data.get('erp_cost_center_id') or ''),
            erp_project_id=str(data.get('erp_project_id') or ''),

            cheque_book_id=str(cheque.get('cheque_book_id') or ''),
            cheque_number=str(cheque.get('cheque_number') or ''),
            # Falls back to the disbursement date: a cheque written today for today is the
            # ordinary case, and asking for the same date twice is friction, not precision.
            cheque_date=(
                cheque.get('cheque_date') or disbursement_date if method == 'CHEQUE'
                else None
            ),
            payee_name=str(cheque.get('payee_name') or ''),
            is_post_dated=bool(cheque.get('is_post_dated')) if method == 'CHEQUE' else False,
        )
        disbursement.full_clean(exclude=[self.parent_field])
        disbursement.save()
        self._choose_cheque_page(disbursement, cheque)

        response = self._post_to_erp(parent, disbursement)

        # What ERP created for us, so the UI can link to the cheque itself rather than only
        # to the voucher that says one was written.
        self._record_erp_instruments(disbursement, response)

        # Only after ERP has the voucher. A failure above leaves this untouched, and the
        # rollback takes the disbursement row with it.
        self.refresh_parent_totals(parent)
        parent.status = self.status_after_disburse(parent)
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
                'payment_method': method,
                'voucher_no': response.get('voucher_no'),
                'voucher_status': response.get('status'),
                'cheque_number': response.get('cheque_number'),
                'bank_transaction_no': response.get('bank_transaction_no'),
            },
        )
        return disbursement, response

    @transaction.atomic
    def disburse_batch(self, items, data=None):
        """
        Pay out several approved loans or advances together, on a single ERP voucher.

        ``disburse`` above is unchanged and still the right shape for one payment somebody
        makes deliberately. This exists because paying out an approved batch through it meant
        one voucher per employee — a hundred loans, a hundred vouchers, all of them
        SUBMITTED into the same approval queue for what the business thinks of as one act of
        paying people.

        ``items`` is ``[{'id': <loan/advance pk>, 'disbursed_amount'?, 'payment_method'?,
        'reference_no'?, 'remarks'?, 'erp_*'?, 'cheque'?}, ...]``; ``data`` carries the
        batch-wide defaults each item falls back to — the method, the account, the cheque
        book, the date.

        **All or nothing.** The whole thing runs in one transaction and the ERP call is one
        request producing one voucher, so a refusal rolls back every disbursement row with
        it. That is the only honest shape available: the voucher is a single entry, and an
        entry is either written or it is not, so there is no way to let ninety-nine succeed
        and one fail without the ledger disagreeing with HRM about the ninety-nine.

        Returns ``(disbursements, erp_response)``.
        """
        data = data or {}
        if not items:
            raise ValidationError("Select at least one approved item to disburse.")

        default_date = data.get('disbursement_date') or timezone.localdate()
        batch_cheque = data.get('cheque') or {}
        acting = self._acting_employee()

        # Taken up front and in pk order, so two overlapping batches queue rather than
        # deadlock. The reads below then see whatever the earlier batch committed.
        parent_ids = [item.get('id') or item.get('pk') for item in items]
        list(
            self.parent_model.objects.select_for_update()
            .filter(pk__in=[parent_id for parent_id in parent_ids if parent_id])
            .order_by('pk').values_list('pk', flat=True)
        )

        company = None
        rows = []
        for position, item in enumerate(items, start=1):
            parent_id = item.get('id') or item.get('pk')
            if not parent_id:
                raise ValidationError(f"Item {position} of this batch names no {self.label}.")

            parent = self._get_parent(parent_id)
            if parent.status not in self.disbursable_statuses:
                raise ValidationError(
                    f"This {self.label} ({parent.pk}) is {parent.status}. Only an approved "
                    f"{self.label} can be disbursed, so the batch was not paid out."
                )
            self.assert_disbursable(parent)

            parent_company = self.parent_company(parent)
            if company is None:
                company = parent_company
            elif company.pk != parent_company.pk:
                # One voucher belongs to one company's ledger. Mixing them would either post
                # into the wrong books or fail deep inside ERP with a message about a company
                # snapshot, which is nobody's idea of an explanation.
                raise ValidationError(
                    "Every item in a batch must belong to the same company; this selection "
                    "spans more than one."
                )

            rows.append((parent, item))

        disbursements = []
        for parent, item in rows:
            disbursements.append(self._build_disbursement(
                parent, item, data, default_date, batch_cheque, acting,
            ))

        pages = [d._cheque_leaf_id for d in disbursements if hasattr(d, '_cheque_leaf_id')]
        if len(pages) != len(set(pages)):
            raise ValidationError(
                "The same cheque page was chosen for more than one person. Each cheque "
                "needs a page of its own."
            )

        payload = {
            'company_reference_id': str(company.pk),
            'disbursement_date': str(default_date),
            'reference': data.get('reference_no') or '',
            'payment_method': str(data.get('payment_method') or 'BANK').upper(),
            'erp_bank_account_id': str(data.get('erp_bank_account_id') or '') or None,
            'erp_cash_account_id': str(data.get('erp_cash_account_id') or '') or None,
            'cheque': {
                'cheque_book_id': str(batch_cheque.get('cheque_book_id') or '') or None,
                'is_post_dated': bool(batch_cheque.get('is_post_dated')),
            },
            'submitted_by_employee_id': getattr(acting, 'employee_id', '') or '',
            'items': [
                self._disbursement_payload(parent, disbursement, standalone=False)
                for (parent, _), disbursement in zip(rows, disbursements)
            ],
        }

        response = self.erp_post_batch(ERPAccountingClient(), payload)
        record_posted_batch(
            source_type=self.source_type, response=response, company=company,
        )

        # What ERP created for each of them — the cheque, the bank movement — so the UI can
        # link to the instrument rather than only to the voucher that says one exists.
        by_id = {str(row.get('id')): row for row in (response.get('items') or [])}
        for disbursement in disbursements:
            self._record_erp_instruments(disbursement, by_id.get(str(disbursement.pk), {}))

        # Only after ERP has the voucher, and in the same transaction, so a failure above
        # takes every disbursement row and every status change back with it.
        for parent, _ in rows:
            self.refresh_parent_totals(parent)
            parent.status = self.status_after_disburse(parent)
            parent.save()

        self.audit_logger.log_action(
            request=self.request, action='CREATE',
            model_name=self.model.__name__, record_id=str(response.get('journal_entry_id')),
            changes={
                'action': 'DISBURSE_BATCH',
                'count': len(disbursements),
                'ids': [str(d.pk) for d in disbursements],
                'voucher_no': response.get('voucher_no'),
                'voucher_status': response.get('status'),
                'disbursement_date': str(default_date),
            },
        )
        return disbursements, response

    def _build_disbursement(self, parent, item, data, default_date, batch_cheque, acting):
        """
        One validated, saved disbursement row from a batch item and the batch's defaults.

        The precedence is the same one ``DisbursementInstruction`` applies to salary: what
        the item says, then what the batch says. Amount defaults to the whole outstanding
        amount, which is what almost every disbursement is.
        """
        amount = self._clean_amount(item.get('disbursed_amount'), parent)
        method = str(
            item.get('payment_method') or data.get('payment_method') or 'BANK'
        ).upper()
        disbursement_date = item.get('disbursement_date') or default_date
        cheque = {**batch_cheque, **(item.get('cheque') or {})}

        disbursement = self.model(
            **{self.parent_field: parent},
            disbursed_amount=amount,
            disbursement_date=disbursement_date,
            payment_method=method,
            reference_no=item.get('reference_no') or data.get('reference_no') or '',
            remarks=item.get('remarks') or data.get('remarks') or '',
            disbursed_by=acting,

            erp_bank_account_id=str(
                item.get('erp_bank_account_id') or data.get('erp_bank_account_id') or ''),
            erp_cash_account_id=str(
                item.get('erp_cash_account_id') or data.get('erp_cash_account_id') or ''),
            erp_cost_center_id=str(
                item.get('erp_cost_center_id') or data.get('erp_cost_center_id') or ''),
            erp_project_id=str(
                item.get('erp_project_id') or data.get('erp_project_id') or ''),

            cheque_book_id=str(cheque.get('cheque_book_id') or ''),
            cheque_number=str(cheque.get('cheque_number') or ''),
            cheque_date=(
                cheque.get('cheque_date') or disbursement_date if method == 'CHEQUE'
                else None
            ),
            payee_name=str(cheque.get('payee_name') or ''),
            is_post_dated=bool(cheque.get('is_post_dated')) if method == 'CHEQUE' else False,
        )
        disbursement.full_clean(exclude=[self.parent_field])
        disbursement.save()
        # The item's own page only: a page on the batch-wide cheque would put everyone on it.
        self._choose_cheque_page(disbursement, item.get('cheque') or {})
        return disbursement

    @staticmethod
    def _choose_cheque_page(disbursement, cheque):
        """
        Carry the chosen cheque page to the ERP payload.

        Not stored: it only matters while posting, and the number of the cheque ERP wrote is
        recorded afterwards. Without one ERP takes the book's next free page.
        """
        page = str(cheque.get('cheque_leaf_id') or '').strip()
        if page and disbursement.payment_method == 'CHEQUE':
            disbursement._cheque_leaf_id = page

    def _record_erp_instruments(self, disbursement, response):
        """Store the ids of whatever ERP created for this method, if anything."""
        fields = []
        cheque_id = response.get('cheque_id')
        if cheque_id:
            disbursement.erp_cheque_id = str(cheque_id)
            fields.append('erp_cheque_id')
            # ERP takes the number off the next free leaf when none was named, so what came
            # back is the authority on what the cheque is actually numbered.
            if response.get('cheque_number'):
                disbursement.cheque_number = str(response['cheque_number'])
                fields.append('cheque_number')

        bank_txn_id = response.get('bank_transaction_id')
        if bank_txn_id:
            disbursement.erp_bank_transaction_id = str(bank_txn_id)
            fields.append('erp_bank_transaction_id')

        if fields:
            disbursement.save(update_fields=fields + ['updated_at'])

    @transaction.atomic
    def void_disbursement(self, pk, data):
        """
        Undo a disbursement: reverse the voucher, void the row, return the parent to APPROVED.

        Refused once recovery has started, because payroll has by then credited the
        receivable this voucher debited. Reversing only the disbursement would leave the
        employee's sub-ledger showing a repayment against a loan that was never paid out.

        **A batch voucher comes off whole.** A disbursement paid in a batch shares its voucher
        with the rest of that batch, and a voucher cannot be partly reversed. So the voucher
        is addressed by its journal entry — ERP keys a batch voucher on a digest of its
        members, and asking for it by this disbursement's id used to find nothing — and the
        void is refused while the voucher still pays anyone else, unless the caller sends
        ``void_siblings``: then every disbursement on that voucher is voided with it, in this
        one transaction, and each parent is returned to APPROVED as its own totals allow.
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

        # It goes on the reversing voucher and the audit trail; a void nobody explained is
        # the one an auditor asks about.
        reason = str(data.get('reason') or '').strip()
        if not reason:
            raise ValidationError("Give a reason for voiding this disbursement.")

        self._refuse_if_recovered(parent)

        reference = get_reference(self.source_type, disbursement.pk)
        journal_entry_id = getattr(reference, 'journal_entry_id', '') or ''
        siblings = self._voucher_siblings(disbursement, journal_entry_id)
        if siblings and not _truthy(data.get('void_siblings')):
            shown = ', '.join(
                f"{getattr(sibling, self.parent_field).employee_id} "
                f"({sibling.disbursed_amount})"
                for sibling in siblings[:5]
            )
            if len(siblings) > 5:
                shown += f' and {len(siblings) - 5} more'
            voucher_no = getattr(reference, 'voucher_no', '') or journal_entry_id
            raise SharedVoucherRefusal(
                f"This disbursement was paid on voucher {voucher_no} together with "
                f"{len(siblings)} other disbursement(s): {shown}. A voucher is reversed "
                f"whole, so voiding this one voids them all.",
                voucher_no=voucher_no,
                siblings=[self._sibling_summary(sibling) for sibling in siblings],
            )
        for sibling in siblings:
            self._refuse_if_recovered(getattr(sibling, self.parent_field))

        response = ERPAccountingClient().reverse_voucher(
            company_reference_id=self.parent_company(parent).pk,
            source_type=self.source_type,
            # By journal entry where HRM knows it: the only name a batch voucher answers
            # to, and the same voucher as the per-object key names for a single one.
            hrm_object_id=None if journal_entry_id else disbursement.pk,
            journal_entry_id=journal_entry_id or None,
            reversal_date=data.get('reversal_date'),
            reason=reason,
            # Free the key so a corrected disbursement of the same loan can post again —
            # voiding exists precisely because the first one was wrong.
            release_key=True,
        )

        for voided in [disbursement, *siblings]:
            record_reversed(
                source_type=self.source_type, source_id=voided.pk,
                response=response, reason=reason,
            )
            voided.status = self.model.STATUS_VOIDED
            voided.save(update_fields=['status', 'updated_at'])

            voided_parent = getattr(voided, self.parent_field)
            self.refresh_parent_totals(voided_parent)
            voided_parent.status = self.status_after_void(voided_parent)
            voided_parent.save()

        self.audit_logger.log_action(
            request=self.request, action='UPDATE',
            model_name=self.model.__name__, record_id=str(disbursement.pk),
            changes={
                'action': 'VOID_DISBURSEMENT',
                'outcome': response.get('outcome'),
                'reversed_by_voucher_no': response.get('voucher_no'),
                # What became of the instrument. A voided cheque disbursement whose cheque
                # is still live is the case worth being loud about, so it goes in the audit
                # trail as well as back to the caller.
                'cheques_unwound': response.get('cheques_unwound') or [],
                'bank_transactions_unwound': response.get('bank_transactions_unwound') or [],
                'needs_attention': response.get('needs_attention') or [],
                'voided_with_it': [str(sibling.pk) for sibling in siblings],
                'reason': reason,
            },
        )
        return disbursement, {
            **response, 'voided_with_it': [str(sibling.pk) for sibling in siblings],
        }

    def _refuse_if_recovered(self, parent):
        recovered = Decimal(getattr(parent, self.recovered_field) or 0)
        if recovered > ZERO:
            raise ValidationError(
                f"{recovered} has already been recovered from this {self.label} through "
                f"payroll, so its disbursement cannot be voided. Reverse the payroll run "
                f"that took the recovery first."
            )

    def _sibling_summary(self, sibling):
        """What the confirm step shows about another disbursement on the same voucher."""
        parent = getattr(sibling, self.parent_field)
        return {
            'disbursement_id': sibling.pk,
            'parent_id': parent.pk,
            'employee_id': parent.employee.employee_id,
            'employee_name': parent.employee.employee_full_name(),
            'amount': str(sibling.disbursed_amount),
            'disbursement_date': str(sibling.disbursement_date),
        }

    def _voucher_siblings(self, disbursement, journal_entry_id):
        """The other live disbursements a shared (batch) voucher pays."""
        if not journal_entry_id:
            return []
        from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
            references_for_journal_entry,
        )
        sibling_ids = [
            source_id for source_id in (
                references_for_journal_entry(journal_entry_id)
                .filter(source_type=self.source_type)
                .values_list('source_id', flat=True)
            )
            if str(source_id) != str(disbursement.pk)
        ]
        if not sibling_ids:
            return []
        return list(
            self.model.objects
            .select_related(self.parent_field, f'{self.parent_field}__employee')
            .filter(pk__in=sibling_ids, status=self.model.STATUS_POSTED)
            .order_by('pk')
        )

    def fetch_disbursements(self, pk):
        """
        Every disbursement against one loan or advance, with its voucher and its instrument.

        The instrument fields are what let the UI say *how* the money went rather than only
        that it did — a cheque number someone can look up, a bank transaction the treasury
        module can be opened at. A row showing only an amount and a voucher cannot answer
        "which cheque was that?", which is the question actually asked.
        """
        parent = self._get_parent(pk)
        disbursements = list(self.model.objects.filter(**{self.parent_field: parent}))
        references = {
            disbursement.pk: get_reference(self.source_type, disbursement.pk)
            for disbursement in disbursements
        }
        # Re-read the vouchers from ERP before showing them. A disbursement voucher is
        # raised SUBMITTED and posted later by finance, in ERP, with nothing sent back; the
        # payroll run page already refreshed its own vouchers this way, and nothing did it
        # for loans and advances, so their vouchers read "awaiting posting" indefinitely.
        # Never raises — an unreachable ERP just leaves the stored status.
        refresh_statuses(
            [reference for reference in references.values() if reference],
            company=self.parent_company(parent),
        )
        rows = []
        for disbursement in disbursements:
            reference = references[disbursement.pk]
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

                # How it was paid, and what that produced in ERP.
                'erp_bank_account_id': disbursement.erp_bank_account_id or None,
                'erp_cash_account_id': disbursement.erp_cash_account_id or None,
                'cheque_number': disbursement.cheque_number or None,
                'cheque_date': (
                    str(disbursement.cheque_date) if disbursement.cheque_date else None
                ),
                'is_post_dated': disbursement.is_post_dated,
                'payee_name': disbursement.payee_name or None,
                'erp_cheque_id': disbursement.erp_cheque_id or None,
                'erp_bank_transaction_id': disbursement.erp_bank_transaction_id or None,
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
        response = self.erp_post(
            ERPAccountingClient(), self._disbursement_payload(parent, disbursement),
        )
        record_posted(
            source_type=self.source_type, source_id=disbursement.pk,
            response=response, company=self.parent_company(parent),
        )
        return response

    def _disbursement_payload(self, parent, disbursement, *, standalone=True):
        """
        Everything ERP needs to post one disbursement.

        ``standalone`` distinguishes the two callers. A single disbursement is its own
        request and carries the company; a member of a batch is one entry in a list, and
        repeating the company on each of two hundred items would invite them to disagree.
        """
        cheque = {
            'cheque_book_id': disbursement.cheque_book_id or None,
            'cheque_number': disbursement.cheque_number or None,
            'cheque_date': (
                str(disbursement.cheque_date) if disbursement.cheque_date else None
            ),
            'payee_name': disbursement.payee_name or '',
            'is_post_dated': disbursement.is_post_dated,
        }
        leaf_id = getattr(disbursement, '_cheque_leaf_id', None)
        if leaf_id:
            cheque['cheque_leaf_id'] = leaf_id
        payload = {
            self.id_key: str(disbursement.pk),
            # The loan or advance itself. The disbursement is what the voucher keys on, but
            # it has no page of its own — this is what ERP's source link sends a reader to.
            'hrm_parent_id': str(parent.pk),
            'employee_id': parent.employee_id,
            'amount': str(disbursement.disbursed_amount),
            'disbursement_date': str(disbursement.disbursement_date),
            'reference': disbursement.reference_no or str(disbursement.pk),
            # Who disbursed it — ERP's voucher submitter, and who its approval chain
            # notifies once the voucher is posted.
            'submitted_by_employee_id': getattr(
                disbursement.disbursed_by, 'employee_id', '') or '',

            # The mechanism. ERP reads whichever of these its method needs and ignores the
            # rest, so sending them all keeps the branching in one place — ERP's — rather
            # than duplicated here.
            'payment_method': disbursement.payment_method,
            'erp_bank_account_id': disbursement.erp_bank_account_id or None,
            'erp_cash_account_id': disbursement.erp_cash_account_id or None,
            'erp_cost_center_id': disbursement.erp_cost_center_id or None,
            'erp_project_id': disbursement.erp_project_id or None,
            'cheque': cheque,
        }
        if standalone:
            payload['company_reference_id'] = str(self.parent_company(parent).pk)
        return payload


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

    def erp_post_batch(self, client, payload):
        return client.post_loan_disbursement_batch(payload)


class AdvanceDisbursementUtilsBase(DisbursementUtilsBase):
    """Advance half of the contract."""

    parent_field = 'advance'
    amount_field = 'advance_amount'
    recovered_field = 'total_recovered'
    source_type = ERPVoucherReference.SOURCE_EMP_ADV_DISB
    id_key = 'advance_disbursement_id'
    label = 'salary advance'

    # DISBURSED is out: it means the whole amount has been paid.
    disbursable_statuses = ('APPROVED', 'PARTIALLY_DISBURSED')

    def refresh_parent_totals(self, parent):
        # Payroll recovers a part-paid advance only up to this, and a change to it is what
        # flags an already-calculated run as stale (payroll_sync tracks the field).
        parent.disbursed_amount = self._posted_total(parent)

    def status_after_disburse(self, parent):
        return 'DISBURSED' if self.outstanding_to_disburse(parent) <= ZERO else 'PARTIALLY_DISBURSED'

    def status_after_void(self, parent):
        if self._posted_total(parent) == ZERO:
            return 'APPROVED'
        return 'PARTIALLY_DISBURSED' if self.outstanding_to_disburse(parent) > ZERO else parent.status

    def erp_post(self, client, payload):
        return client.post_advance_disbursement(payload)

    def assert_disbursable(self, parent):
        # These checks guard the decision to pay the advance at all, which the first payment
        # made. Applying them to later parts would strand the balance: payroll skips a part-paid
        # advance, so its period's salary can be paid before the advance is finished, and it
        # could then never reach DISBURSED or be recovered.
        #
        # Except one: once the period's payroll is approved, nothing more of it is disbursed
        # as an advance - the remainder is converted to a salary payment instead, which is
        # what keeps it from being stranded. See utils_advance_conversion.
        from service_payroll.utils.utils_salary_advance.utils_advance_conversion import (
            approved_run_reason,
        )
        reason = approved_run_reason(parent)
        if reason:
            raise ValidationError(reason)

        if parent.status == 'PARTIALLY_DISBURSED':
            return

        from service_payroll.utils.utils_salary_advance.utils_advance_salary_paid import (
            salary_paid_reason,
        )

        reason = salary_paid_reason(parent)
        if reason:
            raise ValidationError(reason)

        # Basic-salary cap only: deterministic and cheap. Net pay was checked at approval,
        # and attendance moving after approval must not strand money already approved.
        from service_payroll.utils.utils_salary_advance.utils_advance_headroom import (
            AdvanceHeadroom, is_capped_advance,
        )
        from service_payroll.utils.utils_emergency_advance_payout.rules import uncapped
        if is_capped_advance(parent) and not uncapped(parent):
            refusal = AdvanceHeadroom(
                parent.employee, parent.recovery_start_period, exclude_pk=parent.pk,
            ).refusal(parent.advance_amount, check_net=False)
            if refusal:
                raise ValidationError(refusal)

    def erp_post_batch(self, client, payload):
        return client.post_advance_disbursement_batch(payload)
