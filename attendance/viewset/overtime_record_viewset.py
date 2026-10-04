from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_overtime.utils_overtime_records import OvertimeRecordsUtils
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

class OvertimeRecordViewSet(viewsets.ViewSet):

    permission_classes=[IsAuthenticated]

    @property
    def overtime_record_utils(self):
        return OvertimeRecordsUtils(self.request)

    @require_permission(['overtime-record'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.overtime_record_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all')
    def fetch_all(self, request):
        try:
            return Response(self.overtime_record_utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['view'])
    @action(detail=True, methods=['GET'], url_path='detail')
    def get_details(self, request,pk=None):
        try:
            return Response(self.overtime_record_utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_record(self, request):
        try:
            return Response(self.overtime_record_utils.create(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['update'])
    @action(detail=True, methods=['PATCH'], url_path='update')
    def update_record(self, request,pk=None):
        try:
            return Response(self.overtime_record_utils.update(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_record(self, request,pk=None):
        try:
            return Response(self.overtime_record_utils.delete(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['approve'])
    @action(detail=True, methods=['PATCH'], url_path='approve')
    def approve_or_reject(self, request,pk=None):
        try:
            return Response(self.overtime_record_utils.approve_or_reject_record(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-record'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.OvertimeRecord', company='employee__employee_company', location='employee__employee_working_location', model_name='OvertimeRecord',record_id=pk,label='Overtime Record')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['overtime-record'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from service_payroll.models import OvertimeRecord
            history = get_model_history(OvertimeRecord,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching overtime record model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )