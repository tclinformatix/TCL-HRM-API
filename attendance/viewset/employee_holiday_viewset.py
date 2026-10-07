from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil
from rest_framework.response import Response
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_model_history,get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

class EmployeeSpecificHolidayViewset(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @property
    def employee_specific_holiday_utils(self):
        return EmployeeSpecificHolidayUtil(self.request)

    @require_permission(['employee-specific-holiday'],['view'])
    @action(detail=False,methods=['get'],url_path='utils')
    def utils(self,request):

        try:
            fetched_utils = self.employee_specific_holiday_utils.fetch_utils()
            return Response(fetched_utils,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':flatten_error(e)})

    @require_permission(['employee-specific-holiday'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-employee-specific-holidays')
    def fetch_employee_specific_holidays(self,request):
        try:
            fetched_data = self.employee_specific_holiday_utils.fetch_all_employee_specific_holidays()
            return Response(fetched_data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error':flatten_error(e)})

    @require_permission(['employee-specific-holiday'],['create'])
    @action(detail=False,methods=['post'],url_path='create-employee-specific-holidays')
    def create_employee_specific_holiday(self,request):
        try:
            created_data = self.employee_specific_holiday_utils.create_employee_specific_holidays()
            return Response(created_data,status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error':flatten_error(e)})

    @require_permission(['employee-specific-holiday'],['update'])
    @action(detail=True,methods=['patch'],url_path='update-employee-specific-holidays')
    def update_employee_specific_holiday(self,request,pk=None):
        try:
            updated_data = self.employee_specific_holiday_utils.update_employee_specific_holidays(pk)
            return Response(updated_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':flatten_error(e)})

    @require_permission(['employee-specific-holiday'],['delete'])
    @action(detail=True,methods=['delete'],url_path='delete-employee-specific-holidays')
    def delete_employee_specific_holiday(self,request,pk=None):
        try:
            deleted = self.employee_specific_holiday_utils.delete_employee_specific_holidays(pk)
            return Response(deleted,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':flatten_error(e)})

    @require_permission(['employee-specific-holiday'],['update'])
    @action(detail=False,methods=['post'],url_path='bulk-update')
    def bulk_update(self,request):
        try:
            bulk_update = self.employee_specific_holiday_utils.bulk_update_employee_specific_holidays()
            return Response(bulk_update,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':flatten_error(e)})

    @require_permission(['employee-specific-holiday'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'employee.EmployeeSpecificHoliday', company='employee__employee_company', location='employee__employee_working_location', model_name='EmployeeSpecificHoliday',record_id=pk,label='Employee Specific Holiday')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-specific-holiday'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from employee.models import EmployeeSpecificHoliday
            history = get_model_history(EmployeeSpecificHoliday,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching employee specific holiday model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )