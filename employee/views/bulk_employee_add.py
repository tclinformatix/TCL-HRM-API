import io
from openpyxl import Workbook

from ..models import EmployeeBasicInformation
from business_company.models import Company,CompanyDepartment,CompanyLocation,Designation
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.http import HttpResponse
from audit.utils import AuditLogMixin

class BulkEmployeeAddViewset(AuditLogMixin,viewsets.ViewSet):
    '''ViewSet for uploading and managing bulk employee add option'''
    
    permission_classes=[IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeBasicInformation.objects.select_related(
            'employee_company','employee_appointment_location','employee_working_location','employee_working_location','employee_designation'
        )
    
    @action(detail=False,methods=['get'])
    def download_template_file(self,request):
        company_pk=request.query_params.get('company_pk')
        if company_pk is None:
            return Response(
                data={'error':"Company information is missing in the request!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # Fetch the Company Object
        company_obj=Company.objects.get(pk=company_pk)
        # Fetch All Designations of the Company - Name and Code
        all_company_designations=Designation.objects.filter(company=company_obj).values('title','designation_code')
        # Fetch all department of the company - Name and Code
        all_company_departments=CompanyDepartment.objects.filter(company=company_obj).values('name','department_code')
        # Fetch all location of the company - Name and code
        all_company_location=CompanyLocation.objects.filter(company=company_obj).values('name','location_code')
        
        # Create workbook
        wb=Workbook()
        
        # 1) Template sheet
        ws = wb.active
        ws.title = 'Template - Bulk Employee Add'
        headers = [
            'employee_id','employee_first_name', 'employee_middle_name', 'employee_last_name',
            'department_code', 'designation_code',
            'appointment_location_code', 'working_location_code',
            'employee_hiring_date','employee_joining_date'
        ]
        ws.append(headers)
        
        # 2) Designations sheet
        ws_desig = wb.create_sheet('Designations')
        ws_desig.append(['Designation Code', 'Title'])
        for d in all_company_designations:
            ws_desig.append([d['designation_code'], d['title']])
        
        # 3) Departments sheet
        ws_dept = wb.create_sheet('Departments')
        ws_dept.append(['Department Code', 'Name'])
        for d in all_company_departments:
            ws_dept.append([d['department_code'], d['name']])
        
        # 4) Location Sheet
        ws_location=wb.create_sheet('Working Locations')
        ws_location.append(['Working Location Code', 'Name'])
        for d in all_company_location:
            ws_location.append([d['location_code'],d['name']])
        
        # Save in-memory buffer
        output=io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        filename=f"{company_obj.name.replace(' ','_')}_bulk_employee_add_template.xlsx"

        response=HttpResponse(output,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        return response
    
    @action(detail=False,methods=['post'])
    def bulk_add_employee(self,request):
        
        
        return Response(
            data={
                'msg':"yes"
            },status=status.HTTP_200_OK
        )

        