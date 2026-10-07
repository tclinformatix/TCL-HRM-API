from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from system_manager.utils.error_handler import flatten_error
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_holiday.utils_company_holiday import HolidayUtils
from rest_framework.response import Response
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class CompanyHolidayViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated] 

    @property
    def company_holiday_utils(self):
        return HolidayUtils(self.request)

    @require_permission(['company-holiday'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils',url_name='utils')
    def utils(self,request):
        try:
            return Response(self.company_holiday_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-holiday'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all',url_name='fetch-all')
    def fetch_all(self,request):
        try:
            return Response(self.company_holiday_utils.fetch_holidays(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-holiday'],['view'])
    @action(detail=True, methods=['GET'], url_path='details',url_name='details')
    def get_details(self,request,pk=None):
        try:
            return Response(self.company_holiday_utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-holiday'],['create'])
    @action(detail=False, methods=['POST'], url_path='create',url_name='create')
    def create_holiday(self,request):
        try:
            return Response(self.company_holiday_utils.create(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-holiday'],['update'])
    @action(detail=True, methods=['PATCH'], url_path='update',url_name='update')
    def update_holiday(self,request,pk=None):
        try:
            return Response(self.company_holiday_utils.update(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-holiday'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete',url_name='delete')
    def delete_holiday(self,request,pk=None):
        try:
            return Response(self.company_holiday_utils.delete(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-holiday'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_employee_loan_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'business_company.Holiday', company='company', location='location', model_name='Holiday',record_id=pk,label='Holiday')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching employee loan history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['company-holiday'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_employee_loan_model_history(self, request):
        try:
            from business_company.models import Holiday
            history = get_model_history(Holiday,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching holiday model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )