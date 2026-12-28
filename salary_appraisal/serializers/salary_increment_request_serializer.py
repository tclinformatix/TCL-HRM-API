"""
Serializers for salary increment requests.

The approval chain runs on the ERP signatory engine (task type
``salary_increment_request``), so the detail serializer reads signatory state from
there the same way the resignation and termination serializers do.

Every final value is set while the request is a draft. The create serializer does not
take ``employee`` from the payload; pass the employee in the context instead:

    SalaryIncrementRequestCreateSerializer(
        data=request.data,
        context={'request': request, 'employee': employee, 'created_by_hr': False},
    )
"""

from datetime import date

from rest_framework import serializers

from business_company.models import CompanyDepartment, CompanyLocation, Designation
from employee.serializer.employee_serializer.base_serializer import EmployeeSummaryMixin, FileURLMixin
from service_payroll.models import SalaryStructure
from ..models import OPEN_SALARY_INCREMENT_STATUSES, SalaryIncrementRequest
from .common import (
    SignatoryReadMixin,
    current_salary_assignment,
    delete_document_on_commit,
    designation_details,
    named_details,
    salary_structure_details,
    validate_final_fields_company,
    validate_supporting_document,
)

# Must match TASK_TYPE in utils/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = 'salary_increment_request'

EDITABLE_STATUSES = ('draft',)
MAX_INCREMENT_PERCENTAGE = 1000


class HROnlyDocumentMixin:
    """``document`` is HR's: without ``hr_side`` in the context it is neither shown nor accepted."""

    def get_fields(self):
        fields = super().get_fields()
        if not self.context.get('hr_side'):
            fields.pop('document', None)
        return fields


class SalaryIncrementRequestListSerializer(EmployeeSummaryMixin, serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = SalaryIncrementRequest
        fields = [
            'id', 'employee_details', 'status', 'status_display',
            'current_salary', 'increment_percentage', 'final_salary',
            'effective_from', 'effective_to', 'created_by_hr', 'is_applied', 'created_at',
            'can_edit',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_can_edit(self, obj):
        return obj.status in EDITABLE_STATUSES


class SalaryIncrementRequestDetailSerializer(
    HROnlyDocumentMixin, SignatoryReadMixin, FileURLMixin, EmployeeSummaryMixin, serializers.ModelSerializer,
):
    document = serializers.SerializerMethodField()
    employee_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    current_designation_details = serializers.SerializerMethodField()
    current_salary_structure_details = serializers.SerializerMethodField()
    current_working_location_details = serializers.SerializerMethodField()
    current_department_details = serializers.SerializerMethodField()
    final_designation_details = serializers.SerializerMethodField()
    final_salary_structure_details = serializers.SerializerMethodField()
    final_working_location_details = serializers.SerializerMethodField()
    final_department_details = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    signatory_task_type = SIGNATORY_TASK_TYPE
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = SalaryIncrementRequest
        fields = [
            'id', 'employee_details', 'status', 'status_display', 'created_by_hr',
            'current_salary', 'increment_percentage', 'final_increment', 'final_salary',
            'current_designation_details', 'current_salary_structure_details',
            'current_working_location_details', 'current_department_details',
            'final_designation', 'final_designation_details',
            'final_salary_structure', 'final_salary_structure_details',
            'final_working_location', 'final_working_location_details',
            'final_department', 'final_department_details',
            'effective_from', 'effective_to', 'remarks', 'document',
            'is_applied', 'applied_at', 'created_at', 'updated_at',
            'signatory_details', 'signatory_history',
            'can_edit', 'can_cancel', 'can_submit', 'can_delete',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_document(self, obj):
        return self.build_file_url(obj.document)

    # The employee's present designation, structure, location and department, so the
    # reader can compare them with the finals. They are live, not a snapshot: once the
    # increment is applied they read the same as the finals.
    def get_current_designation_details(self, obj):
        return designation_details(obj.employee.employee_designation)

    def get_current_salary_structure_details(self, obj):
        assignment = current_salary_assignment(obj.employee)
        return salary_structure_details(assignment.salary_structure if assignment else None)

    def get_current_working_location_details(self, obj):
        return named_details(obj.employee.employee_working_location)

    def get_current_department_details(self, obj):
        return named_details(obj.employee.employee_department)

    def get_final_designation_details(self, obj):
        return designation_details(obj.final_designation)

    def get_final_salary_structure_details(self, obj):
        return salary_structure_details(obj.final_salary_structure)

    def get_final_working_location_details(self, obj):
        return named_details(obj.final_working_location)

    def get_final_department_details(self, obj):
        return named_details(obj.final_department)

    def get_can_edit(self, obj):
        return obj.status in EDITABLE_STATUSES

    def get_can_cancel(self, obj):
        # return obj.status in self.context.get('cancellable_statuses', EDITABLE_STATUSES)
        return False

    def get_can_submit(self, obj):
        return obj.status == 'draft'

    def get_can_delete(self, obj):
        return obj.status == 'draft'


class SalaryIncrementRequestWriteSerializer(HROnlyDocumentMixin, serializers.ModelSerializer):
    """
    Shared validation for create/update. ``status``, ``current_salary`` and
    ``final_increment`` are server-owned: status moves through
    submit and the signatory handler, and the model works out the final salary from
    the current salary and the increment percentage on save.

    ``final_salary`` may be sent instead of the percentage. It is then kept exactly and
    the percentage follows from it.
    """

    final_salary = serializers.DecimalField(max_digits=15, decimal_places=2, required=False)

    final_designation = serializers.PrimaryKeyRelatedField(queryset=Designation.objects.all(), required=False, allow_null=True)
    final_salary_structure = serializers.PrimaryKeyRelatedField(queryset=SalaryStructure.objects.all(), required=False, allow_null=True)
    final_working_location = serializers.PrimaryKeyRelatedField(queryset=CompanyLocation.objects.all(), required=False, allow_null=True)
    final_department = serializers.PrimaryKeyRelatedField(queryset=CompanyDepartment.objects.all(), required=False, allow_null=True)

    class Meta:
        model = SalaryIncrementRequest
        fields = [
            'id', 'increment_percentage', 'final_salary',
            'final_designation', 'final_salary_structure', 'final_working_location', 'final_department',
            'effective_from', 'effective_to', 'remarks', 'document',
        ]
        read_only_fields = ['id']

    def _resolve_salary(self, attrs, current_salary):
        """Record whether the final salary or the percentage is the value that was entered."""
        if 'final_salary' in attrs:
            final_salary = attrs['final_salary']
            if final_salary <= (current_salary or 0):
                raise serializers.ValidationError(
                    {'final_salary': 'Final salary must be greater than the current salary.'}
                )
            if current_salary:
                percentage = SalaryIncrementRequest.percentage_for(current_salary, final_salary)
                if percentage > MAX_INCREMENT_PERCENTAGE:
                    raise serializers.ValidationError(
                        {'final_salary': f"The increment cannot exceed {MAX_INCREMENT_PERCENTAGE}%."}
                    )
            attrs.pop('increment_percentage', None)
            attrs['is_final_salary_fixed'] = True
        elif 'increment_percentage' in attrs and (
            self.instance is None or attrs['increment_percentage'] != self.instance.increment_percentage
        ):
            # Sending the same percentage back must not replace an entered final salary.
            attrs['is_final_salary_fixed'] = False
        return attrs

    def _request_employee(self):
        if self.instance is not None:
            return self.instance.employee
        return self.context.get('employee')

    def validate_increment_percentage(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Increment percentage must be greater than zero.")
        if value > MAX_INCREMENT_PERCENTAGE:
            raise serializers.ValidationError(f"Increment percentage cannot exceed {MAX_INCREMENT_PERCENTAGE}%.")
        return value

    def validate_effective_from(self, value):
        # Leaving an already-saved date untouched must not fail just because time passed.
        unchanged = self.instance is not None and value == self.instance.effective_from
        if value and value < date.today() and not unchanged:
            raise serializers.ValidationError("Effective from cannot be in the past.")
        return value

    def validate_document(self, value):
        return validate_supporting_document(value)

    def validate_remarks(self, value):
        if isinstance(value, str):
            value = value.strip()
        return value or None

    def validate(self, attrs):
        effective_from = attrs.get('effective_from', getattr(self.instance, 'effective_from', None))
        effective_to = attrs.get('effective_to', getattr(self.instance, 'effective_to', None))
        if effective_from and effective_to and effective_to < effective_from:
            raise serializers.ValidationError({'effective_to': 'Effective to cannot be before effective from.'})

        employee = self._request_employee()
        validate_final_fields_company(attrs, getattr(employee, 'employee_company_id', None))
        return attrs


class SalaryIncrementRequestCreateSerializer(SalaryIncrementRequestWriteSerializer):

    def validate(self, attrs):
        attrs = super().validate(attrs)
        employee = self._context_employee()
        if not employee.employee_company_id:
            raise serializers.ValidationError("Employee is not assigned to a company.")
        if employee.employee_status != 'Active':
            raise serializers.ValidationError(
                f"Salary increments can only be requested for an active employee. Current status is '{employee.employee_status}'."
            )
        open_request = SalaryIncrementRequest.objects.filter(
            employee=employee, status__in=OPEN_SALARY_INCREMENT_STATUSES,
        ).first()
        if open_request:
            raise serializers.ValidationError(
                f"Employee already has a salary increment request in {open_request.get_status_display()} status."
            )
        assignment = current_salary_assignment(employee)
        if assignment is None:
            raise serializers.ValidationError("Employee has no active salary structure.")
        attrs['current_salary'] = assignment.salary_amount
        return self._resolve_salary(attrs, assignment.salary_amount)

    def create(self, validated_data):
        employee = self._context_employee()
        validated_data['employee'] = employee
        validated_data['company_id'] = employee.employee_company_id
        validated_data['status'] = 'draft'
        validated_data['created_by_hr'] = bool(self.context.get('created_by_hr', False))
        return super().create(validated_data)

    def _context_employee(self):
        employee = self.context.get('employee')
        if employee is None:
            raise serializers.ValidationError("Current user does not have an employee instance.")
        return employee


class SalaryIncrementRequestUpdateSerializer(SalaryIncrementRequestWriteSerializer):

    def validate(self, attrs):
        if self.instance is not None and self.instance.status not in EDITABLE_STATUSES:
            raise serializers.ValidationError(
                f"Cannot update a salary increment request in {self.instance.get_status_display()} status. "
                f"Only draft requests can be updated."
            )
        attrs = super().validate(attrs)
        return self._resolve_salary(attrs, self.instance.current_salary)

    def update(self, instance, validated_data):
        old_name = instance.document.name if instance.document else None
        storage = instance.document.storage
        instance = super().update(instance, validated_data)
        if 'document' in validated_data:
            delete_document_on_commit(old_name, storage)
        return instance
