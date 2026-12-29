"""
The settlement request: raising it, sending it for approval, and closing it.

One class for both audiences. ``own=True`` is the employee acting on their own loans; every
lookup goes through :meth:`_loans`, which is where that and the company and location scope
are enforced.
"""

import logging
import mimetypes
import os

from django.db import transaction
from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from employee.models import EmployeeBasicInformation
from signatory_bridge.client import ERPSignatoryClient
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import EmployeeLoan, LoanSettlement, LoanSettlementAttachment

from . import arrears, receipts
from .quote import (
    ZERO, build_quote, company_method, quote_for_settlement, undisbursed_amount,
)
from .signatory_handler import TASK_TYPE

logger = logging.getLogger(__name__)

NAME_FIELDS = ('loan__employee__employee_first_name', 'loan__employee__employee_middle_name',
               'loan__employee__employee_last_name')


def _truthy(value):
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _choice(value, choices, label, default):
    value = str(value or default).upper()
    if value not in dict(choices):
        raise ValidationError(f'{label} is not valid.')
    return value


class LoanSettlementUtils(AuditLogMixin):

    def __init__(self, request, own=False):
        self.request = request
        self.own = own
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(request)

    # ------------------------------------------------------------------ scope

    def _loans(self):
        loans = EmployeeLoan.objects.select_related(
            'employee__employee_company', 'employee__employee_department',
            'employee__employee_designation', 'loan_type')
        if self.own:
            return loans.filter(employee__employee_id=self.request.user.username)
        return loans.filter(employee__employee_company__in=self.companies,
                            employee__employee_working_location__in=self.locations)

    def _settlements(self):
        return LoanSettlement.objects.select_related(
            'loan__employee__employee_company', 'loan__employee__employee_department',
            'loan__employee__employee_designation', 'loan__loan_type',
            'created_by', 'approved_by',
        ).filter(loan__in=self._loans().order_by().values('pk'))

    def _get_loan(self, pk):
        loan = self._loans().filter(pk=pk).first() if str(pk or '').isdigit() else None
        if loan is None:
            raise ValidationError('Loan not found.')
        return loan

    def get(self, pk):
        settlement = (
            self._settlements().filter(pk=pk).first() if str(pk or '').isdigit() else None)
        if settlement is None:
            raise ValidationError('Loan settlement not found.')
        return settlement

    def _locked(self, pk):
        """The settlement, scope-checked, with its loan and itself locked."""
        self.get(pk)
        _, settlement = receipts.lock_loan_and_settlement(pk)
        return settlement

    def actor(self):
        return EmployeeBasicInformation.objects.filter(
            employee_id=self.request.user.username).first()

    def _audit(self, action, settlement, operation, **changes):
        self.log_action(self.request, action, 'LoanSettlement', str(settlement.pk),
                        changes=changes or None, operation=operation)

    # ------------------------------------------------------------------ reads

    def fetch_all(self):
        from service_payroll.serializers import LoanSettlementListSerializer
        params = self.request.query_params
        queryset = self._settlements()
        if not self.own:
            company_id = params.get('company_id')
            if company_id:
                PrivateUserData.can_action(self.request, company_id)
                queryset = queryset.filter(loan__employee__employee_company_id=company_id)
        for param, lookup in (
            ('loan_id', 'loan_id'), ('settlement_type', 'settlement_type'),
            ('employee_id', 'loan__employee__employee_id'),
            ('loan_type_id', 'loan__loan_type_id'),
            ('location_id', 'loan__employee__employee_working_location_id'),
            ('department_id', 'loan__employee__employee_department_id'),
            ('date_from', 'settlement_date__gte'), ('date_to', 'settlement_date__lte'),
        ):
            if params.get(param):
                queryset = queryset.filter(**{lookup: params[param]})
        statuses = [value for value in (params.get('status') or '').split(',') if value]
        if statuses:
            queryset = queryset.filter(status__in=statuses)
        search = (params.get('search') or '').strip()
        if search:
            queryset = NameSearch.annotate(queryset, name_fields=NAME_FIELDS).filter(
                NameSearch.build_q(search)
                | Q(loan__employee__employee_id__icontains=search)
                | Q(loan__loan_type__loan_name__icontains=search))
        queryset = queryset.order_by('-created_at', '-pk')

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        return paginator.get_paginated_response(LoanSettlementListSerializer(
            page, many=True, context=self._context()).data)

    def _context(self, **extra):
        return {'request': self.request, 'own': self.own, **extra}

    def serialize(self, settlement, just_changed=False):
        from service_payroll.serializers import LoanSettlementDetailSerializer
        fresh = self.get(settlement.pk)
        return LoanSettlementDetailSerializer(
            fresh, context=self._context(all_false=just_changed)).data

    def quote(self):
        """What a settlement of a loan would cost, for the form. Writes nothing."""
        params = self.request.query_params
        on_date = receipts.clean_date(params.get('date'), 'Payment date', timezone.localdate())
        if params.get('settlement_id'):
            # What may be received on it that day, at the terms it was approved on.
            return quote_for_settlement(self.get(params['settlement_id']), on_date).as_dict()
        loan = self._get_loan(params.get('loan_id'))
        kind = _choice(params.get('settlement_type'), LoanSettlement.TYPE_CHOICES,
                       'Settlement type', LoanSettlement.TYPE_FULL)
        waive = _truthy(params.get('waive_interest')) and not self.own
        full = build_quote(loan, on_date, waive_interest=waive)
        data = full.as_dict() if kind == LoanSettlement.TYPE_FULL else build_quote(
            loan, on_date, settlement_type=kind).as_dict()
        undisbursed = undisbursed_amount(loan)
        open_settlement = loan.settlements.filter(
            status__in=LoanSettlement.OPEN_STATUSES).first()
        data.update({
            'loan_id': loan.pk,
            'loan_status': loan.status,
            'full_payoff': str(full.payoff),
            'arrears': str(arrears.owed(loan)),
            'installment_amount': str(loan.installment_amount),
            'can_settle': (loan.status in EmployeeLoan.RECOVERABLE_STATUSES
                           and loan.remaining_balance > ZERO),
            'undisbursed': str(undisbursed),
            'open_settlement_id': open_settlement.pk if open_settlement else None,
        })
        return data

    # --------------------------------------------------------------- requests

    def _fill(self, settlement, data):
        """Read the form onto ``settlement`` and check it makes sense for the loan today."""
        loan = settlement.loan
        settlement.settlement_type = _choice(
            data.get('settlement_type', settlement.settlement_type),
            LoanSettlement.TYPE_CHOICES, 'Settlement type', LoanSettlement.TYPE_FULL)
        settlement.reschedule_option = _choice(
            data.get('reschedule_option', settlement.reschedule_option),
            LoanSettlement.RESCHEDULE_CHOICES, 'Repayment choice', LoanSettlement.FINISH_SOONER)
        method = data.get('preferred_payment_method', settlement.preferred_payment_method)
        settlement.preferred_payment_method = _choice(
            method, LoanSettlement.PAYMENT_METHOD_CHOICES, 'Payment method', '') if method else ''
        settlement.settlement_date = receipts.clean_date(
            data.get('settlement_date', settlement.settlement_date), 'Payment date')
        settlement.reason = str(data.get('reason', settlement.reason) or '').strip()
        if not self.own:
            settlement.remarks = str(data.get('remarks', settlement.remarks) or '').strip()
            settlement.waive_interest = settlement.is_full and _truthy(
                data.get('waive_interest', settlement.waive_interest))
            settlement.waiver_reason = str(
                data.get('waiver_reason', settlement.waiver_reason) or '').strip()
            if not settlement.waive_interest:
                settlement.waiver_reason = ''
            elif not settlement.waiver_reason:
                raise ValidationError('Give a reason for waiving the interest.')
        elif not settlement.is_full:
            settlement.waive_interest, settlement.waiver_reason = False, ''

        if settlement.settlement_date < loan.loan_date:
            raise ValidationError('The payment date is before the loan was given.')
        if settlement.is_full:
            settlement.reschedule_option = LoanSettlement.FINISH_SOONER
        else:
            settlement.amount = receipts.clean_amount(data.get('amount', settlement.amount))
        self._price(settlement)

    def _price(self, settlement):
        """Refuse what cannot be collected, and put today's figure on a full settlement."""
        loan = settlement.loan
        if loan.status not in EmployeeLoan.RECOVERABLE_STATUSES or loan.remaining_balance <= ZERO:
            raise ValidationError(
                f'Only a loan that has been paid out and is still owed can be settled. This '
                f'one is {loan.get_status_display().lower()}.')
        settlement.interest_method = company_method(loan)
        payoff = build_quote(loan, settlement.settlement_date,
                             interest_method=settlement.interest_method,
                             waive_interest=settlement.waive_interest).payoff
        undisbursed = undisbursed_amount(loan)
        if settlement.is_full:
            if undisbursed > ZERO:
                raise ValidationError(
                    f'{undisbursed} of this loan has not been paid out yet, so it cannot be '
                    f'settled in full. Make a part payment instead.')
            settlement.amount = payoff
            return
        if settlement.amount >= payoff:
            raise ValidationError(
                f'{settlement.amount} would pay the whole loan ({payoff}). Choose "Settle in '
                f'Full" instead.')
        if undisbursed > ZERO and settlement.amount > loan.remaining_balance - undisbursed:
            raise ValidationError(
                f'Only {loan.remaining_balance - undisbursed} has been paid out and is still '
                f'owed on this loan.')

    @transaction.atomic
    def create(self):
        data = self.request.data
        loan_id = self._get_loan(data.get('loan')).pk
        loan = (EmployeeLoan.objects.select_for_update(of=('self',))
                .select_related('employee__employee_company', 'loan_type').get(pk=loan_id))
        existing = loan.settlements.filter(status__in=LoanSettlement.OPEN_STATUSES).first()
        if existing:
            raise ValidationError(
                f'This loan already has an open settlement (#{existing.pk}, '
                f'{existing.get_status_display().lower()}). Finish or cancel it first.')
        actor = self.actor()
        settlement = LoanSettlement(loan=loan, created_by=actor, updated_by=actor)
        self._fill(settlement, data)
        settlement.save()
        self._audit('CREATE', settlement, 'Raised a loan settlement', loan=loan.pk,
                    settlement_type=settlement.settlement_type, amount=str(settlement.amount))
        return self.serialize(settlement, just_changed=True)

    @transaction.atomic
    def update(self, pk):
        settlement = self._locked(pk)
        self._require(settlement, ('DRAFT',), 'changed')
        before = {'settlement_type': settlement.settlement_type, 'amount': str(settlement.amount)}
        self._fill(settlement, self.request.data)
        settlement.updated_by = self.actor()
        settlement.save()
        self._audit('UPDATE', settlement, 'Changed a loan settlement', before=before,
                    settlement_type=settlement.settlement_type, amount=str(settlement.amount))
        return self.serialize(settlement, just_changed=True)

    @transaction.atomic
    def delete(self, pk):
        settlement = self._locked(pk)
        self._require(settlement, ('DRAFT',), 'deleted')
        files = [(item.file.storage, item.file.name) for item in settlement.attachments.all()]
        self._audit('DELETE', settlement, 'Deleted a loan settlement', loan=settlement.loan_id,
                    amount=str(settlement.amount))
        settlement.delete()
        transaction.on_commit(lambda: _delete_files(files))
        return {'message': 'Loan settlement deleted.'}

    @transaction.atomic
    def submit(self, pk):
        settlement = self._locked(pk)
        self._require(settlement, ('DRAFT',), 'submitted')
        self._price(settlement)
        settlement.status = LoanSettlement.STATUS_PENDING
        settlement.submitted_at = timezone.now()
        settlement.updated_by = self.actor()
        settlement.save()
        self._audit('UPDATE', settlement, 'Submitted a loan settlement for approval',
                    amount=str(settlement.amount))
        self._push_erp_signatory(settlement)
        return self.serialize(settlement, just_changed=True)

    @transaction.atomic
    def cancel(self, pk):
        settlement = self._locked(pk)
        allowed = ('PENDING',) if self.own else ('PENDING', 'APPROVED')
        self._require(settlement, allowed, 'cancelled')
        reason = str(self.request.data.get('reason') or '').strip()
        if not self.own and not reason:
            raise ValidationError('Give a reason for cancelling this settlement.')
        settlement.close_reason = reason or 'Cancelled by the employee.'
        return self._close(settlement, LoanSettlement.STATUS_CANCELLED,
                           'Cancelled a loan settlement')

    @transaction.atomic
    def close_short(self, pk):
        """Stop expecting the rest. What arrived stands; payroll collects what is left."""
        settlement = self._locked(pk)
        self._require(settlement, ('PARTIALLY_RECEIVED',), 'closed')
        reason = str(self.request.data.get('reason') or '').strip()
        if not reason:
            raise ValidationError('Give a reason for closing this settlement early.')
        settlement.close_reason = reason
        settlement.closed_short = True
        return self._close(settlement, LoanSettlement.STATUS_COMPLETED,
                           'Closed a loan settlement with less than requested')

    def _close(self, settlement, status, operation):
        settlement.status = status
        settlement.closed_at = timezone.now()
        settlement.closed_by = settlement.updated_by = self.actor()
        settlement.save()
        self._audit('UPDATE', settlement, operation, reason=settlement.close_reason)
        return self.serialize(settlement, just_changed=True)

    @staticmethod
    def _require(settlement, statuses, verb):
        if settlement.status not in statuses:
            raise ValidationError(
                f'This settlement is {settlement.get_status_display().lower()}, so it cannot '
                f'be {verb}.')

    # ------------------------------------------------------------------ money

    def receive(self, pk):
        self.get(pk)
        user = self.request.user
        actor = self.actor()
        receipt, response = receipts.receive(
            pk, self.request.data, actor,
            submitted_by_name=actor.employee_full_name() if actor else user.get_username())
        self._audit('UPDATE', receipt.settlement, 'Recorded a loan payment',
                    receipt=receipt.pk, amount=str(receipt.amount),
                    principal=str(receipt.principal_amount),
                    interest=str(receipt.interest_amount),
                    payment_method=receipt.payment_method,
                    voucher_no=response.get('voucher_no'))
        return self.serialize(receipt.settlement, just_changed=True)

    def void_receipt(self, pk, receipt_id):
        if not self.get(pk).receipts.filter(pk=receipt_id).exists():
            raise ValidationError('Payment not found on this settlement.')
        receipt, response = receipts.void(
            receipt_id, self.request.data.get('reason'), self.actor())
        self._audit('UPDATE', receipt.settlement, 'Voided a loan payment',
                    receipt=receipt.pk, amount=str(receipt.amount), reason=receipt.void_reason,
                    outcome=response.get('outcome'))
        data = self.serialize(receipt.settlement, just_changed=True)
        # A cheque or bank entry ERP could not undo by itself.
        data['needs_attention'] = response.get('needs_attention') or []
        return data

    # ------------------------------------------------------------------ proof

    def add_attachments(self, pk):
        settlement = self.get(pk)
        if settlement.status not in LoanSettlement.OPEN_STATUSES:
            raise ValidationError('This settlement is closed, so proof can no longer be added.')
        files = self.request.FILES.getlist('files') or self.request.FILES.getlist('file')
        if not files:
            raise ValidationError('Choose a file to upload.')
        if settlement.attachments.count() + len(files) > LoanSettlementAttachment.MAX_FILES:
            raise ValidationError(
                f'A settlement can carry {LoanSettlementAttachment.MAX_FILES} files at most.')
        for file in files:
            extension = os.path.splitext(file.name)[1].lstrip('.').lower()
            if extension not in LoanSettlementAttachment.ALLOWED_EXTENSIONS:
                raise ValidationError(f'{file.name}: only PDF, JPG and PNG files are accepted.')
            if file.size > LoanSettlementAttachment.MAX_BYTES:
                raise ValidationError(f'{file.name} is larger than 10 MB.')
            if not _looks_like(file, extension):
                raise ValidationError(f'{file.name} is not a valid {extension.upper()} file.')
        actor = self.actor()
        with transaction.atomic():
            for file in files:
                LoanSettlementAttachment.objects.create(
                    settlement=settlement, file=file, original_filename=file.name[:255],
                    file_size=file.size, uploaded_by=actor)
            self._audit('UPDATE', settlement, 'Added proof of payment',
                        files=[file.name for file in files])
        return self.serialize(settlement)

    def _attachment(self, pk, attachment_id):
        attachment = self.get(pk).attachments.filter(pk=attachment_id).first()
        if attachment is None:
            raise ValidationError('File not found.')
        return attachment

    @transaction.atomic
    def delete_attachment(self, pk, attachment_id):
        settlement = self._locked(pk)
        attachment = self._attachment(pk, attachment_id)
        # From approval on, someone may already have relied on it.
        self._require(settlement, ('DRAFT', 'PENDING'), 'changed')
        stored = [(attachment.file.storage, attachment.file.name)]
        self._audit('UPDATE', settlement, 'Removed proof of payment',
                    file=attachment.original_filename)
        attachment.delete()
        transaction.on_commit(lambda: _delete_files(stored))
        return self.serialize(settlement)

    def download_attachment(self, pk, attachment_id):
        attachment = self._attachment(pk, attachment_id)
        name = attachment.original_filename.replace('"', '')
        response = FileResponse(
            attachment.file.open('rb'), filename=name,
            content_type=mimetypes.guess_type(name)[0] or 'application/octet-stream')
        response['Cache-Control'] = 'no-store'
        response['X-Content-Type-Options'] = 'nosniff'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    # --------------------------------------------------------------- approval

    def _push_erp_signatory(self, settlement):
        loan = settlement.loan
        employee = loan.employee
        client = ERPSignatoryClient()

        def ids(people):
            return [person.employee_id for person in people or [] if person.pk != employee.pk]

        try:
            client.create_approvals(
                replace_stale=True,
                task_type=TASK_TYPE, hrm_object_id=settlement.pk,
                company_id=employee.employee_company_id,
                submitter_employee_id=employee.employee_id,
                line_manager_employee_ids=ids(loan._get_line_managers(employee)),
                department_head_employee_ids=ids(loan._get_department_heads(employee)),
                project_manager_employee_ids=ids(loan._get_project_managers(employee)),
                status='pending',
                payload={
                    'employee_name': employee.employee_full_name(),
                    'settlement_amount': str(settlement.amount),
                    'settlement_type': settlement.get_settlement_type_display(),
                    'loan': loan.loan_type.loan_name,
                    'reason': settlement.reason,
                },
            )
        except Exception as e:
            logger.exception('Failed to push loan settlement %s to ERP signatory', settlement.pk)
            raise ValidationError(f'Error routing to signatory engine: {flatten_error(e)}')


_SIGNATURES = {'pdf': b'%PDF', 'png': b'\x89PNG', 'jpg': b'\xff\xd8\xff', 'jpeg': b'\xff\xd8\xff'}


def _looks_like(file, extension):
    """The content matches the name: these are shown back to Finance in a browser."""
    file.seek(0)
    head = file.read(8)
    file.seek(0)
    return head.startswith(_SIGNATURES[extension])


def _delete_files(files):
    for storage, name in files:
        try:
            storage.delete(name)
        except Exception:
            logger.exception('Could not delete stored file %s', name)
