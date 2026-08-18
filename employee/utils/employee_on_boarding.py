from employee.models import EmployeeBasicInformation
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from business_company.models import CompanyLocation,CompanyDepartment,Company,EmployeeIDCreationSettings
from system_manager.utils.audit_log import AuditLogMixin
from employee.serializers import EmployeeBasicInformationSerializer
from django.contrib.auth import get_user_model



class EmployeeOnBoardingUtils(AuditLogMixin):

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
            

        except Exception:
            raise
