from ..models import EmployeeBasicInformation
from business_company.models import Company, CompanyDepartment,Designation
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from audit.utils import AuditLogMixin

class BulkEmployeeAddViewset(AuditLogMixin,viewsets.ViewSet):
    '''ViewSet for uploading and managing bulk employee add option'''
    
    permission_classes=[IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeBasicInformation.objects.select_related(
            'employee_company','employee_appointment_location','employee_working_location','employee_working_location','employee_designation'
        )
    
    @action(detail=False,methods=['get'])
    def download_template_file(self,request,company_pk=None):
        
        if company_pk is None:
            return Response(
                data={'error':"Company information is missing in the request!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # Fetch the Company Object
        company_obj=Company.objects.get(pk=company_pk)
        # Fetch All Designations of the Company - Name and Code
        all_company_designations=Designation.objects.filter(company=company_obj).values('name')
        # Fetch all department of the company - Name and Code
        all_company_departments=CompanyDepartment.objects.filter(company=company_obj).values('name','designation_code')
        
        
        return Response(
            data={'msg':"yes"},
            status=status.HTTP_200_OK
        )