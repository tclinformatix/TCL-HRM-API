from datetime import datetime
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from system_manager.utils.error_handler import flatten_error
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_manual_attendance.utils_manual_attendance import ManualAttendanceUtils
from rest_framework.response import Response
from django.http import HttpResponse
from system_manager.utils.audit_history_utils import get_model_history,get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class ManualAttendanceViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated] 

    @property
    def manual_attendance_utils(self):
        return ManualAttendanceUtils(self.request)

    @require_permission(['manual-attendance'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils',url_name='utils')
    def utils(self,request):
        try:
            return Response(self.manual_attendance_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['view'])
    @action(detail=False, methods=['GET'], url_path='list-employees',url_name='list-employees')
    def list_employees(self,request):
        try:
            return Response(self.manual_attendance_utils.fetch_employees(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['create'])
    @action(detail=False, methods=['POST'], url_path='create',url_name='create')
    def create_attendance_record(self,request):
        try:
            return Response(self.manual_attendance_utils.create_attendance_record(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['update'])
    @action(detail=False, methods=['PATCH'], url_path='update',url_name='update')
    def update_attendance_record(self,request):
        try:
            return Response(self.manual_attendance_utils.update_attendance_record(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['update'])
    @action(detail=False, methods=['PATCH'], url_path='bulk-update',url_name='bulk-update')
    def bulk_update_attendance_record(self,request):
        try:
            return Response(self.manual_attendance_utils.bulk_update_attendance_record(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['bulk-upload'])
    @action(detail=False, methods=['GET'], url_path='download-template',url_name='download-template')
    def download_bulk_upload_template(self,request):
        try:
            output, company_name = self.manual_attendance_utils.generate_bulk_upload_template()
            filename = f"{company_name.replace(' ', '_')}_bulk_attendance_template.xlsx"
            response = HttpResponse(
                output,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['bulk-upload'])
    @action(detail=False, methods=['POST'], url_path='bulk-upload',url_name='bulk-upload')
    def bulk_upload_attendance_record(self,request):
        try:
            return Response(self.manual_attendance_utils.bulk_upload_attendance_record(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['manual-attendance'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'attendance.AttendanceRecord', company='employee__employee_company', location='employee__employee_working_location', model_name='AttendanceRecord',record_id=pk,label='Attendance Record')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['manual-attendance'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from attendance.models import AttendanceRecord
            history = get_model_history(AttendanceRecord,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching attendance record model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )



    