import io
from datetime import datetime
from openpyxl import Workbook,load_workbook

from ..models import EmployeeBasicInformation
from utils.date_conversion import DateConversion
from business_company.models import Company,CompanyDepartment,CompanyLocation,Designation
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.http import HttpResponse
from audit.utils import AuditLogMixin

class EmployeeAllInformationDownloadViewSet(AuditLogMixin, viewsets.ViewSet):
    
    permission_classes = [IsAuthenticated]
    
    """
    ViewSet for downloading all employee information.
    This class is responsible for handling requests to download employee data.
    """
    def get_queryset(self):
        return EmployeeBasicInformation.objects.select_related(
            'employee_company','employee_appointment_location','employee_working_location','employee_designation','employee_department'
        )
    @action(detail=False, methods=['get'])
    def download_employee_all_information(self, request):
        """
        Handle GET requests to download employee information.
        """
        company_pk = request.query_params.get('company_pk')
        if company_pk is None:
            return Response(
                data={'error': "Company information is missing in the request!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Fetch the Company Object
        company_obj = Company.objects.get(pk=company_pk)
        
        # Fetch all employees of the company
        employees = self.get_queryset().filter(employee_company=company_obj).order_by('employee_id')
        
        # If Employee Status is provided, filter employees by status
        employee_status = request.query_params.get('employee_status')
        if employee_status is not None:
            if employee_status not in ['Active', 'Inactive','On Leave', 'Resigned', 'Terminated', 'Retired']:
                return Response(
                    data={'error': "Invalid employee status to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_status=employee_status)
        
        # If company location is provided, filter employees by location
        location_code = request.query_params.get('location_code')
        if location_code is not None:
            # Fetch the location object
            try:
                location = CompanyLocation.objects.get(
                    company=company_obj, location_code=location_code
                )
            except CompanyLocation.DoesNotExist:
                return Response(
                    data={'error': "Invalid location to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_working_location=location)
        
        # If department code is provided, filter employees by department
        department_code=request.query_params.get('department_code')
        if department_code is not None:
            # Fetch the department object
            try:
                department = CompanyDepartment.objects.get(
                    company=company_obj, department_code=department_code
                )
            except CompanyDepartment.DoesNotExist:
                return Response(
                    data={'error': "Invalid department to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_department=department)
        
        # If designation code is provided, filter employees by designation
        designation_code = request.query_params.get('designation_code')
        if designation_code is not None:
            # Fetch the designation object
            try:
                designation = Designation.objects.get(
                    company=company_obj, designation_code=designation_code
                )
            except Designation.DoesNotExist:
                return Response(
                    data={'error': "Invalid designation to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_designation=designation)
        
        # Create workbook
        wb= Workbook()
        
        # 1) Employee Information sheet
        ws_employee_information = wb.active
        ws_employee_information.title = 'All Employee Informations'
        headers = [
            'Employee ID', 'Employee Full Name',
            'Department Name', 'Designation Name',
            'Appointment Location', 'Working Location',
            'Hiring Date', 'Joining Date', 'Employment Status'
        ]
        ws_employee_information.append(headers)
        
        for employee in employees:
            ws_employee_information.append([
                employee.employee_id,
                employee.employee_full_name(),
                employee.employee_department.name if employee.employee_department else '',
                employee.employee_designation.title if employee.employee_designation else '',
                employee.employee_appointment_location.name if employee.employee_appointment_location else '',
                employee.employee_working_location.name if employee.employee_working_location else '',
                DateConversion.convert_to_date(employee.employee_hiring_date) if employee.employee_hiring_date else '',
                DateConversion.convert_to_date(employee.employee_joining_date) if employee.employee_joining_date else '',
                employee.employee_status if employee.employee_status else ''
            ])
        # Save in-memory buffer
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        filename = f"Employee Information - {company_obj.name} - {datetime.now().date()}.xlsx"
        
        response=HttpResponse(output,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        return response
        
        
        
        
        
        
            
        
        
        
        
        
        
        
        