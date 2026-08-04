from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from manage_permissions.manage_permission_decorators import require_permission
from service_payroll.utils._utils_tax.utils_tax_bracket import TaxBracketUtil
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history


class TaxBracketViewSet(viewsets.ViewSet):
   
    permission_classes = [IsAuthenticated]

    @property
    def tax_utils(self):
        return TaxBracketUtil(self.request)

    @require_permission(['tax-brackets'],['view'])
    @action(detail=False, methods=['get'])
    def utils(self, request):
        try:
            return Response(self.tax_utils.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to fetch tax brackets: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['tax-brackets'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        try:
            return Response(self.tax_utils.fetch_all(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to fetch tax brackets: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['tax-brackets'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_tax_bracket(self, request, pk=None):
        """Fetch a single tax bracket by ID"""
        try:
            return Response(self.tax_utils.detail(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Tax bracket not found: {flatten_error(e)}'},status=status.HTTP_404_NOT_FOUND)

    @require_permission(['tax-brackets'],['create'])
    @action(detail=False, methods=['post'])
    def create_tax_bracket(self, request):
        try:
            return Response(self.tax_utils.create(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': f'Failed to create tax bracket: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['tax-brackets'],['update'])
    @action(detail=True, methods=['patch'])
    def update_tax_bracket(self, request, pk=None):
        try:
            return Response(self.tax_utils.update(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to update tax bracket: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['tax-brackets'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_tax_bracket(self, request, pk=None):
        try:
            return Response(self.tax_utils.delete(pk), status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response(
                {'error': f'Failed to delete tax bracket: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-brackets'],['audit-view'])
    @action(detail=True, methods=['get'])
    def get_tax_bracket_history(self, request, pk=None):
        try:
            history = get_instance_history(model_name='TaxBracket',record_id=pk,label='Tax Bracket')
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching tax bracket history: {flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['tax-brackets'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_tax_bracket_model_history(self, request):
        try:
            search = request.query_params.get('search')
            history = get_model_history(model_name='TaxBracket',request=request,search=search)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f"Error fetching tax bracket model history: {flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)