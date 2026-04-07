from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status as STATUS
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from ...utils.leave.agentic_leave_utils import AgenticLeaveUtils

class AgenticLeaveViewSet(AuditLogMixin, viewsets.ViewSet):
    
    permission_classes = [IsAuthenticated]

    @action(detail=False,methods=['post'],url_path='company-leave-policies')
    def fetch_company_leave_policies(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            company_leave_policies = agentic_leave_util.get_company_leave_policies()
            return Response({'company_leave_policies':company_leave_policies},status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False,methods=['post'],url_path='employee-leave-type')
    def fetch_employee_leave_type(self,request):
        try:
            agentic_leave_util = AgenticLeaveUtils(request)
            employee_leave_balance = agentic_leave_util.get_employee_leave_balance()
            return Response({'leave_balances':employee_leave_balance},status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)