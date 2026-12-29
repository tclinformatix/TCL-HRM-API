from datetime import datetime
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from django.db import transaction
from django.db.models import Q
from ...models import EmployeeSalaryStructure
from ...serializers import (
    EmployeeSalaryStructureListSerializer,
    EmployeeSalaryStructureAssignmentDetailSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeSalaryStructureUpdateSerializer,
)
from django.shortcuts import get_object_or_404


class EmployeeSalaryStructureUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        salary_structure = self.request.query_params.get("salary_structure","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if salary_structure == "true":
            builder.add_salary_structure()
        return builder.build()

    def _base_queryset(self):
        return EmployeeSalaryStructure.objects.select_related(
            'employee','salary_structure','salary_structure__company','salary_structure__salary_grade'
        ).filter(
            employee__employee_working_location__in=self.locations
        )

    def _get_employee_salary_structure(self,pk,lock=False):
        queryset = EmployeeSalaryStructure.objects.select_related(
            'employee','salary_structure','salary_structure__company','salary_structure__salary_grade'
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_salary_structure = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            employee_salary_structure.employee.employee_company_id,
            employee_salary_structure.employee.employee_working_location_id
        )
        return employee_salary_structure

    def _check_employee_access(self,employee):
        PrivateUserData.can_action(
            self.request,
            employee.employee_company_id,
            employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'"
        )

    def _detail_data(self,employee_salary_structure,calculation_date=None):
        return EmployeeSalaryStructureAssignmentDetailSerializer(
            employee_salary_structure,
            context={'request':self.request,'calculation_date':calculation_date}
        ).data

    def fetch_salary_structure(self):
        try:
            company_id = self.request.query_params.get("company_id")
            search = self.request.query_params.get("search")
            salary_structure_id = self.request.query_params.get("salary_structure_id")
            employee_id = self.request.query_params.get("employee_id")
            is_active = self.request.query_params.get("is_active")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            queryset = self._base_queryset().filter(
                employee__employee_company__id=company_id
            ).order_by('-created_at')

            if salary_structure_id:
                queryset = queryset.filter(salary_structure__id=salary_structure_id)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if is_active in ('true','false'):
                queryset = queryset.filter(is_active=is_active == 'true')
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search)|
                    Q(employee__employee_id__icontains=search)|
                    Q(salary_structure__structure_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeSalaryStructureListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        """Assignment with its salary breakdown; `?date=YYYY-MM-DD` breaks it down for that day (default today)."""
        try:
            calculation_date = self.request.query_params.get("date")
            if calculation_date:
                try:
                    calculation_date = datetime.strptime(calculation_date,'%Y-%m-%d').date()
                except ValueError:
                    raise ValidationError("Invalid date format, the correct format is YYYY-MM-DD")
            return self._detail_data(self._get_employee_salary_structure(pk),calculation_date)
        except Exception:
            raise

    @transaction.atomic
    def create_salary_structure(self):
        try:
            serializer = EmployeeSalaryStructureCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            employee = serializer.validated_data['employee']
            self._check_employee_access(employee)

            # The serializer already rejects an employee who has an assignment; lock the
            # employee row and check again so two concurrent creates cannot both pass.
            EmployeeBasicInformation.objects.select_for_update().filter(pk=employee.pk).first()
            if EmployeeSalaryStructure.objects.filter(employee=employee).exists():
                raise ValidationError(
                    f"Employee '{employee.employee_id}' already has a salary structure assigned. "
                    "Update the existing assignment instead."
                )

            employee_salary_structure = serializer.save()
            data = self._detail_data(employee_salary_structure)
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeSalaryStructure',
                record_id=employee_salary_structure.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update_salary_structure(self,pk):
        try:
            employee_salary_structure = self._get_employee_salary_structure(pk,lock=True)
            old_data = self._detail_data(employee_salary_structure)
            serializer = EmployeeSalaryStructureUpdateSerializer(
                employee_salary_structure,data=self.request.data,partial=True
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_salary_structure = serializer.save()
            new_data = self._detail_data(employee_salary_structure)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeSalaryStructure',
                record_id=pk,
                changes=self._get_changes(old_data,new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete_salary_structure(self,pk):
        try:
            employee_salary_structure = self._get_employee_salary_structure(pk,lock=True)
            employee_salary_structure_data = self._detail_data(employee_salary_structure)
            employee_salary_structure.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeSalaryStructure',
                record_id=pk,
                changes=employee_salary_structure_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise
