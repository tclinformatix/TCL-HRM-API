from datetime import datetime
from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from system_manager.utils.error_handler import flatten_error
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_regularization.my_regularization import MyRegularizationUtils
from rest_framework.response import Response
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class MyRegularizationRequestViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated] 

    @property
    def my_regularization_request_utils(self):
        return MyRegularizationUtils(self.request)

    @require_permission(['attendance-regularization-request'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils',url_name='utils')
    def utils(self,request):
        try:
            return Response(self.my_regularization_request_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-attendance',url_name='fetch-attendance')
    def fetch_attendance(self,request):
        try:
            return Response(self.my_regularization_request_utils.fetch_attendance(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all',url_name='fetch-all')
    def fetch_all(self,request):
        try:
            return Response(self.my_regularization_request_utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['view'])
    @action(detail=True, methods=['GET'], url_path='details',url_name='details')
    def get_details(self,request,pk=None):
        try:
            return Response(self.my_regularization_request_utils.details(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; without this the
            # blanket handler below turned "no such request" into 400.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['create'])
    @action(detail=False, methods=['POST'], url_path='create',url_name='create')
    def create_request(self,request):
        try:
            return Response(self.my_regularization_request_utils.create_request(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['update'])
    @action(detail=True, methods=['PATCH'], url_path='update',url_name='update')
    def update_request(self,request,pk=None):
        try:
            return Response(self.my_regularization_request_utils.update(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; without this the
            # blanket handler below turned "no such request" into 400.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete',url_name='delete')
    def delete_request(self,request,pk=None):
        try:
            return Response(self.my_regularization_request_utils.delete_request(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; without this the
            # blanket handler below turned "no such request" into 400.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['submit'])
    @action(detail=True, methods=['PATCH'], url_path='submit',url_name='submit')
    def submit_request(self,request,pk=None):
        try:
            return Response(self.my_regularization_request_utils.submit(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util reaches for the row with get_object_or_404; without this the
            # blanket handler below turned "no such request" into 400.
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-regularization-request'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'attendance.AttendanceRegularizationRequest', owner='employee', model_name='AttendanceRegularizationRequest',record_id=pk,label='Attendance Regularization Request')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['attendance-regularization-request'],['audit-view-model'])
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