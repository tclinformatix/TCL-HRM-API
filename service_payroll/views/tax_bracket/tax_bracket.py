from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from manage_permissions.manage_permission_decorators import require_permission
from service_payroll.models import TaxBracket
from service_payroll.utils._utils_tax.utils_tax_bracket import TaxBracketUtil
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class TaxBracketViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @property
    def tax_utils(self):
        return TaxBracketUtil(self.request)

    # Every action below used to answer `except Exception` with a 500. Three of the four
    # things that actually go wrong here are the caller's doing, not the server's: a
    # missing `company_id`, a bracket whose max is below its min, and a company the user
    # may not touch — all raised as DRF ValidationError, all reported as 500, so the
    # frontend threw the message away and showed "server error" instead of the field.
    # A bracket id that does not exist is a 404, not a 500 either.
    @staticmethod
    def _error_response(exc, prefix):
        if isinstance(exc, ValidationError):
            return Response({'error': f'{prefix}: {flatten_error(exc)}'},
                            status=status.HTTP_400_BAD_REQUEST)
        if isinstance(exc, (Http404, TaxBracket.DoesNotExist)):
            return Response({'error': 'Tax bracket not found.'},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({'error': f'{prefix}: {flatten_error(exc)}'},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['tax-brackets'],['view'])
    @action(detail=False, methods=['get'])
    def utils(self, request):
        try:
            return Response(self.tax_utils.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'Failed to fetch tax brackets')

    @require_permission(['tax-brackets'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        try:
            return Response(self.tax_utils.fetch_all(), status=status.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'Failed to fetch tax brackets')

    @require_permission(['tax-brackets'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_tax_bracket(self, request, pk=None):
        """Fetch a single tax bracket by ID"""
        try:
            return Response(self.tax_utils.detail(pk), status=status.HTTP_200_OK)
        except (Http404, TaxBracket.DoesNotExist):
            return Response({'error': f"Tax bracket '{pk}' does not exist."},
                            status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return self._error_response(e, 'Failed to fetch tax bracket')

    @require_permission(['tax-brackets'],['create'])
    @action(detail=False, methods=['post'])
    def create_tax_bracket(self, request):
        try:
            return Response(self.tax_utils.create(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return self._error_response(e, 'Failed to create tax bracket')

    @require_permission(['tax-brackets'],['update'])
    @action(detail=True, methods=['patch'])
    def update_tax_bracket(self, request, pk=None):
        try:
            return Response(self.tax_utils.update(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return self._error_response(e, 'Failed to update tax bracket')

    @require_permission(['tax-brackets'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_tax_bracket(self, request, pk=None):
        try:
            return Response(self.tax_utils.delete(pk), status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return self._error_response(e, 'Failed to delete tax bracket')

    @require_permission(['tax-brackets'],['audit-view'])
    @action(detail=True, methods=['get'])
    def get_tax_bracket_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.TaxBracket', company='company', model_name='TaxBracket',record_id=pk,label='Tax Bracket')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching tax bracket history: {flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['tax-brackets'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_tax_bracket_model_history(self, request):
        try:
            from service_payroll.models import TaxBracket
            history = get_model_history(TaxBracket,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f"Error fetching tax bracket model history: {flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)
