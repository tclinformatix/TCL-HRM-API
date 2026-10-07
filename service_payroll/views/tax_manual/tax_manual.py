from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from manage_permissions.manage_permission_decorators import require_permission
from service_payroll.utils._utils_tax.utils_tax_manual import ManualTaxUtils
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class ManualTaxViewSet(viewsets.ViewSet):
   
    permission_classes = [IsAuthenticated]

    @property
    def manual_tax_utils(self):
        return ManualTaxUtils(self.request)

    @require_permission(['manual-tax'],['view'])
    @action(detail=False, methods=['get'])
    def utils(self, request):
        try:
            return Response(self.manual_tax_utils.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to fetch manual taxes: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['manual-tax'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        try:
            return Response(self.manual_tax_utils.fetch_all(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to fetch manual taxes: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['manual-tax'],['view'])
    @action(detail=True, methods=['get'])
    def get_detail(self, request, pk=None):
        """Fetch a single manual tax by ID"""
        try:
            return Response(self.manual_tax_utils.detail(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Manual tax not found: {flatten_error(e)}'},status=status.HTTP_404_NOT_FOUND)

    @require_permission(['manual-tax'],['create'])
    @action(detail=False, methods=['post'])
    def create_manual_tax(self, request):
        try:
            return Response(self.manual_tax_utils.create(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': f'Failed to create manual tax: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['manual-tax'],['update'])
    @action(detail=True, methods=['patch'])
    def update_manual_tax(self, request, pk=None):
        try:
            return Response(self.manual_tax_utils.update(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to update manual tax: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['manual-tax'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_manual_tax(self, request, pk=None):
        try:
            return Response(self.manual_tax_utils.delete(pk), status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response(
                {'error': f'Failed to delete manual tax: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['manual-tax'],['audit-view'])
    @action(detail=True, methods=['get'])
    def get_manual_tax_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.EmployeeTax', company='company', location='employee__employee_working_location', model_name='EmployeeTax',record_id=pk,label='Employee Tax')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching manual tax history: {flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['manual-tax'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_manual_tax_model_history(self, request):
        try:
            from service_payroll.models import EmployeeTax
            history = get_model_history(EmployeeTax,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f"Error fetching manual tax model history: {flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)