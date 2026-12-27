"""
The ERP pickers a disbursement modal needs, proxied through HRM.

Choosing how to pay someone means choosing *what* to pay them from, and every one of those
lists lives in ERP: bank accounts, cash floats, cheque books, cost centers. HRM cannot hold
copies — a cheque book with no leaves left is only knowable where the leaves are consumed —
so it asks, and passes the answer through.

These are mixins rather than functions copied into each viewset because loan, salary advance
and payroll all need the same lists, and the salary-advance module has already been through
the consequence of hand-copying disbursement plumbing once: its routes silently 404'd for a
release. One definition, three viewsets, no drift.

Two mixins, not one, because the lists are shared but the permission is not — see
:class:`ERPLookupProxyBase`.

**Permission is checked twice, deliberately.** ``require_permission`` says the caller may
disburse at all; ``PrivateUserData.can_action`` says they may act for *this company*.
Neither implies the other, and a picker that leaked another company's bank accounts would be
a data breach dressed as a dropdown.

The feature list on the disbursement decorator names both modules, and ``require_permission``
passes if the caller holds any of them. That is the honest gate there: these lists are the
same lists whichever module is asking, and someone who may disburse a loan is not learning
anything new by seeing them from the advance screen.

Read failures surface as 400 carrying ERP's own message rather than being swallowed. That
message is written to be acted on ("Tag it with a Chart of Accounts entry"), and a picker
that comes back mysteriously empty is the most common way a user concludes a feature is
broken.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)

#: Both disbursing modules. Held in one place so adding a third never means hunting for
#: four decorators.
DISBURSING_FEATURES = ['loan-management', 'salary-advance-management']

#: Who may pay a payroll run: the disbursement page's feature, or run management, where
#: paying lived before that page existed. Mirrors ``DISBURSEMENT_FEATURES`` in
#: ``utils_payroll_disbursement``.
PAYROLL_PAYING_FEATURES = ['payroll-disbursement', 'payroll-run-management']


class ERPLookupProxyBase:
    """
    The company check and error handling every one of these pickers needs.

    Split from the mixins below because the *lists* are shared but the *gate* is not: a loan
    disbursement is gated on ``disburse``, while paying a payroll run is gated on the
    ``mark-as-pay`` permission that has always guarded it. ``require_permission`` records its
    arguments at import time, so a subclass cannot vary the gate by overriding an attribute —
    each gate has to be written on its own decorated method. What is worth sharing is
    everything under them, which is this.
    """

    def _company_id(self, request):
        """The company these lists are for, checked against what the caller may act on."""
        company_id = request.query_params.get('company_id')
        if not company_id:
            raise DjangoValidationError('company_id is required')
        PrivateUserData.can_action(request, company_id)
        return company_id

    def _proxy(self, request, fetch):
        try:
            return Response(fetch(self._company_id(request)), status=status.HTTP_200_OK)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── the lists themselves, gate-free ─────────────────────────────────────
    # Each is one line of intent plus the query parameter that narrows it. The decorated
    # actions below are thin on purpose: what differs between the two mixins is the
    # permission, and nothing else should have to be written twice to say so.

    def _bank_accounts(self, request):
        """
        Bank accounts salary may be paid from — proxies ERP, which owns the list.

        Only accounts with a tagged ledger account come back, so an account that cannot
        be posted to is absent at the moment of choosing rather than a failure at the
        moment of paying.
        """
        return self._proxy(request, lambda cid: ERPAccountingClient().bank_accounts(cid))

    def _cash_accounts(self, request):
        """Cash floats this may be paid out of — proxies ERP, which owns the list."""
        return self._proxy(request, lambda cid: ERPAccountingClient().cash_accounts(cid))

    def _cheque_books(self, request):
        """
        Cheque books with leaves left, optionally narrowed to one bank account.

        Narrowing matters: a cheque is drawn on the account its book belongs to, so
        offering books from other accounts invites a cheque that cannot be written.
        """
        bank_account_id = request.query_params.get('bank_account_id')
        return self._proxy(
            request,
            lambda cid: ERPAccountingClient().cheque_books(cid, bank_account_id),
        )

    def _cheque_leaves(self, request):
        """The free pages of one cheque book, so the disburser can choose the page."""
        cheque_book_id = request.query_params.get('cheque_book_id')
        return self._proxy(
            request,
            lambda cid: ERPAccountingClient().cheque_leaves(cid, cheque_book_id),
        )

    def _cost_centers(self, request):
        """Cost centers and their projects, optionally for one working location."""
        location_reference_id = request.query_params.get('location_reference_id')
        return self._proxy(
            request,
            lambda cid: ERPAccountingClient().cost_centers(cid, location_reference_id),
        )

    def _config_status(self, request):
        """
        Whether ERP can accept a posting for this company at all, and what is missing.

        Read before the disburse button is offered, so an unmapped account or a batch of
        employees with no cost center surfaces during setup rather than at the moment of
        paying someone.
        """
        return self._proxy(request, lambda cid: ERPAccountingClient().config_status(cid))


class ERPDisbursementLookupMixin(ERPLookupProxyBase):
    """The pickers, gated on ``disburse``. Loan and salary advance."""

    @require_permission(DISBURSING_FEATURES, ['disburse'])
    @action(detail=False, methods=['get'], url_path='erp-bank-accounts')
    def erp_bank_accounts(self, request):
        return self._bank_accounts(request)

    @require_permission(DISBURSING_FEATURES, ['disburse'])
    @action(detail=False, methods=['get'], url_path='erp-cash-accounts')
    def erp_cash_accounts(self, request):
        return self._cash_accounts(request)

    @require_permission(DISBURSING_FEATURES, ['disburse'])
    @action(detail=False, methods=['get'], url_path='erp-cheque-books')
    def erp_cheque_books(self, request):
        return self._cheque_books(request)

    @require_permission(DISBURSING_FEATURES, ['disburse'])
    @action(detail=False, methods=['get'], url_path='erp-cheque-leaves')
    def erp_cheque_leaves(self, request):
        return self._cheque_leaves(request)

    @require_permission(DISBURSING_FEATURES, ['disburse'])
    @action(detail=False, methods=['get'], url_path='erp-cost-centers')
    def erp_cost_centers(self, request):
        return self._cost_centers(request)

    @require_permission(DISBURSING_FEATURES, ['disburse'])
    @action(detail=False, methods=['get'], url_path='erp-config-status')
    def erp_config_status(self, request):
        return self._config_status(request)


class LoanSettlementERPLookupMixin(ERPLookupProxyBase):
    """The accounts money may be received into, gated on recording a loan payment."""

    @require_permission(['loan-repayments'], ['receive'])
    @action(detail=False, methods=['get'], url_path='erp-bank-accounts')
    def erp_bank_accounts(self, request):
        return self._bank_accounts(request)

    @require_permission(['loan-repayments'], ['receive'])
    @action(detail=False, methods=['get'], url_path='erp-cash-accounts')
    def erp_cash_accounts(self, request):
        return self._cash_accounts(request)

    @require_permission(['loan-repayments'], ['receive'])
    @action(detail=False, methods=['get'], url_path='erp-cost-centers')
    def erp_cost_centers(self, request):
        return self._cost_centers(request)

    @require_permission(['loan-repayments'], ['receive'])
    @action(detail=False, methods=['get'], url_path='erp-config-status')
    def erp_config_status(self, request):
        return self._config_status(request)


class PayrollERPLookupMixin(ERPLookupProxyBase):
    """
    The same pickers for the payroll run screen, gated on ``mark-as-pay``.

    ``mark-as-pay`` rather than ``disburse`` because it is the permission that already
    guards ``mark_as_paid`` — the action these lists exist to feed. Introducing a second
    permission for the pickers would mean everyone who can pay a payroll suddenly facing
    empty dropdowns until an administrator granted them something new to do what they could
    already do.

    Open to ``payroll-disbursement`` as well — the Payroll Disbursement page's feature — for
    the same reason in reverse: a disburser granted only that page must not face empty
    dropdowns either.
    """

    @require_permission(PAYROLL_PAYING_FEATURES, ['mark-as-pay'])
    @action(detail=False, methods=['get'], url_path='erp-bank-accounts')
    def erp_bank_accounts(self, request):
        return self._bank_accounts(request)

    @require_permission(PAYROLL_PAYING_FEATURES, ['mark-as-pay'])
    @action(detail=False, methods=['get'], url_path='erp-cash-accounts')
    def erp_cash_accounts(self, request):
        return self._cash_accounts(request)

    @require_permission(PAYROLL_PAYING_FEATURES, ['mark-as-pay'])
    @action(detail=False, methods=['get'], url_path='erp-cheque-books')
    def erp_cheque_books(self, request):
        return self._cheque_books(request)

    @require_permission(PAYROLL_PAYING_FEATURES, ['mark-as-pay'])
    @action(detail=False, methods=['get'], url_path='erp-cheque-leaves')
    def erp_cheque_leaves(self, request):
        return self._cheque_leaves(request)

    @require_permission(PAYROLL_PAYING_FEATURES, ['mark-as-pay'])
    @action(detail=False, methods=['get'], url_path='erp-cost-centers')
    def erp_cost_centers(self, request):
        return self._cost_centers(request)
