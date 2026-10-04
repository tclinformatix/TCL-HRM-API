from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Count, Q
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from system_manager.utils.error_handler import flatten_error
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from ...models import SalaryStructure, SalaryGrade, EmployeeSalaryStructure
from ...serializers import (
    SalaryStructureListSerializer,
    SalaryStructureFullDetailSerializer,
    SalaryStructureCreateSerializer,
    SalaryStructureUpdateSerializer,
    SalaryStructureAssignEmployeesSerializer,
    SalaryStructureRemoveEmployeesSerializer,
    EmployeeSalaryStructureListSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeSalaryStructureUpdateSerializer,
)


class SalaryStructureUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        salary_grade = self.request.query_params.get("salary_grade", "false")
        allowance_type = self.request.query_params.get("allowance_type", "false")
        deduction_type = self.request.query_params.get("deduction_type", "false")
        employee = self.request.query_params.get("employee", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
        if salary_grade == "true":
            builder.require_company()
            builder.add_queryset(
                key="salary_grade",
                queryset=SalaryGrade.objects.filter(company__id=builder.company_id, is_active=True),
                values=["id", "grade_name", "grade_code", "min_salary", "max_salary"],
                search=self.request.query_params.get("salary_grade_search"),
                search_fields=["grade_name", "grade_code"],
                limit=20
            )
        if allowance_type == "true":
            builder.add_allowance_type()
        if deduction_type == "true":
            builder.add_deduction_type()
        if employee == "true":
            builder.add_employee(status=['Active'])
        return builder.build()

    def _get_salary_structure(self, pk, lock=False):
        queryset = SalaryStructure.objects.select_related('company', 'salary_grade')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        salary_structure = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(self.request, salary_structure.company_id)
        return salary_structure

    def _check_employee_access(self, employee):
        PrivateUserData.can_action(
            self.request,
            employee.employee_company_id,
            employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'"
        )

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            is_active = self.request.query_params.get("is_active")
            salary_grade_id = self.request.query_params.get("salary_grade_id")
            salary_type = self.request.query_params.get("salary_type")
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = SalaryStructure.objects.filter(company_id=company_id).select_related(
                'salary_grade'
            ).annotate(
                allowances_count=Count('allowances', distinct=True),
                deductions_count=Count('deductions', distinct=True),
                employees_count=Count('employeesalarystructure', distinct=True),
            ).order_by("-created_at")

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if salary_grade_id:
                queryset = queryset.filter(salary_grade_id=salary_grade_id)
            if salary_type == "BASE_SALARY":
                queryset = queryset.filter(base_salary__isnull=False)
            elif salary_type == "HOURLY_RATE":
                queryset = queryset.filter(hourly_rate__isnull=False)
            if search:
                queryset = queryset.filter(
                    Q(structure_name__icontains=search) | Q(salary_grade__grade_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = SalaryStructureListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='SalaryStructure',
                record_id='All'
            )
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return SalaryStructureFullDetailSerializer(self._get_salary_structure(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = SalaryStructureCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            salary_structure = serializer.save()
            data = SalaryStructureFullDetailSerializer(salary_structure).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='SalaryStructure',
                record_id=salary_structure.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            salary_structure = self._get_salary_structure(pk, lock=True)
            old_data = SalaryStructureFullDetailSerializer(salary_structure).data
            serializer = SalaryStructureUpdateSerializer(salary_structure, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            salary_structure = serializer.save()
            new_data = SalaryStructureFullDetailSerializer(salary_structure).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='SalaryStructure',
                record_id=pk,
                changes=self._get_changes(old_data, new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            salary_structure = self._get_salary_structure(pk, lock=True)
            # Assignments cascade with the structure, which would silently unassign every employee on it.
            assigned = salary_structure.employeesalarystructure_set.count()
            if assigned:
                raise ValidationError(
                    f"Salary structure is assigned to {assigned} employee(s). Remove them from it before deleting."
                )
            salary_structure_data = SalaryStructureFullDetailSerializer(salary_structure).data
            salary_structure.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='SalaryStructure',
                record_id=pk,
                changes=salary_structure_data
            )
            return {"detail": "Salary structure deleted successfully."}
        except Exception:
            raise

    def fetch_employees(self, pk):
        """Employees assigned to the structure, paginated."""
        try:
            salary_structure = self._get_salary_structure(pk)
            is_active = self.request.query_params.get("is_active")
            search = self.request.query_params.get("search")

            queryset = EmployeeSalaryStructure.objects.select_related(
                'employee', 'salary_structure', 'salary_structure__company'
            ).filter(
                salary_structure=salary_structure,
                employee__employee_working_location__in=self.locations
            ).order_by('employee__employee_id')

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(NameSearch.build_q(search) | Q(employee__employee_id__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeSalaryStructureListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'salary_structure_{pk}'
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def assign_employees(self, pk):
        """Assign employees to the structure; all or nothing.

        An employee holds a single assignment, so one who already has an assignment
        (on this or another structure) is moved onto this structure by updating it,
        and the custom salary is replaced by the one sent here. A list with a single
        employee assigns just that employee.
        """
        try:
            salary_structure = self._get_salary_structure(pk)
            request_serializer = SalaryStructureAssignEmployeesSerializer(data=self.request.data)
            request_serializer.is_valid(raise_exception=True)
            payload = request_serializer.validated_data
            employee_ids = payload['employees']

            # Lock the employees so a concurrent create cannot give one a second assignment.
            employees = {
                employee.employee_id: employee
                for employee in EmployeeBasicInformation.objects.select_for_update().filter(employee_id__in=employee_ids)
            }
            existing = {
                assignment.employee_id: assignment
                for assignment in EmployeeSalaryStructure.objects.select_for_update().filter(employee_id__in=employee_ids)
            }
            assignment_data = {
                'salary_structure': salary_structure.pk,
                'effective_from': payload['effective_from'],
                'effective_to': payload.get('effective_to'),
                'custom_base_salary': payload.get('custom_base_salary'),
                'custom_hourly_rate': payload.get('custom_hourly_rate'),
                'remarks': payload.get('remarks', ''),
                'is_active': True,
            }

            serializers_, errors = [], []
            for employee_id in employee_ids:
                employee = employees.get(employee_id)
                if employee is None:
                    errors.append({'employee': employee_id, 'errors': "Employee not found."})
                    continue
                try:
                    self._check_employee_access(employee)
                except Exception as e:
                    errors.append({'employee': employee_id, 'errors': flatten_error(e)})
                    continue

                assignment = existing.get(employee_id)
                if assignment is not None:
                    serializer = EmployeeSalaryStructureUpdateSerializer(assignment, data=assignment_data, partial=True)
                else:
                    serializer = EmployeeSalaryStructureCreateSerializer(data={**assignment_data, 'employee': employee_id})
                if not serializer.is_valid():
                    errors.append({'employee': employee_id, 'errors': flatten_error(serializer.errors)})
                    continue
                serializers_.append((serializer, assignment is not None))

            if errors:
                raise ValidationError({'details': errors})

            assigned, created_count = [], 0
            for serializer, is_update in serializers_:
                assigned.append(EmployeeSalaryStructureListSerializer(serializer.save()).data)
                created_count += not is_update

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='SalaryStructure',
                record_id=pk,
                changes={
                    'action': 'assign_employees',
                    'created_count': created_count,
                    'updated_count': len(assigned) - created_count,
                    'assignments': assigned,
                }
            )
            return {
                'message': f"Assigned {len(assigned)} employee(s) to '{salary_structure.structure_name}'",
                'created_count': created_count,
                'updated_count': len(assigned) - created_count,
                'assignments': assigned,
            }
        except Exception:
            raise

    @transaction.atomic
    def remove_employees(self, pk):
        """Remove employees from the structure; all or nothing.

        With ``effective_to`` each assignment is ended on that date and kept as
        inactive history, otherwise it is deleted. A list with a single employee
        removes just that employee.
        """
        try:
            salary_structure = self._get_salary_structure(pk)
            request_serializer = SalaryStructureRemoveEmployeesSerializer(data=self.request.data)
            request_serializer.is_valid(raise_exception=True)
            employee_ids = request_serializer.validated_data['employees']
            effective_to = request_serializer.validated_data.get('effective_to')

            assignments = {
                assignment.employee_id: assignment
                for assignment in EmployeeSalaryStructure.objects.select_for_update(of=('self',)).select_related(
                    'employee'
                ).filter(salary_structure=salary_structure, employee_id__in=employee_ids)
            }

            errors = []
            for employee_id in employee_ids:
                assignment = assignments.get(employee_id)
                if assignment is None:
                    errors.append({'employee': employee_id, 'errors': "Employee is not assigned to this salary structure."})
                    continue
                try:
                    self._check_employee_access(assignment.employee)
                except Exception as e:
                    errors.append({'employee': employee_id, 'errors': flatten_error(e)})
                    continue
                if effective_to and effective_to < assignment.effective_from:
                    errors.append({
                        'employee': employee_id,
                        'errors': f"Effective to date cannot be before effective from date ({assignment.effective_from})."
                    })

            if errors:
                raise ValidationError({'details': errors})

            removed = []
            for employee_id in employee_ids:
                assignment = assignments[employee_id]
                if effective_to:
                    assignment.effective_to = effective_to
                    assignment.is_active = False
                    assignment.save()
                else:
                    assignment.delete()
                removed.append({
                    'employee': employee_id,
                    'employee_full_name': assignment.employee.employee_full_name(),
                    'action': 'deactivated' if effective_to else 'deleted',
                })

            self.log_action(
                request=self.request,
                action='UPDATE' if effective_to else 'DELETE',
                model_name='SalaryStructure',
                record_id=pk,
                changes={
                    'action': 'remove_employees',
                    'effective_to': str(effective_to) if effective_to else None,
                    'removed': removed,
                }
            )
            return {
                'message': f"Removed {len(removed)} employee(s) from '{salary_structure.structure_name}'",
                'removed': removed,
            }
        except Exception:
            raise
