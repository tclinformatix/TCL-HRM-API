from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.contrib.auth import get_user_model
from django.db import transaction
from ..models import (
    EmployeeBasicInformation,
    EmployeePersonalInformation,
    EmployeeEducationalInformation,
    EmployeeWorkExperience,
    EmployeeNationalityInformation,
    EmployeeContactInformation,
    EmployeeMedicalHistory,
    EmployeePoliceCaseInformation,
    EmployeeBankInformation,EmployeeAdditionalDocuments,
    EmployeeEmergencyContactInformation
)
from ..serializers import (
    EmployeeBasicInformationSerializer,
    EmployeePersonalInformationSerializer,
    EmployeeEducationalInformationSerializer,
    EmployeeWorkExperienceSerializer,
    EmployeeNationalityInformationSerializer,
    EmployeeContactInformationSerializer,
    EmployeeMedicalHistorySerializer,
    EmployeePoliceCaseInformationSerializer,
    EmployeeBankInformationSerializer,
    EmployeeDetailSerializer,
    EmployeeEmergencyContactInformationSerializer
)
from ..audit_utils import AuditLogMixin
import json,os
from business_company.models import Company,CompanyLocation,CompanyDepartment,Designation
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer,CompanyDepartmentListSerializer,DesignationListSerializer
from system_manager.utils.private_user_data import PrivateUserData
from authentication.models import HRMUser
from django.http import HttpResponse
import pandas as pd
from service_leave_management.models import CompanyLeavePolicy,EmployeeLeaveBalance
from django.utils import timezone
User=get_user_model()
from manage_permissions.manage_permission_decorators import require_permission
from employee.utils.employee_utils import EmployeeUtils
from system_manager.utils.pagination import Pagination
from django.db.models import Q


class EmployeeBasicInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee basic information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
    
    @require_permission(['overtime-records','company-department','company-department','company-location',
                         'designation','bonus-records','salary-advance-management','employee-permissions',
                         'employee-role-assign','loan-analytics','loan-calculator','hr-leave-requests',
                         'leave-balance','leave-reports','signatory-layers','investment-signatory',
                         'employee-list','company-termination','employee-allowances','employee-deductions',
                         'employee-hierarchy','employee-investment','employee-loans','employee-salary-management',
                         'employee-salary-structures','termination-signatory','payment-method-management','payroll-record-management',
                         'payroll-run-management','payroll-signatory','generate-documents','encashment-signatory-layers'],['view'])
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
    
    # updated utils for later
    # def utils(self,request):
        
    #     builder = MetadataBuilder(self.request)
    #     companies,locations = PrivateUserData._get_user_company_and_location(request)
    #     static = self.request.query_params.get("static","false")
    #     location = self.request.query_params.get("location","false")
    #     department = self.request.query_params.get("department","false")
    #     designation = self.request.query_params.get("designation","false")

    #     if static == "true":
    #         builder.add_choices("status",EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
    #         builder.add_serializer("companies",companies,CompanyListSerializer)
    #     if location == "true":
    #         builder.add_serializer("location",locations,CompanyLocationListSerializer)
    #     if department == "true":
    #         builder.add_department()
    #     if designation == "true":
    #         builder.add_designation()
        
    #     return Response(builder.build(),status=status.HTTP_200_OK)
    
    @require_permission(['employee-list'],['view'])
    @action(detail=False, methods=['get'])
    def utils(self,request):
        try:
            company_pk = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')
            department_id = request.query_params.get('department_id')

            data = {}
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            statues = dict(EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
            data['companies'] = CompanyListSerializer(companies,many=True).data
            data['status'] = statues
            if company_pk:
                locations = CompanyLocation.objects.filter(company__pk=company_pk).order_by('-created_at')
                data['locations'] = CompanyLocationListSerializer(locations,many=True).data
                if location_id:
                    departments = CompanyDepartment.objects.filter(company__pk=company_pk,location__pk=location_id).order_by('-created_at')
                    data['departments'] = CompanyDepartmentListSerializer(departments,many=True).data

                    if department_id:
                        designations = Designation.objects.filter(company__pk=company_pk,department__pk=department_id).order_by('-created_at')
                        data['designations'] = DesignationListSerializer(designations,many=True).data
                
            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error fetching utils for employee list: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all_employees(self, request):
        """Fetch all employees"""
        queryset = self.get_queryset(request)
        company_id = request.query_params.get('company_id')

        _status = request.query_params.get('status')
        location_id = request.query_params.get('location_id')
        department_id = request.query_params.get('department_id')
        designation_id = request.query_params.get('designation_id')
        search = request.query_params.get('search')

        if not company_id:
            return Response({'error':'Company Id is required'},status=status.HTTP_400_BAD_REQUEST)
        
        if company_id:
            try:
                company = Company.objects.get(pk=company_id)
                queryset = queryset.filter(employee_company=company).order_by('employee_id')
            except:
                queryset = queryset.order_by('employee_id')
                pass
        
        if _status:
            queryset = queryset.filter(employee_status=_status)
        if location_id:
            queryset = queryset.filter(employee_working_location__id=location_id)
        if department_id:
            queryset = queryset.filter(employee_department__id=department_id)
        if designation_id:
            queryset = queryset.filter(employee_designation__id=designation_id)
        if search:
            queryset = queryset.filter(Q(employee_first_name__icontains = search)|
                                       Q(employee_id__icontains = search)|
                                       Q(employee_middle_name__icontains = search)|
                                       Q(employee_last_name__icontains = search)|
                                       Q(employee_working_location__name__icontains = search)|
                                       Q(employee_department__name__icontains = search)|
                                       Q(employee_designation__title__icontains = search)|
                                       Q(employee_status__icontains=search))

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = EmployeeBasicInformationSerializer(page, many=True,context={'request': request})
        data = paginator.get_paginated_response(serializer.data)
        
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeBasicInformation',
            record_id='all'
        )
        
        return Response({'data':data},status=status.HTTP_200_OK)
    
    @require_permission(['employee-list'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_employee(self, request, pk=None):
        """Fetch a single employee by ID"""
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            serializer = EmployeeBasicInformationSerializer(employee,context={'request': request})
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeBasicInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_employee_detail(self, request, pk=None):
        """Fetch detailed information for a single employee"""
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            serializer = EmployeeDetailSerializer(employee,context={'request': request})
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDetailView',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    
    @require_permission(['add-employee'],['administer'])
    @action(detail=False, methods=['post'])
    def create_employee_user_account(self,request):
        try:
            employee_utils = EmployeeUtils(request)
            created,status_ = employee_utils.create_user_account()
            return Response(created,status_)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['add-employee'],['create'])
    @action(detail=False, methods=['post'])
    def create_employee(self, request):
        """Create a new employee"""
        serializer = EmployeeBasicInformationSerializer(data=request.data,context={'request': request})
        
        if serializer.is_valid():
            with transaction.atomic():
                employee = serializer.save()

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

                company_leave_policies = CompanyLeavePolicy.objects.filter(company=employee.employee_company,is_active=True).exclude(include_earned_leave=True)
                for _ in company_leave_policies:
                    balance = EmployeeLeaveBalance.objects.create(
                        employee = employee,
                        year = timezone.now().year,
                        leave_policy = _,
                        total_used_days = 0,
                        leave_balance = _.leave_days_per_year
                    )
                    balance.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeBasicInformation',
                    record_id=employee.employee_id,
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_employee(self, request, pk=None):
        """Update an employee"""
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeBasicInformationSerializer(employee,context={'request': request}).data
        
            serializer = EmployeeBasicInformationSerializer(employee,data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeBasicInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_employee(self, request, pk=None):
        """Delete an employee"""
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            logged_in_user = request.user
            try:
                print(logged_in_user.employee_profile.employee_id)
                if employee.employee_id == logged_in_user.employee_profile.employee_id:
                    return Response({"error": "You cannot delete your own account."}, status=status.HTTP_403_FORBIDDEN)
            except:
                print("Super user deleted the ID")
            # Get data for logging before deleting
            employee_data = EmployeeBasicInformationSerializer(employee,context={'request': request}).data
            
            with transaction.atomic():

                if employee.employee_photo:
                    path = employee.employee_photo.path
                    if os.path.isfile(path):
                        os.remove(path)

                educational_info = EmployeeEducationalInformation.objects.filter(employee_id=employee).first()
                if educational_info:
                    if educational_info.employee_bachelor_certificate:
                        path = educational_info.employee_bachelor_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if educational_info.employee_diploma_certificate:
                        path = educational_info.employee_diploma_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if educational_info.employee_hsc_certificate:
                        path = educational_info.employee_hsc_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if educational_info.employee_phd_certificate:
                        path = educational_info.employee_phd_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if educational_info.employee_ssc_certificate:
                        path = educational_info.employee_ssc_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if educational_info.employee_master_certificate:
                        path = educational_info.employee_master_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                work_experience = EmployeeWorkExperience.objects.filter(employee_id=employee).first()
                if work_experience:
                    if work_experience.employee_previous_organization_experience_certificate:
                        path = work_experience.employee_previous_organization_experience_certificate.path
                        if os.path.isfile(path):
                            os.remove(path)

                nationality_info = EmployeeNationalityInformation.objects.filter(employee_id = employee).first()
                if nationality_info:
                    if nationality_info.employee_passport_scanned_copy:
                        path = nationality_info.employee_passport_scanned_copy.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if nationality_info.employee_national_id_scanned_copy:
                        path = nationality_info.employee_national_id_scanned_copy.path
                        if os.path.isfile(path):
                            os.remove(path)

                    if nationality_info.employee_other_nationality_document:
                        path = nationality_info.employee_other_nationality_document.path
                        if os.path.isfile(path):
                            os.remove(path)  

                try:
                    hrm_user = HRMUser.objects.get(employee_profile=employee)
                    hrm_user.delete()
                except:
                    print("HRMUser for this employee not found.")
                employee.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeBasicInformation',
                    record_id=pk,
                    changes=employee_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


class EmployeePersonalInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee personal information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeePersonalInformation.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee personal information"""
        queryset = self.get_queryset(request)
        serializer = EmployeePersonalInformationSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeePersonalInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_personal_info(self, request, pk=None):
        """Fetch personal information for a single employee"""
        try:
            personal_info = get_object_or_404(EmployeePersonalInformation, employee_id=pk)
            serializer = EmployeePersonalInformationSerializer(personal_info)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeePersonalInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_personal_info(self, request):
        """Create personal information for an employee"""
        serializer = EmployeePersonalInformationSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                personal_info = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeePersonalInformation',
                    record_id=str(personal_info.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_personal_info(self, request, pk=None):
        """Update personal information for an employee"""
        try:
            personal_info = get_object_or_404(EmployeePersonalInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeePersonalInformationSerializer(personal_info).data
            
            serializer = EmployeePersonalInformationSerializer(personal_info, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeePersonalInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_personal_info(self, request, pk=None):
        """Delete personal information for an employee"""
        try:
            personal_info = get_object_or_404(EmployeePersonalInformation, employee_id=pk)
            
            # Get data for logging before deleting
            personal_info_data = EmployeePersonalInformationSerializer(personal_info).data
            
            with transaction.atomic():
                personal_info.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeePersonalInformation',
                    record_id=pk,
                    changes=personal_info_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download Excel template for bulk personal information upload"""
        import io
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Personal Information"
        
        # Write headers with styling
        headers = [
            'employee_id',
            'employee_gender',
            'employee_fathers_name',
            'employee_mothers_name',
            'employee_marital_status',
            'employee_spouse_name',
            'employee_blood_group',
            'employee_religion',
            'employee_date_of_birth'
        ]
        
        # Style headers
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
        
        # Write sample data row
        sample_data = ['EMP001', 'male', 'John Doe Sr.', 'Jane Doe', 'Single', '', 'A+','Islam','1990-01-15']
        for col, value in enumerate(sample_data, 1):
            ws.cell(row=2, column=col, value=value)
        
        # Write instructions starting from row 4
        instructions = [
            'Gender Options: male, female, other, prefer_not_to_say',
            'Marital Status Options: Single, Married, Divorced, Widowed, Widower',
            'Blood Group Options (Optional): A+, A-, B+, B-, AB+, AB-, O+, O-',
            'Religion: Islam',
            'Date Format: YYYY-MM-DD (e.g., 1990-01-15)',
            'Note: employee_spouse_name is optional and can be left empty for non-married status'
        ]
        
        for idx, instruction in enumerate(instructions, 5):
            cell = ws.cell(row=idx, column=1, value=instruction)
            cell.font = Font(italic=True, color="808080")
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_length = max(max_length, len(str(cell.value)))
            ws.column_dimensions[column].width = max_length + 2
        
        # Save to BytesIO
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        response = HttpResponse(
            output.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="personal_information_template.xlsx"'
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeePersonalInformation',
            record_id='template'
        )
        
        return response

    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_upload(self, request):
        """Bulk upload personal information from CSV/Excel file"""
        if 'file' not in request.FILES:
            return Response({"error": "No file provided"}, status=status.HTTP_400_BAD_REQUEST)
        
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error': 'Company ID is required'}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            company = Company.objects.get(pk=company_id)
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        
        file = request.FILES['file']
        
        if not file.name.endswith(('.csv', '.xlsx', '.xls')):
            return Response({"error": "File must be CSV or Excel format"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Read file based on format
            if file.name.endswith('.csv'):
                df = pd.read_csv(file)
            else:
                df = pd.read_excel(file)
            
            # Remove comment rows and empty rows
            df = df[~df['employee_id'].astype(str).str.startswith('#')]
            df = df.dropna(subset=['employee_id'])
            
            accessible_employees = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status='Active'
            )
            
            results = {
                'total_rows': len(df),
                'successful': 0,
                'failed': 0,
                'errors': []
            }
            
            # Get choice options from model
            gender_choices = [choice[0] for choice in EmployeePersonalInformation.GENDER_CHOICE_LIST]
            marital_status_choices = [choice[0] for choice in EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST]
            blood_group_choices = [choice[0] for choice in EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST]
            
            with transaction.atomic():
                for index, row in df.iterrows():
                    try:
                        employee_id = str(row['employee_id']).strip()
                        
                        # Check if employee exists and is accessible
                        try:
                            employee = accessible_employees.get(employee_id=employee_id)
                        except EmployeeBasicInformation.DoesNotExist:
                            results['errors'].append(f"Row {index + 2}: Employee {employee_id} not found or not accessible")
                            results['failed'] += 1
                            continue
                        
                        # Validate gender
                        gender = str(row.get('employee_gender', '')).strip().lower()
                        if gender and gender not in gender_choices:
                            results['errors'].append(f"Row {index + 2}: Invalid gender '{gender}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Validate marital status
                        marital_status = str(row.get('employee_marital_status', '')).strip()
                        if marital_status and marital_status not in marital_status_choices:
                            results['errors'].append(f"Row {index + 2}: Invalid marital status '{marital_status}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Validate blood group
                        blood_group = str(row.get('employee_blood_group', '')).strip()
                        if blood_group == '':
                            blood_group = None
                        
                        # Validate religion
                        religion = str(row.get('employee_religion', '')).strip()
                        if religion == '':
                            religion = None
                        
                        # Validate and parse date of birth
                        date_of_birth = None
                        dob_str = str(row.get('employee_date_of_birth', '')).strip()
                        if dob_str and dob_str.lower() not in ['', 'nan', 'none']:
                            try:
                                # Try different date formats
                                from datetime import datetime
                                for date_format in ['%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y', '%Y/%m/%d']:
                                    try:
                                        date_of_birth = datetime.strptime(dob_str, date_format).date()
                                        break
                                    except ValueError:
                                        continue
                                
                                if date_of_birth is None:
                                    results['errors'].append(f"Row {index + 2}: Invalid date format '{dob_str}' for employee {employee_id}. Use YYYY-MM-DD format")
                                    results['failed'] += 1
                                    continue
                                    
                            except Exception as e:
                                results['errors'].append(f"Row {index + 2}: Error parsing date '{dob_str}' for employee {employee_id}: {str(e)}")
                                results['failed'] += 1
                                continue
                        
                        # Validate required fields
                        fathers_name = str(row.get('employee_fathers_name', '')).strip()
                        mothers_name = str(row.get('employee_mothers_name', '')).strip()
                        
                        if not fathers_name:
                            results['errors'].append(f"Row {index + 2}: Father's name is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not mothers_name:
                            results['errors'].append(f"Row {index + 2}: Mother's name is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not date_of_birth:
                            results['errors'].append(f"Row {index + 2}: Date of birth is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Handle spouse name based on marital status
                        spouse_name = str(row.get('employee_spouse_name', '')).strip()
                        if marital_status == 'Married' and not spouse_name:
                            results['errors'].append(f"Row {index + 2}: Spouse name is required for married employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # If not married, clear spouse name
                        if marital_status != 'Married':
                            spouse_name = None
                        
                        # Prepare personal data
                        personal_data = {
                            'employee_gender': gender or 'male',
                            'employee_fathers_name': fathers_name,
                            'employee_mothers_name': mothers_name,
                            'employee_marital_status': marital_status or 'Single',
                            'employee_spouse_name': spouse_name,
                            'employee_blood_group': blood_group or None,
                            'employee_religion': religion,
                            'employee_date_of_birth': date_of_birth
                        }
                        
                        # Remove None values for optional fields
                        personal_data = {k: v for k, v in personal_data.items() if v is not None}
                        
                        # Check if personal info already exists
                        personal_info, created = EmployeePersonalInformation.objects.get_or_create(
                            employee_id=employee,
                            defaults=personal_data
                        )
                        
                        if not created:
                            # Update existing record
                            for key, value in personal_data.items():
                                if key != 'employee_id':
                                    setattr(personal_info, key, value)
                            personal_info.save()
                        
                        results['successful'] += 1
                        
                    except Exception as e:
                        results['errors'].append(f"Row {index + 2}: {str(e)}")
                        results['failed'] += 1
            
            # Log the bulk upload action
            self.log_action(
                request=request,
                action='BULK_UPLOAD',
                model_name='EmployeePersonalInformation',
                record_id='bulk',
                changes={
                    'total_rows': results['total_rows'],
                    'successful': results['successful'], 
                    'failed': results['failed']
                }
            )
            
            return Response(results, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Error processing file: {str(e)}"}, 
                status=status.HTTP_400_BAD_REQUEST
            )


class EmployeeEducationalInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee educational information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeEducationalInformation.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee educational information"""
        queryset = self.get_queryset(request)
        serializer = EmployeeEducationalInformationSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeEducationalInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_educational_info(self, request, pk=None):
        """Fetch educational information for a single employee"""
        try:
            educational_info = get_object_or_404(EmployeeEducationalInformation, employee_id=pk)
            serializer = EmployeeEducationalInformationSerializer(educational_info,context={'request': request})
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeEducationalInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_educational_info(self, request):
        """Create educational information for an employee"""
        serializer = EmployeeEducationalInformationSerializer(data=request.data,context={'request': request})
        
        if serializer.is_valid():
            with transaction.atomic():
                educational_info = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeEducationalInformation',
                    record_id=str(educational_info.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_educational_info(self, request, pk=None):
        """Update educational information for an employee"""
        try:
            educational_info = get_object_or_404(EmployeeEducationalInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeEducationalInformationSerializer(educational_info,context={'request': request}).data
            
            serializer = EmployeeEducationalInformationSerializer(educational_info, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeEducationalInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_educational_info(self, request, pk=None):
        """Delete educational information for an employee"""
        try:
            educational_info = get_object_or_404(EmployeeEducationalInformation, employee_id=pk)
            
            # Get data for logging before deleting
            educational_info_data = EmployeeEducationalInformationSerializer(educational_info,context={'request': request}).data
            
            with transaction.atomic():
                if educational_info.employee_bachelor_certificate:
                    path = educational_info.employee_bachelor_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_diploma_certificate:
                    path = educational_info.employee_diploma_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_hsc_certificate:
                    path = educational_info.employee_hsc_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_phd_certificate:
                    path = educational_info.employee_phd_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_jsc_certificate:
                    path = educational_info.employee_jsc_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_psc_certificate:
                    path = educational_info.employee_psc_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_ssc_certificate:
                    path = educational_info.employee_ssc_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                if educational_info.employee_master_certificate:
                    path = educational_info.employee_master_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                educational_info.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeEducationalInformation',
                    record_id=pk,
                    changes=educational_info_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

class EmployeeWorkExperienceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee work experience information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeWorkExperience.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee work experience information"""
        queryset = self.get_queryset(request)
        serializer = EmployeeWorkExperienceSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeWorkExperience',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_work_experience(self, request, pk=None):
        """Fetch work experience for a single employee"""
        try:
            work_experience = get_object_or_404(EmployeeWorkExperience, employee_id=pk)
            serializer = EmployeeWorkExperienceSerializer(work_experience,context={'request': request})
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeWorkExperience',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_work_experience(self, request):
        """Create work experience for an employee"""
        serializer = EmployeeWorkExperienceSerializer(data=request.data,context={'request': request})
        
        if serializer.is_valid():
            with transaction.atomic():
                work_experience = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeWorkExperience',
                    record_id=str(work_experience.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_work_experience(self, request, pk=None):
        """Update work experience for an employee"""
        try:
            work_experience = get_object_or_404(EmployeeWorkExperience, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeWorkExperienceSerializer(work_experience,context={'request': request}).data
            
            serializer = EmployeeWorkExperienceSerializer(work_experience, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeWorkExperience',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_work_experience(self, request, pk=None):
        """Delete work experience for an employee"""
        try:
            work_experience = get_object_or_404(EmployeeWorkExperience, employee_id=pk)
            
            # Get data for logging before deleting
            work_experience_data = EmployeeWorkExperienceSerializer(work_experience,context={'request': request}).data
            
            with transaction.atomic():

                if work_experience.employee_previous_organization_experience_certificate:
                    path = work_experience.employee_previous_organization_experience_certificate.path
                    if os.path.isfile(path):
                        os.remove(path)

                work_experience.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeWorkExperience',
                    record_id=pk,
                    changes=work_experience_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


class EmployeeNationalityInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee nationality information.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeNationalityInformation.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee nationality information"""
        queryset = self.get_queryset(request)
        serializer = EmployeeNationalityInformationSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeNationalityInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_nationality_info(self, request, pk=None):
        """Fetch nationality information for a single employee"""
        try:
            nationality_info = get_object_or_404(EmployeeNationalityInformation, employee_id=pk)
            serializer = EmployeeNationalityInformationSerializer(nationality_info,context={'request': request})
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeNationalityInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_nationality_info(self, request):
        """Create nationality information for an employee"""
        serializer = EmployeeNationalityInformationSerializer(data=request.data,context={'request': request})
        
        if serializer.is_valid():
            with transaction.atomic():
                nationality_info = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeNationalityInformation',
                    record_id=str(nationality_info.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_nationality_info(self, request, pk=None):
        """Update nationality information for an employee"""
        try:
            nationality_info = get_object_or_404(EmployeeNationalityInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeNationalityInformationSerializer(nationality_info,context={'request': request}).data
            
            serializer = EmployeeNationalityInformationSerializer(nationality_info, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeNationalityInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_nationality_info(self, request, pk=None):
        """Delete nationality information for an employee"""
        try:
            nationality_info = get_object_or_404(EmployeeNationalityInformation, employee_id=pk)
            
            # Get data for logging before deleting
            nationality_info_data = EmployeeNationalityInformationSerializer(nationality_info,context={'request': request}).data
            
            with transaction.atomic():

                if nationality_info.employee_passport_scanned_copy:
                    path = nationality_info.employee_passport_scanned_copy.path
                    if os.path.isfile(path):
                        os.remove(path)

                if nationality_info.employee_national_id_scanned_copy:
                    path = nationality_info.employee_national_id_scanned_copy.path
                    if os.path.isfile(path):
                        os.remove(path)

                if nationality_info.employee_other_nationality_document:
                    path = nationality_info.employee_other_nationality_document.path
                    if os.path.isfile(path):
                        os.remove(path)

                nationality_info.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeNationalityInformation',
                    record_id=pk,
                    changes=nationality_info_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


class EmployeeContactInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee contact information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeContactInformation.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee contact information"""
        queryset = self.get_queryset(request)
        serializer = EmployeeContactInformationSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeContactInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_contact_info(self, request, pk=None):
        """Fetch contact information for a single employee"""
        try:
            contact_info = get_object_or_404(EmployeeContactInformation, employee_id=pk)
            serializer = EmployeeContactInformationSerializer(contact_info)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeContactInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_contact_info(self, request):
        """Create contact information for an employee"""
        serializer = EmployeeContactInformationSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                contact_info = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeContactInformation',
                    record_id=str(contact_info.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_contact_info(self, request, pk=None):
        """Update contact information for an employee"""
        try:
            contact_info = get_object_or_404(EmployeeContactInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeContactInformationSerializer(contact_info).data
            
            serializer = EmployeeContactInformationSerializer(contact_info, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeContactInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_contact_info(self, request, pk=None):
        """Delete contact information for an employee"""
        try:
            contact_info = get_object_or_404(EmployeeContactInformation, employee_id=pk)
            
            # Get data for logging before deleting
            contact_info_data = EmployeeContactInformationSerializer(contact_info).data
            
            with transaction.atomic():
                contact_info.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeContactInformation',
                    record_id=pk,
                    changes=contact_info_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download Excel template for bulk contact information upload"""
        import io
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Contact Information"
        
        # Write headers with styling
        headers = [
            'employee_id',
            'employee_personal_contact_no',
            'employee_alternative_contact_no',
            'employee_office_contact_no',
            'employee_personal_email',
            'employee_office_email',
            'employee_present_address',
            'employee_permanent_address'
        ]
        
        # Style headers
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
        
        # Write sample data row
        sample_data = [
            'EMP001',
            '+1234567890',
            '+0987654321',
            '+1111111111',
            'john.doe@email.com',
            'john.doe@company.com',
            '123 Main St, City, State, 12345',
            '456 Home St, Hometown, State, 67890'
        ]
        for col, value in enumerate(sample_data, 1):
            ws.cell(row=2, column=col, value=value)
        
        # Write instructions starting from row 4
        instructions = [
            'Required fields: employee_id, employee_personal_contact_no, employee_personal_email, employee_present_address, employee_permanent_address',
            'Optional fields: employee_alternative_contact_no, employee_office_contact_no, employee_office_email',
            'Email format: valid email address (e.g., user@domain.com)',
            'Phone format: include country code if international'
        ]
        
        for idx, instruction in enumerate(instructions, 4):
            cell = ws.cell(row=idx, column=1, value=instruction)
            cell.font = Font(italic=True, color="808080")
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_length = max(max_length, len(str(cell.value)))
            ws.column_dimensions[column].width = max_length + 2
        
        # Save to BytesIO
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        response = HttpResponse(
            output.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="contact_information_template.xlsx"'
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeeContactInformation',
            record_id='template'
        )
        
        return response
    
    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_upload(self, request):
        """Bulk upload contact information from CSV/Excel file"""
        if 'file' not in request.FILES:
            return Response({"error": "No file provided"}, status=status.HTTP_400_BAD_REQUEST)
        
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error': 'Company ID is required'}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            company = Company.objects.get(pk=company_id)
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        
        file = request.FILES['file']
        
        if not file.name.endswith(('.csv', '.xlsx', '.xls')):
            return Response({"error": "File must be CSV or Excel format"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Read file based on format
            if file.name.endswith('.csv'):
                df = pd.read_csv(file)
            else:
                df = pd.read_excel(file)
            
            # Remove comment rows and empty rows
            df = df[~df['employee_id'].astype(str).str.startswith('#')]
            df = df.dropna(subset=['employee_id'])
            
            accessible_employees = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status='Active'
            )
            
            results = {
                'total_rows': len(df),
                'successful': 0,
                'failed': 0,
                'errors': []
            }
            
            with transaction.atomic():
                for index, row in df.iterrows():
                    try:
                        employee_id = str(row['employee_id']).strip()
                        
                        # Check if employee exists and is accessible
                        try:
                            employee = accessible_employees.get(employee_id=employee_id)
                        except EmployeeBasicInformation.DoesNotExist:
                            results['errors'].append(f"Row {index + 2}: Employee {employee_id} not found or not accessible")
                            results['failed'] += 1
                            continue
                        
                        # Validate required fields
                        personal_contact = str(row.get('employee_personal_contact_no', '')).strip()
                        personal_email = str(row.get('employee_personal_email', '')).strip()
                        present_address = str(row.get('employee_present_address', '')).strip()
                        permanent_address = str(row.get('employee_permanent_address', '')).strip()
                        
                        if not personal_contact:
                            results['errors'].append(f"Row {index + 2}: Personal contact number is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not personal_email:
                            results['errors'].append(f"Row {index + 2}: Personal email is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not present_address:
                            results['errors'].append(f"Row {index + 2}: Present address is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not permanent_address:
                            results['errors'].append(f"Row {index + 2}: Permanent address is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Validate email format
                        import re
                        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
                        if not re.match(email_pattern, personal_email):
                            results['errors'].append(f"Row {index + 2}: Invalid personal email format '{personal_email}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Validate office email if provided
                        office_email = str(row.get('employee_office_email', '')).strip()
                        if office_email and not re.match(email_pattern, office_email):
                            results['errors'].append(f"Row {index + 2}: Invalid office email format '{office_email}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Get optional fields
                        alternative_contact = str(row.get('employee_alternative_contact_no', '')).strip() or None
                        office_contact = str(row.get('employee_office_contact_no', '')).strip() or None
                        
                        # Prepare contact data
                        contact_data = {
                            'employee_personal_contact_no': personal_contact,
                            'employee_alternative_contact_no': alternative_contact,
                            'employee_office_contact_no': office_contact,
                            'employee_personal_email': personal_email,
                            'employee_office_email': office_email if office_email else None,
                            'employee_present_address': present_address,
                            'employee_permanent_address': permanent_address
                        }
                        
                        # Remove None values for optional fields
                        contact_data = {k: v for k, v in contact_data.items() if v is not None}
                        
                        # Check if contact info already exists
                        contact_info, created = EmployeeContactInformation.objects.get_or_create(
                            employee_id=employee,
                            defaults=contact_data
                        )
                        
                        if not created:
                            # Update existing record
                            for key, value in contact_data.items():
                                if key != 'employee_id':
                                    setattr(contact_info, key, value)
                            contact_info.save()
                        
                        results['successful'] += 1
                        
                    except Exception as e:
                        results['errors'].append(f"Row {index + 2}: {str(e)}")
                        results['failed'] += 1
            
            # Log the bulk upload action
            self.log_action(
                request=request,
                action='BULK_UPLOAD',
                model_name='EmployeeContactInformation',
                record_id='bulk',
                changes={
                    'total_rows': results['total_rows'],
                    'successful': results['successful'], 
                    'failed': results['failed']
                }
            )
            
            return Response(results, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Error processing file: {str(e)}"}, 
                status=status.HTTP_400_BAD_REQUEST
            )

class EmployeeMedicalHistoryViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee medical history.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeMedicalHistory.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee medical history"""
        queryset = self.get_queryset(request)
        serializer = EmployeeMedicalHistorySerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeMedicalHistory',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_medical_history(self, request, pk=None):
        """Fetch medical history for a single employee"""
        try:
            medical_history = get_object_or_404(EmployeeMedicalHistory, employee_id=pk)
            serializer = EmployeeMedicalHistorySerializer(medical_history)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeMedicalHistory',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_medical_history(self, request):
        """Create medical history for an employee"""
        serializer = EmployeeMedicalHistorySerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                medical_history = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeMedicalHistory',
                    record_id=str(medical_history.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_medical_history(self, request, pk=None):
        """Update medical history for an employee"""
        try:
            medical_history = get_object_or_404(EmployeeMedicalHistory, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeMedicalHistorySerializer(medical_history).data
            
            serializer = EmployeeMedicalHistorySerializer(medical_history, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeMedicalHistory',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_medical_history(self, request, pk=None):
        """Delete medical history for an employee"""
        try:
            medical_history = get_object_or_404(EmployeeMedicalHistory, employee_id=pk)
            
            # Get data for logging before deleting
            medical_history_data = EmployeeMedicalHistorySerializer(medical_history).data
            
            with transaction.atomic():
                medical_history.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeMedicalHistory',
                    record_id=pk,
                    changes=medical_history_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


class EmployeePoliceCaseInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee police case information.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeePoliceCaseInformation.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee police case information"""
        queryset = self.get_queryset(request)
        serializer = EmployeePoliceCaseInformationSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeePoliceCaseInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_police_case_info(self, request, pk=None):
        """Fetch police case information for a single employee"""
        try:
            police_case_info = get_object_or_404(EmployeePoliceCaseInformation, employee_id=pk)
            serializer = EmployeePoliceCaseInformationSerializer(police_case_info)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeePoliceCaseInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_police_case_info(self, request):
        """Create police case information for an employee"""
        serializer = EmployeePoliceCaseInformationSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                police_case_info = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeePoliceCaseInformation',
                    record_id=str(police_case_info.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_police_case_info(self, request, pk=None):
        """Update police case information for an employee"""
        try:
            police_case_info = get_object_or_404(EmployeePoliceCaseInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeePoliceCaseInformationSerializer(police_case_info).data
            
            serializer = EmployeePoliceCaseInformationSerializer(police_case_info, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeePoliceCaseInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_police_case_info(self, request, pk=None):
        """Delete police case information for an employee"""
        try:
            police_case_info = get_object_or_404(EmployeePoliceCaseInformation, employee_id=pk)
            
            # Get data for logging before deleting
            police_case_info_data = EmployeePoliceCaseInformationSerializer(police_case_info).data
            
            with transaction.atomic():
                police_case_info.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeePoliceCaseInformation',
                    record_id=pk,
                    changes=police_case_info_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


class EmployeeBankInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee bank information.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeBankInformation.objects.select_related('employee_id').filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee bank information"""
        queryset = self.get_queryset(request)
        serializer = EmployeeBankInformationSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeBankInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_bank_info(self, request, pk=None):
        """Fetch bank information for a single employee"""
        try:
            bank_info = get_object_or_404(EmployeeBankInformation, employee_id=pk)
            serializer = EmployeeBankInformationSerializer(bank_info)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeBankInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_bank_info(self, request):
        """Create bank information for an employee"""
        serializer = EmployeeBankInformationSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                bank_info = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeBankInformation',
                    record_id=str(bank_info.employee_id.employee_id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_bank_info(self, request, pk=None):
        """Update bank information for an employee"""
        try:
            bank_info = get_object_or_404(EmployeeBankInformation, employee_id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeBankInformationSerializer(bank_info).data
            
            serializer = EmployeeBankInformationSerializer(bank_info, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeBankInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_bank_info(self, request, pk=None):
        """Delete bank information for an employee"""
        try:
            bank_info = get_object_or_404(EmployeeBankInformation, employee_id=pk)
            
            # Get data for logging before deleting
            bank_info_data = EmployeeBankInformationSerializer(bank_info).data
            
            with transaction.atomic():
                bank_info.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeBankInformation',
                    record_id=pk,
                    changes=bank_info_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download Excel template for bulk bank information upload"""
        import io
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Bank Information"
        
        # Write headers with styling
        headers = [
            'employee_id',
            'bank_name',
            'branch_name', 
            'bank_address',
            'account_holder_name',
            'account_number',
            'account_type'
        ]
        
        # Style headers
        for col, header in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col, value=header)
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
        
        # Write sample data row
        sample_data = [
            'EMP001',
            'Sample Bank',
            'Main Branch',
            'Sample Address',
            'John Doe',
            '1234567890',
            'Salary'
        ]
        for col, value in enumerate(sample_data, 1):
            ws.cell(row=2, column=col, value=value)
        
        # Write instructions starting from row 4
        instructions = [
            'Account Type Options: Savings, Salary, Joint, Business, Corporate, NRI, Student, Zero Balance, Recurring Deposit, Current, Fixed Deposit'
        ]
        
        for idx, instruction in enumerate(instructions, 4):
            cell = ws.cell(row=idx, column=1, value=instruction)
            cell.font = Font(italic=True, color="808080")
        
        # Auto-adjust column widths
        for col in ws.columns:
            max_length = 0
            column = col[0].column_letter
            for cell in col:
                if cell.value:
                    max_length = max(max_length, len(str(cell.value)))
            ws.column_dimensions[column].width = max_length + 2
        
        # Save to BytesIO
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        response = HttpResponse(
            output.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="bank_information_template.xlsx"'
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeeBankInformation',
            record_id='template'
        )
        
        return response

    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_upload(self, request):
        """Bulk upload bank information from CSV/Excel file"""
        if 'file' not in request.FILES:
            return Response({"error": "No file provided"}, status=status.HTTP_400_BAD_REQUEST)
        
        company_id = request.query_params.get('comapny_id')
        if not company_id:
            return Response({'error':'Company Id is required'})
        
        company = Company.objects.get(pk=company_id)
        
        file = request.FILES['file']
        
        if not file.name.endswith(('.csv', '.xlsx', '.xls')):
            return Response({"error": "File must be CSV or Excel format"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Read file based on format
            if file.name.endswith('.csv'):
                df = pd.read_csv(file)
            else:
                df = pd.read_excel(file)
            
            # Remove comment rows and empty rows
            df = df[~df['employee_id'].astype(str).str.startswith('#')]
            df = df.dropna(subset=['employee_id'])
            
            accessible_employees = EmployeeBasicInformation.objects.filter(employee_company=company,employee_status='Active')
            
            results = {
                'total_rows': len(df),
                'successful': 0,
                'failed': 0,
                'errors': []
            }
            
            account_type_choices = [choice[0] for choice in EmployeeBankInformation.ACCOUNT_TYPE]
            
            with transaction.atomic():
                for index, row in df.iterrows():
                    try:
                        employee_id = str(row['employee_id']).strip()
                        
                        # Check if employee exists and is accessible
                        try:
                            employee = accessible_employees.get(employee_id=employee_id)
                        except EmployeeBasicInformation.DoesNotExist:
                            results['errors'].append(f"Row {index + 2}: Employee {employee_id} not found or not accessible")
                            results['failed'] += 1
                            continue
                        
                        # Validate account type
                        account_type = str(row.get('account_type', '')).strip()
                        if account_type and account_type not in account_type_choices:
                            results['errors'].append(f"Row {index + 2}: Invalid account type '{account_type}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Prepare bank data
                        bank_data = {
                            'bank_name': str(row.get('bank_name', '')).strip() or None,
                            'branch_name': str(row.get('branch_name', '')).strip() or None,
                            'bank_address': str(row.get('bank_address', '')).strip() or None,
                            'account_holder_name': str(row.get('account_holder_name', '')).strip() or None,
                            'account_number': str(row.get('account_number', '')).strip() or None,
                            'account_type': account_type or 'Salary'
                        }
                        
                        # Remove None values except for optional fields
                        bank_data = {k: v for k, v in bank_data.items() if v is not None}
                        
                        # Check if bank info already exists
                        bank_info, created = EmployeeBankInformation.objects.get_or_create(
                            employee_id=employee,
                            defaults=bank_data
                        )
                        
                        if not created:
                            # Update existing record
                            for key, value in bank_data.items():
                                if key != 'employee_id':
                                    setattr(bank_info, key, value)
                            bank_info.save()
                        
                        results['successful'] += 1
                        
                    except Exception as e:
                        results['errors'].append(f"Row {index + 2}: {str(e)}")
                        results['failed'] += 1
            
            # Log the bulk upload action
            self.log_action(
                request=request,
                action='BULK_UPLOAD',
                model_name='EmployeeBankInformation',
                record_id='bulk',
                changes={
                    'total_rows': results['total_rows'],
                    'successful': results['successful'], 
                    'failed': results['failed']
                }
            )
            
            return Response(results, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Error processing file: {str(e)}"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
class EmployeeEmergencyContactInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee emergency contact information.
    """
    permission_classes = [IsAuthenticated]
    

    @require_permission(['employee-list'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_all(self, request):
        """Fetch all emergency contact information for a employee"""

        employee_id = request.query_params.get('employee_id')
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        
        queryset = EmployeeEmergencyContactInformation.objects.select_related('employee_id').filter(employee_id=employee)
        if queryset:
            serializer = EmployeeEmergencyContactInformationSerializer(queryset, many=True)
        else:
            return Response({'error':f"No emergency contact information available for the employee {employee.employee_id} - {employee.employee_full_name()}"}, status=status.HTTP_200_OK)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeContactInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['employee-list','add-employee'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_emergency_contact(self, request):
        """Create emergency contact information for an employee"""

        employee_id = request.data.get('employee_id')
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        
        # Add employee_id to request data
        data = request.data.copy()
        data['employee_id'] = employee
        
        serializer = EmployeeEmergencyContactInformationSerializer(data=data)
        
        if serializer.is_valid():
            with transaction.atomic():
                emergency_contact = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeEmergencyContactInformation',
                    record_id=str(emergency_contact.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['put'])
    def update_emergency_contact(self, request, pk=None):
        """Update emergency contact information"""
        try:
            emergency_contact = get_object_or_404(EmployeeEmergencyContactInformation, id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeEmergencyContactInformationSerializer(emergency_contact).data
            data = request.data.copy()
            data['employee_id'] = emergency_contact.employee_id
            
            serializer = EmployeeEmergencyContactInformationSerializer(emergency_contact, data=data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeEmergencyContactInformation',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['employee-list'],['update'])
    @action(detail=True, methods=['delete'])
    def delete_emergency_contact(self, request, pk=None):
        """Delete emergency contact information"""
        try:
            emergency_contact = get_object_or_404(EmployeeEmergencyContactInformation, id=pk)
            
            # Get data for logging before deleting
            emergency_contact_data = EmployeeEmergencyContactInformationSerializer(emergency_contact).data
            
            with transaction.atomic():
                emergency_contact.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeEmergencyContactInformation',
                    record_id=pk,
                    changes=emergency_contact_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)