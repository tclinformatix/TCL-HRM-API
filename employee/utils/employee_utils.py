from django.contrib.auth import get_user_model
from employee.models import EmployeeBasicInformation,EmployeeEducationalInformation,EmployeeWorkExperience,EmployeeNationalityInformation
from business_company.models import Company
from rest_framework import status
from employee.models import EmployeeBasicInformation
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from business_company.models import CompanyLocation,CompanyDepartment,Company,EmployeeIDCreationSettings
from system_manager.utils.audit_log import AuditLogMixin
from employee.serializers import EmployeeBasicInformationSerializer,EmployeeBasicInformationListSerializerDetailed,EmployeeDetailSerializer
from django.contrib.auth import get_user_model
from service_leave_management.models import CompanyLeavePolicy,EmployeeLeaveBalance
from django.utils import timezone
from django.db import transaction
import os
from authentication.models import HRMUser
from django.db.models import Q
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination

class EmployeeUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def employee_basic_info_utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        department = self.request.query_params.get("department","false")
        designation = self.request.query_params.get("designation","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
            builder.add_choices("status",EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
        if department == "true":
            builder.add_department()
        if designation == "true":
            builder.add_designation()
        if location == "true":
            builder.add_location()
        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            _status = self.request.query_params.get('status')
            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')
            designation_id = self.request.query_params.get('designation_id')
            search = self.request.query_params.get('search')

            queryset = EmployeeBasicInformation.objects.filter(
                employee_company__id=company_id
            ).order_by('-employee_id')
            if _status:
                queryset = queryset.filter(employee_status=_status)
            if location_id:
                queryset = queryset.filter(employee_working_location__id=location_id)
            if department_id:
                queryset = queryset.filter(employee_department__id=department_id)
            if designation_id:
                queryset = queryset.filter(employee_designation__id=designation_id)
            if search:
                queryset = NameSearch.annotate(queryset)
                queryset = queryset.filter(NameSearch.build_q(search)|
                            Q(employee_id__icontains = search)|
                            Q(employee_working_location__name__icontains = search)|
                            Q(employee_department__name__icontains = search)|
                            Q(employee_designation__title__icontains = search)|
                            Q(employee_status__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeBasicInformationListSerializerDetailed(page, many=True,context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)
            
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeBasicInformation',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            serializer = EmployeeDetailSerializer(employee,context={'request': self.request})
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeDetailView',
                record_id=pk
            )
            return serializer.data
        except Exception:
            raise

    def auto_generate_id(self):
        try:
            company_id = self.request.data.get('company_id')
            location_id = self.request.data.get('location_id')
            department_id = self.request.data.get('department_id')

            if not company_id:
                raise ValidationError("Company ID is required")
            if not location_id:
                raise ValidationError("Location ID is required")

            company = get_object_or_404(Company,pk=company_id)
            settings = get_object_or_404(EmployeeIDCreationSettings, company=company)

            location = get_object_or_404(CompanyLocation, pk=location_id)
            if department_id:
                department = get_object_or_404(CompanyDepartment, pk=department_id)

            new_employee_id = settings.generate_employee_id(location=location,department=department)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeIDCreationSettings',
                record_id=str(settings.id),
                changes={
                    'location_id': location.pk,
                    'department_id': department.pk if department else None,
                    'generated_employee_id': new_employee_id
                }
            )
            return {'employee_id': new_employee_id}
        except Exception:
            raise

    @transaction.atomic
    def create_employee_basic_information(self):
        try:
            serializer = EmployeeBasicInformationSerializer(data=self.request.data,context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            employee = serializer.save()
            User=get_user_model()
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
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeBasicInformation',
                record_id=employee.employee_id,
                changes=serializer.data
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def update_employee_basic_information(self,pk):
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            old_data = EmployeeBasicInformationSerializer(employee,context={'request': self.request}).data

            serializer = EmployeeBasicInformationSerializer(employee,data=self.request.data,context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            serializer.save()
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeBasicInformation',
                record_id=pk,
                changes=changes
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def delete_employee_basic_information(self,pk):
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            employee_data = EmployeeBasicInformationSerializer(employee,context={'request': self.request}).data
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
                pass
            employee.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeBasicInformation',
                record_id=pk,
                changes=employee_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    
    
    def create_user_account(self):
        try:
            employee_id = self.request.data.get('employee_id')
            company_id = self.request.data.get('company_id')

            if not employee_id or not company_id:
                return {'error':'Company Id or Employee Id must be provided'},status.HTTP_400_BAD_REQUEST
            
            User = get_user_model()
            company = Company.objects.get(pk=company_id)
            employee = EmployeeBasicInformation.objects.filter(employee_company=company,employee_id=employee_id).first()
            username = employee.employee_id.strip()
            password = f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"

            user = User.objects.filter(employee_profile_id=employee.employee_id).first()
            if user:
                message = f"Already Exists"
            else:
                user = User(username=username,employee_profile=employee,is_verified=True,is_active=True,is_blocked=False)
                user.set_password(password)
                user.save()
                message = f"Created new user for employee: {username}"

            return {'success':message},status.HTTP_201_CREATED
            
        except Exception as e:
            return {'error':f'Error creating user account for employee id: {employee_id}'}

    @staticmethod    
    def create_user_account_static(employee_id,company_id):
        try:

            if not employee_id or not company_id:
                return {'error':'Company Id or Employee Id must be provided'},status.HTTP_400_BAD_REQUEST
            
            User = get_user_model()
            company = Company.objects.get(pk=company_id)
            employee = EmployeeBasicInformation.objects.filter(employee_company=company,employee_id=employee_id).first()
            username = employee.employee_id.strip()
            password = f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"

            user = User.objects.filter(employee_profile_id=employee.employee_id).first()
            if user:
                user.username = username
                user.is_verified = True
                user.is_active = True
                user.is_blocked = False
                user.set_password(password)
                user.save()
                message = f"Updated user for employee: {username}"
            else:
                user = User(username=username,employee_profile=employee,is_verified=True,is_active=True,is_blocked=False)
                user.set_password(password)
                user.save()
                message = f"Created new user for employee: {username}"

            return {'success':message},status.HTTP_201_CREATED
            
        except Exception as e:
            return {'error':f'Error creating user account for employee id: {employee_id}'}