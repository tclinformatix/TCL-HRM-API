from django.http import Http404
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from ..models import WorkShift
from ..serializers.workshift_serializer import WorkShiftSerializer
from ..utils.utils_workshift.utils_workshift import WorkShiftUtils
from system_manager.utils.audit_history_utils import get_model_history,get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

class WorkShiftViewSet(viewsets.GenericViewSet):

    permission_classes = [IsAuthenticated]

    @property
    def work_shift_utils(self):
        return WorkShiftUtils(self.request)

    @require_permission(['workshifts'],['view'])
    @action(detail=False, methods=['get'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.work_shift_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # Called by Add Employee and the employee profile, not by the work shift page.
    @require_permission(['employee-list','add-employee'],['view'])
    @action(detail=False, methods=['get'], url_path='get-workshifts')
    def list_workshifts(self, request):
        """List all work shifts with optional filtering."""
        try:
            # Get query parameters for filtering
            company_id = request.query_params.get('company')
            department_id = request.query_params.get('department')
            location_id = request.query_params.get('location')
            is_night_shift = request.query_params.get('is_night_shift')
            
            # Start with workshifts
            company_ids, _ = PrivateUserData._get_user_company_and_location(
                request=request, only_id=True
            )
            queryset = WorkShift.objects.filter(company__id__in=company_ids).distinct()
            
            # Apply filters if provided
            if company_id:
                queryset = queryset.filter(company__id=company_id)
            if department_id:
                queryset = queryset.filter(department__id=department_id)
            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if is_night_shift is not None:
                is_night = is_night_shift.lower() in ['true', '1', 'yes', 'y']
                queryset = queryset.filter(is_night_shift=is_night)
            
            # Serialize data
            serializer = WorkShiftSerializer(queryset, many=True)
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['workshifts'],['view'])
    @action(detail=False, methods=['get'], url_path='fetch-all')
    def fetch_all(self, request):
        try:
            return Response(self.work_shift_utils.fetch_workshifts(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
    @require_permission(['workshifts'],['view'])
    @action(detail=True, methods=['get'], url_path='details')
    def details(self, request,pk=None):
        try:
            return Response(self.work_shift_utils.detail(pk),status=status.HTTP_200_OK)
        except Http404:
            # The util looks the row up with get_object_or_404. Catching that below
            # reported a missing workshift as 400, leaving a caller unable to tell
            # "no such shift" from "your request was malformed".
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['workshifts'],['view'])
    @action(detail=True, methods=['get'], url_path='fetch-workshift-employees')
    def fetch_employees_in_workshift(self, request,pk=None):
        try:
            return Response(self.work_shift_utils.fetch_employees_in_workshift(pk),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['workshifts'],['create'])
    @action(detail=False, methods=['post'], url_path='create')
    def create_workshift(self, request):
        try:
            return Response(self.work_shift_utils.create(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['workshifts'],['update'])
    @action(detail=True, methods=['patch'], url_path='update')
    def update_workshift(self, request, pk=None):
        try:
            return Response(self.work_shift_utils.update(pk),status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['workshifts'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete')
    def delete_workshift(self, request, pk=None):
        try:
            return Response(self.work_shift_utils.delete(pk),status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['workshifts'],['view'])
    @action(detail=False,methods=['GET'],url_path='fetch-employees-workschedule')
    def fetch_employees_workschedule(self,request):
        try:
            return Response(self.work_shift_utils.fetch_employees_workschedule(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['workshifts'],['update'])
    @action(detail=False,methods=['PUT'],url_path='bulk-employee-workshift')
    def bulk_employee_workshift(self,request):
        try:
            return Response(self.work_shift_utils.bulk_employee_workshift(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['workshifts'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'attendance.WorkShift', company='company', location='location', model_name='WorkShift',record_id=pk,label='Work Shift')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['workshifts'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from attendance.models import WorkShift
            history = get_model_history(WorkShift,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching work shift model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )