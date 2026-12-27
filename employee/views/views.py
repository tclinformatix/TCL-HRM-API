from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.contrib.auth import get_user_model
from ..models import EmployeeBasicInformation
from ..serializers import EmployeeBasicInformationSerializer
from ..audit_utils import AuditLogMixin
from business_company.models import Company
from system_manager.utils.private_user_data import PrivateUserData
User=get_user_model()
from manage_permissions.manage_permission_decorators import require_permission


class EmployeeBasicInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee basic information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
    
    # Still called by the Generate Documents and Payroll Signatory pages. Remove it once
    # both read their employees from their own `utils`.
    @require_permission(['generate-documents','payroll-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employees"""
        queryset = self.get_queryset(request)
        company_id = request.query_params.get('company_id')

        if company_id:
            try:
                company = Company.objects.get(pk=company_id)
                queryset = queryset.filter(employee_company=company).order_by('employee_id')
            except:
                queryset = queryset.order_by('employee_id')
                pass

        serializer = EmployeeBasicInformationSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeBasicInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
