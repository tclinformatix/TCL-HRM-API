from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import CompanyDepartment, CompanyLocation, DepartmentType
from django.db import transaction
from django.db.models import Q
from ..serializers import CompanyListSerializer
from ..serializer.company_location_serializer import CompanyLocationDropdownSerializer
from ..serializer.department_type_serializer import DepartmentTypeSerializer
from ..serializer.company_department_serializer import (
    CompanyDepartmentListSerializer,
    CompanyDepartmentDropdownSerializer,
    CompanyDepartmentDetailSerializer,
    CompanyDepartmentCreateSerializer,
    CompanyDepartmentUpdateSerializer,
)
from system_manager.utils.pagination import Pagination


class CompanyDepartmentUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_department_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        location = self.request.query_params.get("location", "false")
        department = self.request.query_params.get("department", "false")
        department_type = self.request.query_params.get("department_type", "false")

        employee = self.request.query_params.get("employee", "false")
        designation = self.request.query_params.get("designation", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)

        if location == "true":
            builder.add_location()

        if department == "true":
            builder.add_department(key="parent_departments")

        if department_type == "true":
            builder.add_department_type()

        if employee == "true":
            builder.add_employee(status=['Active'])

        if designation == "true":
            builder.add_designation()

        return builder.build()

    def fetch_all_company_departments(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")

            queryset = (
                CompanyDepartment.objects.select_related('company', 'location', 'parent_department')
                .prefetch_related('department_type')
                .filter(company__id=company_id)
                .filter(Q(location__isnull=True) | Q(location__in=self.locations))
                .order_by('-created_at')
            )

            location_id = self.request.query_params.get("location_id")
            department_type_id = self.request.query_params.get("department_type_id")
            search = self.request.query_params.get("search")

            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if department_type_id:
                queryset = queryset.filter(department_type__id=department_type_id)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search) |
                    Q(department_code__icontains=search) |
                    Q(department_id_prefix__icontains=search) |
                    Q(location__name__icontains=search) |
                    Q(department_type__department_type__icontains=search)
                ).distinct()

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyDepartmentListSerializer(page, many=True, context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyDepartment',
                record_id='All'
            )
            return data

        except Exception:
            raise

    def details(self, pk):
        try:
            instance = get_object_or_404(
                CompanyDepartment.objects.select_related('company', 'location', 'parent_department')
                .prefetch_related('department_type'),
                pk=pk
            )
            return CompanyDepartmentDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_company_department(self):
        try:
            serializer = CompanyDepartmentCreateSerializer(data=self.request.data, context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyDepartment',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyDepartmentDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company_department(self, pk):
        try:
            company_department = get_object_or_404(CompanyDepartment, pk=pk)
            old_data = CompanyDepartmentDetailSerializer(company_department, context={'request': self.request}).data
            serializer = CompanyDepartmentUpdateSerializer(
                company_department, data=self.request.data, partial=True, context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyDepartment',
                record_id=company_department.pk,
                changes=changes
            )
            return CompanyDepartmentDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company_department(self, pk):
        try:
            company_department = get_object_or_404(CompanyDepartment, pk=pk)
            if company_department.employeebasicinformation_set.exists():
                raise ValidationError(
                    "This department cannot be deleted because employees are assigned to it. "
                    "Reassign or remove them first."
                )
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyDepartment',
                record_id=company_department.pk
            )
            company_department.delete()
        except Exception:
            raise

    @transaction.atomic
    def bulk_create_departments(self):
        try:
            departments_data = self.request.data.get("departments", self.request.data)
            if not isinstance(departments_data, list):
                raise ValidationError("Expected a list of department objects under 'departments' or at root.")

            serializer = CompanyDepartmentCreateSerializer(data=departments_data, many=True, context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            instances = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyDepartment',
                record_id='bulk_create',
                changes={'operation': 'bulk_create_departments', 'count': len(instances)}
            )
            return CompanyDepartmentDetailSerializer(instances, many=True, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def assign_employee_to_department(self):
        try:
            from employee.models import EmployeeBasicInformation
            from ..models import Company, Designation

            employee_id = self.request.data.get('employee_id')
            department_id = self.request.data.get('department_id')
            designation_id = self.request.data.get('designation_id')
            company_id = self.request.data.get('company_id')

            if not employee_id or not department_id:
                raise ValidationError("employee_id and department_id are required.")

            employee = get_object_or_404(EmployeeBasicInformation, pk=employee_id)
            department = get_object_or_404(CompanyDepartment, pk=department_id)

            if company_id:
                company = get_object_or_404(Company, pk=company_id)
                if employee.employee_company != company:
                    raise ValidationError(f"Employee does not belong to company '{company.name}'.")
                if department.company != company:
                    raise ValidationError(f"Department does not belong to company '{company.name}'.")

            if department.company != employee.employee_company:
                raise ValidationError("Department does not belong to employee's company.")

            old_dept = employee.employee_department
            old_desig = employee.employee_designation

            employee.employee_department = department

            designation = None
            if designation_id:
                designation = get_object_or_404(Designation, pk=designation_id)
                if designation.company != department.company:
                    raise ValidationError("Designation does not belong to department's company.")
                employee.employee_designation = designation

            employee.save()

            log_changes = {
                'operation': 'assign_employee_to_department',
                'old_department': old_dept.name if old_dept else None,
                'new_department': department.name,
                'old_designation': old_desig.title if old_desig else None,
                'new_designation': employee.employee_designation.title if employee.employee_designation else None,
                'company': employee.employee_company.name if employee.employee_company else None,
            }

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyDepartment, EmployeeBasicInformation',
                record_id=f"Dept:{department.pk}, Emp:{employee.employee_id}",
                changes=log_changes
            )

            return {
                'message': 'Employee assigned to department successfully',
                'employee': {
                    'id': employee.employee_id,
                    'name': employee.employee_full_name(),
                    'company': employee.employee_company.name if employee.employee_company else None,
                    'old_department': old_dept.name if old_dept else None,
                    'new_department': department.name,
                    'old_designation': old_desig.title if old_desig else None,
                    'new_designation': employee.employee_designation.title if employee.employee_designation else None,
                }
            }
        except Exception:
            raise

    @transaction.atomic
    def bulk_assign_employees(self):
        try:
            from employee.models import EmployeeBasicInformation
            from ..models import Company, Designation

            employee_ids = self.request.data.get('employee_ids', [])
            department_id = self.request.data.get('department_id')
            designation_id = self.request.data.get('designation_id')
            company_id = self.request.data.get('company_id')

            if not employee_ids or not department_id:
                raise ValidationError("employee_ids and department_id are required.")

            if not isinstance(employee_ids, list):
                raise ValidationError("employee_ids must be a list.")

            department = get_object_or_404(CompanyDepartment, pk=department_id)

            if company_id:
                company = get_object_or_404(Company, pk=company_id)
                if department.company != company:
                    raise ValidationError(f"Department does not belong to company '{company.name}'.")

            designation = None
            if designation_id:
                designation = get_object_or_404(Designation, pk=designation_id)
                if designation.company != department.company:
                    raise ValidationError(f"Designation does not belong to department company '{department.company.name}'.")

            employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
            found_ids = set(employees.values_list('employee_id', flat=True))
            missing_ids = [emp_id for emp_id in employee_ids if emp_id not in found_ids]

            if missing_ids:
                raise ValidationError(f"Employees not found: {missing_ids}")

            updated_employees = []
            skipped_employees = []

            for employee in employees:
                if company_id and employee.employee_company_id != int(company_id):
                    skipped_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'reason': f"Employee company mismatch (belongs to {employee.employee_company.name})"
                    })
                    continue

                if department.company != employee.employee_company:
                    skipped_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'reason': "Employee and department belong to different companies"
                    })
                    continue

                old_dept = employee.employee_department
                old_desig = employee.employee_designation

                employee.employee_department = department
                if designation:
                    employee.employee_designation = designation

                employee.save()

                updated_employees.append({
                    'employee_id': employee.employee_id,
                    'name': employee.employee_full_name(),
                    'company': employee.employee_company.name if employee.employee_company else None,
                    'old_department': old_dept.name if old_dept else None,
                    'new_department': department.name,
                    'old_designation': old_desig.title if old_desig else None,
                    'new_designation': employee.employee_designation.title if employee.employee_designation else None,
                })

            log_changes = {
                'operation': 'bulk_assign_employees',
                'total_requested': len(employee_ids),
                'successfully_updated': len(updated_employees),
                'skipped': len(skipped_employees),
                'department': department.name,
                'designation': designation.title if designation else None,
            }

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyDepartment, EmployeeBasicInformation',
                record_id='bulk_assign',
                changes=log_changes
            )

            return {
                'message': f"Successfully assigned {len(updated_employees)} employee(s).",
                'total_requested': len(employee_ids),
                'successfully_updated': len(updated_employees),
                'updated_employees': updated_employees,
                'skipped_employees': skipped_employees,
            }
        except Exception:
            raise

    @transaction.atomic
    def remove_employees_from_department(self):
        try:
            from employee.models import EmployeeBasicInformation

            employee_ids = self.request.data.get('employee_ids')
            if employee_ids is None and self.request.data.get('employee_id'):
                employee_ids = [self.request.data.get('employee_id')]
            department_id = self.request.data.get('department_id')

            if not employee_ids or not department_id:
                raise ValidationError("employee_ids and department_id are required.")

            if not isinstance(employee_ids, list):
                raise ValidationError("employee_ids must be a list.")

            department = get_object_or_404(CompanyDepartment, pk=department_id)

            employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
            found_ids = set(employees.values_list('employee_id', flat=True))
            missing_ids = [emp_id for emp_id in employee_ids if emp_id not in found_ids]

            if missing_ids:
                raise ValidationError(f"Employees not found: {missing_ids}")

            removed_employees = []
            skipped_employees = []

            for employee in employees:
                if employee.employee_department_id != department.pk:
                    skipped_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'reason': "Employee is not assigned to this department"
                    })
                    continue

                employee.employee_department = None
                employee.save()

                removed_employees.append({
                    'employee_id': employee.employee_id,
                    'name': employee.employee_full_name(),
                })

            log_changes = {
                'operation': 'remove_employees_from_department',
                'total_requested': len(employee_ids),
                'successfully_removed': len(removed_employees),
                'skipped': len(skipped_employees),
                'department': department.name,
                'removed_employee_ids': [e['employee_id'] for e in removed_employees],
            }

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyDepartment, EmployeeBasicInformation',
                record_id=f"Dept:{department.pk}",
                changes=log_changes
            )

            return {
                'message': f"Successfully removed {len(removed_employees)} employee(s) from {department.name}.",
                'total_requested': len(employee_ids),
                'successfully_removed': len(removed_employees),
                'removed_employees': removed_employees,
                'skipped_employees': skipped_employees,
            }
        except Exception:
            raise

