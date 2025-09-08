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
    EmployeeDetailSerializer,EmployeeAdditionalDocumentsSerializer,
    EmployeeEmergencyContactInformationSerializer
)
from ..audit_utils import AuditLogMixin
import json,os
from business_company.models import Company
from system_manager.utils import PrivateUserData
from authentication.models import HRMUser
from django.http import HttpResponse
import csv
import pandas as pd
User=get_user_model()


class EmployeeBasicInformationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee basic information.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeBasicInformation.objects.filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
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
        return EmployeePersonalInformation.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)
    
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
    
    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download CSV template for bulk personal information upload"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="personal_information_template.csv"'
        
        writer = csv.writer(response)
        
        # Write headers
        headers = [
            'employee_id',
            'employee_gender',
            'employee_fathers_name',
            'employee_mothers_name',
            'employee_marital_status',
            'employee_spouse_name',
            'employee_blood_group',
            'employee_date_of_birth'
        ]
        writer.writerow(headers)
        
        # Write sample data row
        writer.writerow([
            'EMP001',
            'male',
            'John Doe Sr.',
            'Jane Doe',
            'Single',
            '',  # spouse_name optional for single
            'A+',
            '1990-01-15'
        ])
        
        # Write choice options as comments
        writer.writerow(['# Gender Options: male, female, other, prefer_not_to_say'])
        writer.writerow(['# Marital Status Options: Single, Married, Divorced, Widowed, Widower'])
        writer.writerow(['# Blood Group Options: A+, A-, B+, B-, AB+, AB-, O+, O-'])
        writer.writerow(['# Date Format: YYYY-MM-DD (e.g., 1990-01-15)'])
        writer.writerow(['# Note: employee_spouse_name is optional and can be left empty for non-married status'])
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeePersonalInformation',
            record_id='template'
        )
        
        return response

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
                        if blood_group and blood_group not in blood_group_choices:
                            results['errors'].append(f"Row {index + 2}: Invalid blood group '{blood_group}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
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
                            'employee_blood_group': blood_group or 'A+',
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
        return EmployeeEducationalInformation.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)
    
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
        return EmployeeWorkExperience.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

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
        return EmployeeNationalityInformation.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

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
        return EmployeeContactInformation.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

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
        
    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download CSV template for bulk contact information upload"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="contact_information_template.csv"'
        
        writer = csv.writer(response)
        
        # Write headers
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
        writer.writerow(headers)
        
        # Write sample data row
        writer.writerow([
            'EMP001',
            '+1234567890',
            '+0987654321',
            '+1111111111',
            'john.doe@email.com',
            'john.doe@company.com',
            '123 Main St, City, State, 12345',
            '456 Home St, Hometown, State, 67890'
        ])
        
        # Write instructions as comments
        writer.writerow(['# Required fields: employee_id, employee_personal_contact_no, employee_personal_email, employee_present_address, employee_permanent_address'])
        writer.writerow(['# Optional fields: employee_alternative_contact_no, employee_office_contact_no, employee_office_email'])
        writer.writerow(['# Email format: valid email address (e.g., user@domain.com)'])
        writer.writerow(['# Phone format: include country code if international'])
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeeContactInformation',
            record_id='template'
        )
        
        return response
    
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
        return EmployeeMedicalHistory.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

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
        return EmployeePoliceCaseInformation.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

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
        return EmployeeBankInformation.objects.filter(employee_id__employee_company__in=companies, employee_id__employee_working_location__in=locations)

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


    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download CSV template for bulk bank information upload"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="bank_information_template.csv"'
        
        writer = csv.writer(response)
        
        # Write headers
        headers = [
            'employee_id',
            'bank_name',
            'branch_name', 
            'bank_address',
            'account_holder_name',
            'account_number',
            'account_type'
        ]
        writer.writerow(headers)
        
        # Write sample data row with account type options as comment
        writer.writerow([
            'EMP001',
            'Sample Bank',
            'Main Branch',
            'Sample Address',
            'John Doe',
            '1234567890',
            'Salary'
        ])
        
        # Write account type options as comments
        writer.writerow(['# Account Type Options: Savings, Salary, Joint, Business, Corporate, NRI, Student, Zero Balance, Recurring Deposit, Current, Fixed Deposit'])
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeeBankInformation',
            record_id='template'
        )
        
        return response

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
    

    @action(detail=True, methods=['get'])
    def fetch_all(self, request,pk=None):
        """Fetch all emergency contact information for a employee"""
        
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=pk)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        
        queryset = EmployeeEmergencyContactInformation.objects.filter(employee_id=employee)
        if queryset:
            serializer = EmployeeEmergencyContactInformationSerializer(queryset, many=True)
        else:
            return Response({'error':f"No emergency contact information available for the employee {employee.employee_id} - {employee.employee_full_name()}"}, status=status.HTTP_404_NOT_FOUND)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeContactInformation',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['post'])
    def create_emergency_contact(self, request, pk=None):
        """Create emergency contact information for an employee"""
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=pk)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        
        # Add employee_id to request data
        data = request.data.copy()
        data['employee_id'] = employee.employee_id
        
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
    
    @action(detail=True, methods=['put'])
    def update_emergency_contact(self, request, pk=None):
        """Update emergency contact information"""
        try:
            emergency_contact = get_object_or_404(EmployeeEmergencyContactInformation, id=pk)
            
            # Get old data for change tracking
            old_data = EmployeeEmergencyContactInformationSerializer(emergency_contact).data
            
            serializer = EmployeeEmergencyContactInformationSerializer(emergency_contact, data=request.data)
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
        

    @action(detail=False, methods=['get'])
    def download_template(self, request):
        """Download CSV template for bulk emergency contact upload"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="emergency_contact_template.csv"'
        
        writer = csv.writer(response)
        
        # Write headers
        headers = [
            'employee_id',
            'employee_emergency_contact_name',
            'employee_emergency_contact_relationship',
            'employee_emergency_contact_no',
            'employee_emergency_contact_address'
        ]
        writer.writerow(headers)
        
        # Write sample data row
        writer.writerow([
            'EMP001',
            'John Doe Sr.',
            'Father',
            '+1234567890',
            '123 Emergency Contact Street, City, State'
        ])
        
        # Write relationship options as comments
        writer.writerow(['# Relationship Options: Father, Mother, Brother, Sister, Spouse, Friend, Others'])
        writer.writerow(['# Required fields: employee_id, employee_emergency_contact_name, employee_emergency_contact_relationship, employee_emergency_contact_no'])
        writer.writerow(['# Optional fields: employee_emergency_contact_address'])
        
        # Log the template download
        self.log_action(
            request=request,
            action='DOWNLOAD_TEMPLATE',
            model_name='EmployeeEmergencyContactInformation',
            record_id='template'
        )
        
        return response

    @action(detail=False, methods=['post'])
    def bulk_upload(self, request):
        """Bulk upload emergency contact information from CSV/Excel file"""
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
            relationship_choices = [choice[0] for choice in EmployeeEmergencyContactInformation.RELATIONSHIP_CHOICE_LIST]
            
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
                        contact_name = str(row.get('employee_emergency_contact_name', '')).strip()
                        relationship = str(row.get('employee_emergency_contact_relationship', '')).strip()
                        contact_no = str(row.get('employee_emergency_contact_no', '')).strip()
                        
                        if not contact_name:
                            results['errors'].append(f"Row {index + 2}: Emergency contact name is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not relationship:
                            results['errors'].append(f"Row {index + 2}: Emergency contact relationship is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        if not contact_no:
                            results['errors'].append(f"Row {index + 2}: Emergency contact number is required for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Validate relationship
                        if relationship not in relationship_choices:
                            results['errors'].append(f"Row {index + 2}: Invalid relationship '{relationship}' for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # Get optional address
                        address = str(row.get('employee_emergency_contact_address', '')).strip() or None
                        
                        # Prepare emergency contact data
                        emergency_contact_data = {
                            'employee_id': employee,
                            'employee_emergency_contact_name': contact_name,
                            'employee_emergency_contact_relationship': relationship,
                            'employee_emergency_contact_no': contact_no,
                            'employee_emergency_contact_address': address
                        }
                        
                        # Create emergency contact record
                        EmployeeEmergencyContactInformation.objects.create(**emergency_contact_data)
                        
                        results['successful'] += 1
                        
                    except Exception as e:
                        results['errors'].append(f"Row {index + 2}: {str(e)}")
                        results['failed'] += 1
            
            # Log the bulk upload action
            self.log_action(
                request=request,
                action='BULK_UPLOAD',
                model_name='EmployeeEmergencyContactInformation',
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
        
        