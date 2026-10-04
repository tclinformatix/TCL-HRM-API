from datetime import datetime
from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from system_manager.utils.error_handler import flatten_error
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_regularization.utils_employee_regularization import EmployeeRegularizationUtils
from rest_framework.response import Response
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class EmployeeRegularizationViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated] 

    @property
    def employee_regularization_utils(self):
        return EmployeeRegularizationUtils(self.request)

    @require_permission(['attendance-regularization'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils',url_name='utils')
    def utils(self,request):
        try:
            return Response(self.employee_regularization_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all',url_name='fetch-all')
    def fetch_all(self,request):
        try:
            return Response(self.employee_regularization_utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization'],['view'])
    @action(detail=True, methods=['GET'], url_path='details',url_name='details')
    def get_detail_(self,request,pk=None):
        try:
            return Response(self.employee_regularization_utils.details(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; without this the
            # blanket handler below turned "no such request" into 400.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization'],['update'])
    @action(detail=True, methods=['PATCH'], url_path='update',url_name='update')
    def update_regularization(self,request,pk=None):
        try:
            return Response(self.employee_regularization_utils.update_regularization(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; without this the
            # blanket handler below turned "no such request" into 400.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'attendance.AttendanceRegularizationRequest', company='employee__employee_company', location='employee__employee_working_location', model_name='AttendanceRegularizationRequest',record_id=pk,label='Attendance Regularization Request')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['attendance-regularization'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from attendance.models import AttendanceRegularizationRequest
            history = get_model_history(AttendanceRegularizationRequest,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching attendance regularization request model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    