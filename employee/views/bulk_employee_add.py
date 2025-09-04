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
import logging
from django.contrib.auth import get_user_model
User=get_user_model()

logger = logging.getLogger(__name__)

class BulkEmployeeAddViewset(AuditLogMixin,viewsets.ViewSet):
    '''ViewSet for uploading and managing bulk employee add option'''
    
    permission_classes=[IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeBasicInformation.objects.select_related(
            'employee_company','employee_appointment_location','employee_working_location','employee_designation','employee_department'
        )
    
    @action(detail=False,methods=['get'])
    def download_template_file(self,request):

        try:
            company_pk=request.query_params.get('company_pk')
            if company_pk is None:
                return Response(
                    data={'error':"Company information is missing in the request!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            # Fetch the Company Object
            company_obj=Company.objects.get(pk=company_pk)
            # Fetch All Designations of the Company - Name and Code
            all_company_designations=Designation.objects.filter(company=company_obj).values('title','designation_code','department__name','department__location__name')
            # Fetch all department of the company - Name and Code
            all_company_departments=CompanyDepartment.objects.filter(company=company_obj).values('name','department_code','location__name')
            # Fetch all location of the company - Name and code
            all_company_location=CompanyLocation.objects.filter(company=company_obj).values('name','location_code')
            
            # Create workbook
            wb=Workbook()
            
            # 1) Template sheet
            ws = wb.active
            ws.title = 'Template - Bulk Employee Add'
            headers = [
                'Employee ID','Employee First Name', 'Employee Middle Name', 'Employee Last Name',
                'Department Code', 'Designation Code',
                'Appointment Location Code', 'Working Location Code',
                'Employee Hiring Date','Employee Joining Date'
            ]
            ws.append(headers)
            
            # 2) Designations sheet
            ws_desig = wb.create_sheet('Designations')
            ws_desig.append(['Designation Code', 'Title', 'Department Name', 'Location Name'])
            for d in all_company_designations:
                ws_desig.append([d['designation_code'], d['title'], d['department__name'], d['department__location__name']])
            
            # 3) Departments sheet
            ws_dept = wb.create_sheet('Departments')
            ws_dept.append(['Department Code', 'Name', 'Location Name'])
            for d in all_company_departments:
                ws_dept.append([d['department_code'], d['name'], d['location__name']])
            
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

            self.log_action(
                request=request,
                action='CREATE',
                operation='DOWNLOAD',
                model_name='EmployeeBasicInformation',
                record_id=company_pk
            )
            
            return response
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False,methods=['post'])
    def bulk_add_employee(self,request):

        try:
            company_pk = request.data.get('company_pk')
            file_obj = request.FILES.get('file')

            if not company_pk:
                return Response({'error': 'company_pk is required'}, status=status.HTTP_400_BAD_REQUEST)
            if not file_obj:
                return Response({'error': 'Excel file is required'}, status=status.HTTP_400_BAD_REQUEST)

            try:
                company = Company.objects.get(pk=company_pk)
            except Company.DoesNotExist:
                return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)

            # load workbook from the uploaded file
            wb=load_workbook(filename=io.BytesIO(file_obj.read()),data_only=True)
            
            try:
                ws=wb['Template - Bulk Employee Add']
            except KeyError:
                return Response(
                    data={'error':"Template sheet not found in the uploaded file!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees_to_create = []
            employees_to_create_ids=[]
            errors = []
            
            # skip the header row
            for index,row in enumerate(ws.iter_rows(min_row=2,values_only=True),start=2):
                (
                    employee_id,employee_first_name, employee_middle_name, employee_last_name,
                    department_code, designation_code,
                    appointment_location_code, working_location_code,
                    employee_hiring_date,employee_joining_date
                )=row
                # Validate required fields
                if not employee_id or not department_code or not designation_code or not working_location_code:
                    errors.append(f"Row {index}: employee_id, department_code, designation_code, working_location_code are required.")
                    continue
                
                # look up related objects
                try:
                    department = CompanyDepartment.objects.get(
                        company=company, department_code=department_code
                    )
                    designation = Designation.objects.get(
                        company=company, designation_code=designation_code
                    )
                    print("Appointment Location Code:", appointment_location_code)
                    appointment_loc = CompanyLocation.objects.get(
                        company=company, location_code=appointment_location_code
                    )
                    print("Working Location Code:", working_location_code)
                    working_loc = CompanyLocation.objects.get(
                        company=company, location_code=working_location_code
                    )
                except CompanyDepartment.DoesNotExist:
                    errors.append(f"Row {index}: Department code '{department_code}' not found")
                    continue
                except Designation.DoesNotExist:
                    errors.append(f"Row {index}: Designation code '{designation_code}' not found")
                    continue
                except CompanyLocation.DoesNotExist:
                    errors.append(f"Row {index}: Invalid location code on row {index}")
                    continue
                
                # parse dates (adjust format as needed)
                try:
                    employee_hiring_date = DateConversion.convert_to_date(employee_hiring_date)
                    employee_joining_date = DateConversion.convert_to_date(employee_joining_date)
                    
                except ValueError:
                    errors.append(f"Row {index}: Invalid date format, the correct format is YYYY-MM-DD")
                    continue
                
                # Prepare Instance to create employee data
                employee = EmployeeBasicInformation(
                    employee_id=employee_id,
                    employee_first_name=employee_first_name,
                    employee_middle_name=employee_middle_name,
                    employee_last_name=employee_last_name,
                    employee_department=department,
                    employee_designation=designation,
                    employee_appointment_location=appointment_loc,
                    employee_working_location=working_loc,
                    employee_hiring_date=employee_hiring_date,
                    employee_joining_date=employee_joining_date,
                    employee_company = company
                )
                if EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists():
                    errors.append(f"Row {index}: Employee with ID '{employee_id}' already exists.")
                    continue

                if not User.objects.filter(username=employee.employee_id).exists():
                    user = User(
                        username=employee.employee_id,
                        employee_profile=employee,
                        is_active=True,
                        is_verified=True
                    )
                    pre_fix = employee.employee_company.employee_id_prefix
                    user.set_password(f"{pre_fix}@{employee.employee_id}")
                    user.save()

                employees_to_create.append(employee)
                employees_to_create_ids.append(employee_id)
                
            # Bulk Create Employees
            created_employees = EmployeeBasicInformation.objects.bulk_create(employees_to_create)
            self.log_action(
                request=request,
                action='CREATE',
                operation='Created Bulk Employee Using Excel File',
                model_name='EmployeeBasicInformation',
                record_id=employees_to_create_ids
            )
            return Response(
                data={
                    'msg': f"Successfully created {len(created_employees)} employees.",
                    'errors': errors
                },
                status=status.HTTP_201_CREATED if not errors else status.HTTP_207_MULTI_STATUS
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        