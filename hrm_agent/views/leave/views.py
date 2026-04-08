from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status as STATUS
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from ...utils.leave.agentic_leave_utils import AgenticLeaveUtils

class AgenticLeaveViewSet(AuditLogMixin, viewsets.ViewSet):
    
    permission_classes = [IsAuthenticated]

    @action(detail=False,methods=['POST'],url_path='company-leave-policies')
    def fetch_company_leave_policies(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            company_leave_policies = agentic_leave_util.get_company_leave_policies()
            return Response({'company_leave_policies':company_leave_policies},status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False,methods=['POST'],url_path='employee-leave-type')
    def fetch_employee_leave_type(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            employee_leave_balance = agentic_leave_util.get_employee_leave_balance()
            return Response({'leave_balances':employee_leave_balance},status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['POST'],url_path='fetch-employee-leave-requests')
    def fetch_employee_leave_requests(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            fetch_employee_leave_request = agentic_leave_util.fetch_employee_leave_requests()
            return Response({'fetch_employee_leave_request':fetch_employee_leave_request},status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['POST'],url_path='employee-leave-request')
    def create_employee_leave_request(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            employee_leave_request = agentic_leave_util.employee_leave_request()
            return Response({'employee_leave_request':employee_leave_request},status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False,methods=['PATCH'],url_path='update-employee-leave-request')
    def update_employee_leave_request(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            update_employee_leave_request = agentic_leave_util.update_employee_leave_request()
            return Response({'update_employee_leave_request ':update_employee_leave_request },status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False,methods=['DELETE'],url_path='cancel-employee-leave-request')
    def cancel_employee_leave_request(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            cancel_employee_leave_request = agentic_leave_util.cancel_employee_leave_request()
            return Response({'cancel_employee_leave_request ':cancel_employee_leave_request },status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)