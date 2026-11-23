"""
Salary appraisals: HR's direct ones, and the ones the yearly policy creates.

Neither goes through a signatory chain. An HR appraisal is applied on its effective date
as soon as it is saved; an auto-created one waits for HR to approve or reject it.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from ..models import CompanySalaryAppraisalSettings, SalaryAppraisal
from ..serializers.common import (
    current_salary_assignment, designation_details, named_details, salary_structure_details,
)
from ..serializers.salary_appraisal_serializer import (
    AutoSalaryAppraisalApproveSerializer,
    SalaryAppraisalCreateSerializer,
    SalaryAppraisalDetailSerializer,
    SalaryAppraisalListSerializer,
    SalaryAppraisalUpdateSerializer,
)
from .utils_schedule import appraisal_task_name, apply_on, cancel

MODEL_NAME = 'SalaryAppraisal'


class _SalaryAppraisalUtils(AuditLogMixin):

    AUTO_CREATED = False

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def _queryset(self):
        return SalaryAppraisal.objects.select_related(
            'company', 'employee', 'employee__employee_department', 'employee__employee_designation',
            'current_designation', 'current_salary_structure', 'current_working_location', 'current_department',
            'final_designation', 'final_salary_structure', 'final_working_location', 'final_department',
        ).filter(auto_created=self.AUTO_CREATED)

    def _get_appraisal(self, pk, lock=False):
        queryset = self._queryset()
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        salary_appraisal = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(
            self.request,
            salary_appraisal.company_id,
            salary_appraisal.employee.employee_working_location_id if salary_appraisal.employee else None,
        )
        return salary_appraisal

    def _detail(self, salary_appraisal):
        return SalaryAppraisalDetailSerializer(salary_appraisal).data

    def utils(self):
        builder = MetadataBuilder(self.request)
        if self.request.query_params.get("static", "false") == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("appraisal_types", SalaryAppraisal.CATEGORY)
            builder.add_choices("action_types", SalaryAppraisal.ACTION_TYPES)
            builder.add_choices("approval_status", SalaryAppraisal.STATUS_CHOICES)
        if self.request.query_params.get("employee", "false") == "true":
            builder.add_employee(status=['Active'])
        if self.request.query_params.get("designation", "false") == "true":
            builder.add_designation()
        if self.request.query_params.get("salary_structure", "false") == "true":
            builder.add_salary_structure()
        if self.request.query_params.get("location", "false") == "true":
            builder.add_location()
        if self.request.query_params.get("department", "false") == "true":
            builder.add_department()
        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)

            queryset = self._queryset().filter(
                company_id=company_id,
                employee__employee_working_location__in=self.locations,
            ).order_by('-created_at')

            employee_id = self.request.query_params.get("employee_id")
            appraisal_type = self.request.query_params.get("appraisal_type")
            action_type = self.request.query_params.get("action_type")
            is_applied = self.request.query_params.get("is_applied")
            approval_status = self.request.query_params.get("approval_status")
            search = self.request.query_params.get("search")
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if appraisal_type:
                queryset = queryset.filter(appraisal_type=appraisal_type)
            if action_type:
                queryset = queryset.filter(action_type=action_type)
            if is_applied in ('true', 'false'):
                queryset = queryset.filter(is_applied=is_applied == 'true')
            if approval_status:
                queryset = queryset.filter(auto_created_approval_status=approval_status)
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
            data = paginator.get_paginated_response(SalaryAppraisalListSerializer(page, many=True).data)
            self.log_action(request=self.request, action='READ', model_name=MODEL_NAME, record_id='all')
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return self._detail(self._get_appraisal(pk))
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            salary_appraisal = self._get_appraisal(pk, lock=True)
            if salary_appraisal.is_applied:
                raise ValidationError("Cannot delete an appraisal that has already been applied.")
            data = self._detail(salary_appraisal)
            cancel(appraisal_task_name(salary_appraisal))
            salary_appraisal.delete()
            self.log_action(request=self.request, action='DELETE', model_name=MODEL_NAME, record_id=pk, changes=data)
            return {"detail": "Salary appraisal deleted successfully."}
        except Exception:
            raise


class HRSalaryAppraisalUtils(_SalaryAppraisalUtils):
    """Appraisals HR raises directly, applied on their effective date."""

    def current_salary(self):
        """An employee's salary structure today, for the appraisal form."""
        try:
            from employee.models import EmployeeBasicInformation
            from service_payroll.serializers import EmployeeSalaryStructureDetailSerializer
            employee_id = self.request.query_params.get("employee_id")
            if not employee_id:
                raise ValidationError("employee_id is required")
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)
            self._check_employee_access(employee)
            assignment = current_salary_assignment(employee)
            if assignment is None:
                raise ValidationError("No active salary structure found")
            data = dict(EmployeeSalaryStructureDetailSerializer(assignment).data)
            # The employee's placement today, so the form can default the final_* fields to it.
            data["current_placement"] = {
                "designation": designation_details(employee.employee_designation),
                "salary_structure": salary_structure_details(assignment.salary_structure),
                "working_location": named_details(employee.employee_working_location),
                "department": named_details(employee.employee_department),
            }
            return data
        except Exception:
            raise

    def _check_employee_access(self, employee):
        PrivateUserData.can_action(
            self.request, employee.employee_company_id, employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'",
        )

    @staticmethod
    def _snapshot_current(salary_appraisal, target_final_salary=None):
        """
        Copy the employee's present state into the ``current_*`` columns and default the finals to it.
        With ``target_final_salary`` the final salary is kept exactly and ``change_by`` /
        ``appraisal_type`` are derived from it (``no_change`` when it equals the current salary);
        otherwise the final salary is computed from ``change_by``.
        """
        employee = salary_appraisal.employee
        assignment = current_salary_assignment(employee)
        if assignment is None:
            raise ValidationError("Employee has no active salary structure.")
        salary_appraisal.current_salary = assignment.salary_amount
        salary_appraisal.current_salary_structure = assignment.salary_structure
        salary_appraisal.current_designation = employee.employee_designation
        salary_appraisal.current_department = employee.employee_department
        salary_appraisal.current_working_location = employee.employee_working_location
        salary_appraisal.final_designation = salary_appraisal.final_designation or salary_appraisal.current_designation
        salary_appraisal.final_salary_structure = salary_appraisal.final_salary_structure or salary_appraisal.current_salary_structure
        salary_appraisal.final_department = salary_appraisal.final_department or salary_appraisal.current_department
        salary_appraisal.final_working_location = salary_appraisal.final_working_location or salary_appraisal.current_working_location
        if target_final_salary is None:
            salary_appraisal.final_salary = salary_appraisal.get_final_salary()
            return

        current_salary = salary_appraisal.current_salary or Decimal('0')
        if target_final_salary == current_salary:
            # Promotion or demotion that keeps the salary as it is
            salary_appraisal.appraisal_type = 'no_change'
            salary_appraisal.change_by = Decimal('0')
            salary_appraisal.final_salary = current_salary
            return
        if current_salary <= 0:
            raise ValidationError({'final_salary': "Employee's current salary is zero; set the change by percentage instead."})
        change_by = (abs(target_final_salary - current_salary) / current_salary * 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if change_by <= 0:
            raise ValidationError({'final_salary': 'Change from the current salary is too small (under 0.01%).'})
        salary_appraisal.appraisal_type = 'increment' if target_final_salary > current_salary else 'decrement'
        salary_appraisal.change_by = change_by
        salary_appraisal.final_salary = target_final_salary

    @staticmethod
    def _validate_action(salary_appraisal):
        """
        A promotion or demotion must move the employee to another designation; the salary may
        stay. A salary change must change the salary. Either way something must change.
        """
        if salary_appraisal.action_type in ('promotion', 'demotion'):
            if salary_appraisal.final_designation_id == salary_appraisal.current_designation_id:
                label = salary_appraisal.get_action_type_display().lower()
                raise ValidationError({'final_designation': f'A {label} must change the designation.'})
        elif salary_appraisal.appraisal_type == 'no_change':
            raise ValidationError({'final_salary': 'Final salary must differ from the current salary for a salary change.'})

    @staticmethod
    def _apply_exclusion(salary_appraisal, exclude):
        """``exclude`` keeps the employee out of the next yearly auto-increment."""
        if exclude is None:
            return
        settings = CompanySalaryAppraisalSettings.objects.filter(company_id=salary_appraisal.company_id).first()
        if settings is None:
            if exclude:
                raise ValidationError({'exclude': "No salary appraisal settings found for this company."})
            return
        if exclude:
            settings.skip_employees.add(salary_appraisal.employee)
        else:
            settings.skip_employees.remove(salary_appraisal.employee)

    @staticmethod
    def _schedule(salary_appraisal):
        from ..tasks import apply_salary_appraisal
        return apply_on(
            apply_salary_appraisal,
            appraisal_task_name(salary_appraisal),
            salary_appraisal.pk,
            salary_appraisal.effective_from,
            f'Apply salary appraisal for employee {salary_appraisal.employee.employee_id} '
            f'on {salary_appraisal.effective_from}',
        )

    @transaction.atomic
    def create(self):
        try:
            serializer = SalaryAppraisalCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            validated_data = dict(serializer.validated_data)
            exclude = validated_data.pop('exclude', None)
            target_final_salary = validated_data.pop('final_salary', None)
            employee = validated_data['employee']
            self._check_employee_access(employee)

            salary_appraisal = SalaryAppraisal(company_id=employee.employee_company_id, **validated_data)
            self._snapshot_current(salary_appraisal, target_final_salary)
            self._validate_action(salary_appraisal)
            salary_appraisal.save()
            self._apply_exclusion(salary_appraisal, exclude)
            outcome = self._schedule(salary_appraisal)

            data = self._detail(salary_appraisal)
            self.log_action(request=self.request, action='CREATE', model_name=MODEL_NAME, record_id=salary_appraisal.pk, changes=data)
            return {**data, 'schedule': outcome}
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            salary_appraisal = self._get_appraisal(pk, lock=True)
            old_data = self._detail(salary_appraisal)
            serializer = SalaryAppraisalUpdateSerializer(salary_appraisal, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            validated_data = dict(serializer.validated_data)
            exclude = validated_data.pop('exclude', None)
            if not validated_data and exclude is None:
                raise ValidationError("No valid fields provided for update.")

            target_final_salary = validated_data.pop('final_salary', None)
            if target_final_salary is None and 'change_by' not in validated_data and 'appraisal_type' not in validated_data:
                # Untouched salary change: keep the stored final salary rather than re-rounding it from change_by
                target_final_salary = salary_appraisal.final_salary
            for field, value in validated_data.items():
                setattr(salary_appraisal, field, value)
            self._snapshot_current(salary_appraisal, target_final_salary)
            self._validate_action(salary_appraisal)
            salary_appraisal.save()
            self._apply_exclusion(salary_appraisal, exclude)
            outcome = self._schedule(salary_appraisal)

            new_data = self._detail(salary_appraisal)
            self.log_action(
                request=self.request, action='UPDATE', model_name=MODEL_NAME, record_id=pk,
                changes=self._get_changes(old_data, new_data),
            )
            return {**new_data, 'schedule': outcome}
        except Exception:
            raise


class AutoSalaryAppraisalUtils(_SalaryAppraisalUtils):
    """Appraisals the yearly policy creates; HR approves (applying them now) or rejects them."""

    AUTO_CREATED = True

    def _get_pending(self, pk):
        salary_appraisal = self._get_appraisal(pk, lock=True)
        if salary_appraisal.auto_created_approval_status != 'Pending':
            raise ValidationError(
                f"Only a pending appraisal can be decided. This one is {salary_appraisal.auto_created_approval_status.lower()}."
            )
        return salary_appraisal

    @transaction.atomic
    def approve(self, pk):
        try:
            from ..tasks import apply_appraisal
            salary_appraisal = self._get_pending(pk)
            serializer = AutoSalaryAppraisalApproveSerializer(
                data=self.request.data, context={'appraisal': salary_appraisal},
            )
            serializer.is_valid(raise_exception=True)
            for field, value in serializer.validated_data.items():
                if value is not None:
                    setattr(salary_appraisal, field, value)
            salary_appraisal.final_salary = salary_appraisal.get_final_salary()
            salary_appraisal.effective_from = salary_appraisal.effective_from or timezone.localdate()
            salary_appraisal.auto_created_approval_status = 'Approved'
            salary_appraisal.save()

            result = apply_appraisal(salary_appraisal)
            if not result.get('success'):
                raise ValidationError(result.get('error'))

            data = self._detail(salary_appraisal)
            self.log_action(
                request=self.request, action='UPDATE', model_name=MODEL_NAME, record_id=pk,
                changes={'action': 'approve', **{k: str(v) for k, v in serializer.validated_data.items()}},
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def reject(self, pk):
        try:
            salary_appraisal = self._get_pending(pk)
            salary_appraisal.auto_created_approval_status = 'Rejected'
            salary_appraisal.save(update_fields=['auto_created_approval_status', 'updated_at'])
            self.log_action(
                request=self.request, action='UPDATE', model_name=MODEL_NAME, record_id=pk,
                changes={'action': 'reject'},
            )
            return self._detail(salary_appraisal)
        except Exception:
            raise
