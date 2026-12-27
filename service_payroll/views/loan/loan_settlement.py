from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from system_manager.utils.error_handler import flatten_error

from ...utils._utils_erp_accounting.utils_lookup_proxy import LoanSettlementERPLookupMixin
from ...utils._utils_loan.settlement.workflow import LoanSettlementUtils

FEATURE = ['loan-repayments']
#: Either of the features the employee's own loan pages are opened with.
OWN_FEATURES = ['employee-loan-request', 'my-loans']


class _SettlementViewSet(viewsets.ViewSet):
    """What both audiences share. Each action is declared on the subclass, because
    ``require_permission`` records its features when the class is defined."""

    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    own = False

    def _run(self, request, method, *args, code=status.HTTP_200_OK):
        try:
            return Response(
                getattr(LoanSettlementUtils(request, own=self.own), method)(*args), status=code)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    def _fetch(self, request, pk):
        def read(utils):
            return utils.serialize(utils.get(pk))
        try:
            return Response(read(LoanSettlementUtils(request, own=self.own)))
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    def _download(self, request, pk, attachment_id):
        try:
            return LoanSettlementUtils(request, own=self.own).download_attachment(pk, attachment_id)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)


class LoanSettlementViewSet(LoanSettlementERPLookupMixin, _SettlementViewSet):
    """HR and Finance. ``receive`` and ``void`` move money and are granted apart from the
    rest, so the person who raises a settlement need not be the one who confirms it."""

    @require_permission(FEATURE, ['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        return self._run(request, 'fetch_all')

    @require_permission(FEATURE, ['view'])
    @action(detail=False, methods=['get'])
    def quote(self, request):
        return self._run(request, 'quote')

    @require_permission(FEATURE, ['view'])
    @action(detail=True, methods=['get'])
    def fetch(self, request, pk=None):
        return self._fetch(request, pk)

    @require_permission(FEATURE, ['create'])
    @action(detail=False, methods=['post'])
    def create_settlement(self, request):
        return self._run(request, 'create', code=status.HTTP_201_CREATED)

    @require_permission(FEATURE, ['update'])
    @action(detail=True, methods=['patch'])
    def update_settlement(self, request, pk=None):
        return self._run(request, 'update', pk)

    @require_permission(FEATURE, ['delete'])
    @action(detail=True, methods=['delete'])
    def delete_settlement(self, request, pk=None):
        return self._run(request, 'delete', pk)

    @require_permission(FEATURE, ['submit'])
    @action(detail=True, methods=['post'])
    def submit(self, request, pk=None):
        return self._run(request, 'submit', pk)

    @require_permission(FEATURE, ['update'])
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        return self._run(request, 'cancel', pk)

    @require_permission(FEATURE, ['receive'])
    @action(detail=True, methods=['post'])
    def receive(self, request, pk=None):
        return self._run(request, 'receive', pk)

    @require_permission(FEATURE, ['void'])
    @action(detail=True, methods=['post'])
    def void_receipt(self, request, pk=None, receipt_id=None):
        return self._run(request, 'void_receipt', pk, receipt_id)

    @require_permission(FEATURE, ['receive'])
    @action(detail=True, methods=['post'])
    def close_short(self, request, pk=None):
        return self._run(request, 'close_short', pk)

    @require_permission(FEATURE, ['create', 'update', 'receive'])
    @action(detail=True, methods=['post'])
    def add_attachments(self, request, pk=None):
        return self._run(request, 'add_attachments', pk)

    @require_permission(FEATURE, ['view'])
    @action(detail=True, methods=['get'])
    def download_attachment(self, request, pk=None, attachment_id=None):
        return self._download(request, pk, attachment_id)

    @require_permission(FEATURE, ['update'])
    @action(detail=True, methods=['delete'])
    def delete_attachment(self, request, pk=None, attachment_id=None):
        return self._run(request, 'delete_attachment', pk, attachment_id)

    @require_permission(FEATURE, ['audit-view'])
    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        try:
            return Response(scoped_instance_history(
                request, 'service_payroll.LoanSettlement', pk, 'LoanSettlement',
                'Loan Settlement', company='loan__employee__employee_company',
                location='loan__employee__employee_working_location'))
        except HistoryNotFound as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)


class MyLoanSettlementViewSet(_SettlementViewSet):
    """An employee settling their own loan. They never record money received."""

    own = True

    @require_permission(OWN_FEATURES, ['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        return self._run(request, 'fetch_all')

    @require_permission(OWN_FEATURES, ['view'])
    @action(detail=False, methods=['get'])
    def quote(self, request):
        return self._run(request, 'quote')

    @require_permission(OWN_FEATURES, ['view'])
    @action(detail=True, methods=['get'])
    def fetch(self, request, pk=None):
        return self._fetch(request, pk)

    @require_permission(OWN_FEATURES, ['create'])
    @action(detail=False, methods=['post'])
    def create_settlement(self, request):
        return self._run(request, 'create', code=status.HTTP_201_CREATED)

    @require_permission(OWN_FEATURES, ['update'])
    @action(detail=True, methods=['patch'])
    def update_settlement(self, request, pk=None):
        return self._run(request, 'update', pk)

    @require_permission(OWN_FEATURES, ['delete'])
    @action(detail=True, methods=['delete'])
    def delete_settlement(self, request, pk=None):
        return self._run(request, 'delete', pk)

    @require_permission(OWN_FEATURES, ['submit'])
    @action(detail=True, methods=['post'])
    def submit(self, request, pk=None):
        return self._run(request, 'submit', pk)

    # No separate "cancel" grant: whoever may send their own request may take it back.
    @require_permission(OWN_FEATURES, ['submit'])
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        return self._run(request, 'cancel', pk)

    @require_permission(OWN_FEATURES, ['create', 'update'])
    @action(detail=True, methods=['post'])
    def add_attachments(self, request, pk=None):
        return self._run(request, 'add_attachments', pk)

    @require_permission(OWN_FEATURES, ['view'])
    @action(detail=True, methods=['get'])
    def download_attachment(self, request, pk=None, attachment_id=None):
        return self._download(request, pk, attachment_id)

    @require_permission(OWN_FEATURES, ['update'])
    @action(detail=True, methods=['delete'])
    def delete_attachment(self, request, pk=None, attachment_id=None):
        return self._run(request, 'delete_attachment', pk, attachment_id)
