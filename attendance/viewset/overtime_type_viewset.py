from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_overtime.utils_overtime_type import OvertimeTypeUtils
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

class OvertimeTypeViewSet(viewsets.ViewSet):

    permission_classes=[IsAuthenticated]

    @property
    def overtime_type_utils(self):
        return OvertimeTypeUtils(self.request)

    @require_permission(['overtime-type'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.overtime_type_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-type'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all')
    def fetch(self, request):
        try:
            return Response(self.overtime_type_utils.fetch_overtime_types(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-type'],['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_overtime_type(self, request):
        try:
            return Response(self.overtime_type_utils.create_overtime_type(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-type'],['update'])
    @action(detail=True, methods=['PATCH'], url_path='update')
    def update_overtime_type(self, request,pk=None):
        try:
            return Response(self.overtime_type_utils.update_overtime_type(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-type'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_overtime_type(self, request,pk=None):
        try:
            return Response(self.overtime_type_utils.delete_overtime_type(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-type'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.OvertimeType', company='company', model_name='OvertimeType',record_id=pk,label='Overtime Type')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['overtime-type'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from service_payroll.models import OvertimeType
            history = get_model_history(OvertimeType,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching overtime type model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )