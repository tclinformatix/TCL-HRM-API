from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_attendance_settings.utils_attendance_settings import AttendanceSettingsUtils
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

class AttendanceSettingsViewSet(viewsets.ViewSet):

    permission_classes=[IsAuthenticated]

    @property
    def attendance_settings_utils(self):
        return AttendanceSettingsUtils(self.request)

    @require_permission(['attendance-settings'],['view'])
    @action(detail=False, methods=['get'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.attendance_settings_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-settings'],['view'])
    @action(detail=False, methods=['get'], url_path='get-attendance-settings')
    def fetch_attendance_setting(self, request):
        try:
            return Response(self.attendance_settings_utils.fetch_company_attendance_settings(),status=status.HTTP_200_OK)
        except NotFound as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['attendance-settings'],['create'])
    @action(detail=False, methods=['post'], url_path='create')
    def create_attendance_settings(self, request):
        """Create new attendance settings for a company."""
        try:
            return Response(self.attendance_settings_utils.create_attendance_settings(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['attendance-settings'],['update'])
    @action(detail=True, methods=['patch'], url_path='update')
    def update_attendance_settings(self, request, pk=None):
        try:
            return Response(self.attendance_settings_utils.update_attendance_settings(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; letting the blanket
            # handler below catch that turned "no such settings" into 400, so a caller
            # could not tell a missing record from a malformed request.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['attendance-settings'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete')
    def delete_attendance_settings(self, request, pk=None):
        try:
            return Response(self.attendance_settings_utils.delete_attendance_settings(pk),status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response(
                {"error": flatten_error(e)},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-settings'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'attendance.AttendanceSettings', company='company', model_name='AttendanceSettings',record_id=pk,label='Attendance Settings')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['attendance-settings'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from attendance.models import AttendanceSettings
            history = get_model_history(AttendanceSettings,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching attendance settings model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )