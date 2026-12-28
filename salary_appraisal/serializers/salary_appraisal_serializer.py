"""
Serializers for HR-created and auto-created salary appraisals.

HR's own go through the ERP signatory engine (task type ``salary_appraisal``) and use the
``HR*`` serializers. The yearly policy task creates the auto ones, which HR approves or
rejects directly; their serializers never ask ERP anything.
"""

from rest_framework import serializers

from business_company.models import CompanyDepartment, CompanyLocation, Designation
from employee.models import EmployeeBasicInformation
from employee.serializer.employee_serializer.base_serializer import EmployeeSummaryMixin, FileURLMixin
from service_payroll.models import SalaryStructure
from ..models import SalaryAppraisal
from .common import (
    SignatoryReadMixin,
    company_details,
    designation_details,
    named_details,
    salary_structure_details,
    validate_final_fields_company,
    validate_supporting_document,
)

# Must match TASK_TYPE in utils/utils_appraisal_signatory_handler.py
SIGNATORY_TASK_TYPE = 'salary_appraisal'


class SalaryAppraisalListSerializer(EmployeeSummaryMixin, serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    appraisal_type_display = serializers.CharField(source='get_appraisal_type_display', read_only=True)
    action_type_display = serializers.CharField(source='get_action_type_display', read_only=True)

    class Meta:
        model = SalaryAppraisal
        fields = [
            'id', 'employee_details', 'action_type', 'action_type_display',
            'appraisal_type', 'appraisal_type_display',
            'current_salary', 'change_by', 'final_salary',
            'current_designation_title', 'final_designation_title',
            'effective_from', 'effective_to', 'is_applied',
            'auto_created', 'auto_created_approval_status', 'created_at',
        ]
        read_only_fields = fields

    current_designation_title = serializers.CharField(source='current_designation.title', read_only=True, default=None)
    final_designation_title = serializers.CharField(source='final_designation.title', read_only=True, default=None)

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)


class SalaryAppraisalDetailSerializer(EmployeeSummaryMixin, serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()
    employee_details = serializers.SerializerMethodField()
    appraisal_type_display = serializers.CharField(source='get_appraisal_type_display', read_only=True)
    action_type_display = serializers.CharField(source='get_action_type_display', read_only=True)
    current_designation_details = serializers.SerializerMethodField()
    current_salary_structure_details = serializers.SerializerMethodField()
    current_working_location_details = serializers.SerializerMethodField()
    current_department_details = serializers.SerializerMethodField()
    final_designation_details = serializers.SerializerMethodField()
    final_salary_structure_details = serializers.SerializerMethodField()
    final_working_location_details = serializers.SerializerMethodField()
    final_department_details = serializers.SerializerMethodField()
    is_skipped_from_policy = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_approve = serializers.SerializerMethodField()
    can_reject = serializers.SerializerMethodField()

    class Meta:
        model = SalaryAppraisal
        fields = [
            'id', 'company_details', 'employee_details',
            'action_type', 'action_type_display',
            'appraisal_type', 'appraisal_type_display',
            'current_salary', 'change_by', 'final_salary',
            'current_designation_details', 'current_salary_structure_details',
            'current_working_location_details', 'current_department_details',
            'final_designation_details', 'final_salary_structure_details',
            'final_working_location_details', 'final_department_details',
            'effective_from', 'effective_to', 'is_applied', 'applied_at',
            'auto_created', 'auto_created_approval_status', 'is_skipped_from_policy',
            'created_at', 'updated_at',
            'can_edit', 'can_delete', 'can_approve', 'can_reject',
        ]
        read_only_fields = fields

    def get_company_details(self, obj):
        return company_details(obj.company)

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_current_designation_details(self, obj):
        return designation_details(obj.current_designation)

    def get_current_salary_structure_details(self, obj):
        return salary_structure_details(obj.current_salary_structure)

    def get_current_working_location_details(self, obj):
        return named_details(obj.current_working_location)

    def get_current_department_details(self, obj):
        return named_details(obj.current_department)

    def get_final_designation_details(self, obj):
        return designation_details(obj.final_designation)

    def get_final_salary_structure_details(self, obj):
        return salary_structure_details(obj.final_salary_structure)

    def get_final_working_location_details(self, obj):
        return named_details(obj.final_working_location)

    def get_final_department_details(self, obj):
        return named_details(obj.final_department)

    def get_is_skipped_from_policy(self, obj):
        settings = getattr(obj.company, 'salary_appraisal_settings', None) if obj.company else None
        return bool(settings and obj.employee_id and settings.skip_employees.filter(pk=obj.employee_id).exists())

    def _auto_pending(self, obj):
        return obj.auto_created and obj.auto_created_approval_status == 'Pending'

    def get_can_edit(self, obj):
        return not obj.auto_created and not obj.is_applied

    def get_can_delete(self, obj):
        return not obj.is_applied and (not obj.auto_created or self._auto_pending(obj))

    def get_can_approve(self, obj):
        return self._auto_pending(obj)

    def get_can_reject(self, obj):
        return self._auto_pending(obj)


class HRSalaryAppraisalListSerializer(SalaryAppraisalListSerializer):
    approval_status_display = serializers.CharField(source='get_approval_status_display', read_only=True)

    class Meta(SalaryAppraisalListSerializer.Meta):
        fields = SalaryAppraisalListSerializer.Meta.fields + [
            'approval_status', 'approval_status_display', 'workflow_status',
        ]
        read_only_fields = fields


class HRSalaryAppraisalDetailSerializer(SignatoryReadMixin, FileURLMixin, SalaryAppraisalDetailSerializer):
    document = serializers.SerializerMethodField()
    signatory_task_type = SIGNATORY_TASK_TYPE
    approval_status_display = serializers.CharField(source='get_approval_status_display', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta(SalaryAppraisalDetailSerializer.Meta):
        fields = SalaryAppraisalDetailSerializer.Meta.fields + [
            'approval_status', 'approval_status_display', 'workflow_status',
            'signatory_details', 'signatory_history', 'can_submit', 'document',
        ]
        read_only_fields = fields

    def get_document(self, obj):
        return self.build_file_url(obj.document)

    def signatory_status(self, obj):
        return obj.approval_status

    def get_is_skipped_from_policy(self, obj):
        # Until approval the choice is only recorded, not yet made on the skip list.
        if not obj.may_be_applied and obj.exclude_from_policy is not None:
            return obj.exclude_from_policy
        return super().get_is_skipped_from_policy(obj)

    def get_can_edit(self, obj):
        return obj.approval_status == 'draft'

    def get_can_submit(self, obj):
        return obj.approval_status == 'draft'

    def get_can_delete(self, obj):
        # One scheduled before approval existed can still be withdrawn.
        return not obj.is_applied and obj.approval_status in (None, 'draft')


class SalaryAppraisalWriteSerializer(serializers.ModelSerializer):
    """
    HR's direct appraisal. The ``current_*`` snapshot is taken from the employee by the
    util, never from the payload. ``exclude`` adds the employee to the company's
    auto-increment skip list (or removes them when false) once the appraisal is approved.
    ``final_salary`` may be sent instead of ``change_by``: the util keeps it exactly and
    derives ``change_by`` and ``appraisal_type`` from it against the current salary.
    ``action_type`` says what is applied: a promotion or demotion (the designation must
    change, the salary may stay) or a salary change only (the salary must change).
    """

    employee = serializers.PrimaryKeyRelatedField(queryset=EmployeeBasicInformation.objects.select_related('employee_company'))
    final_designation = serializers.PrimaryKeyRelatedField(queryset=Designation.objects.all(), required=False, allow_null=True)
    final_salary_structure = serializers.PrimaryKeyRelatedField(queryset=SalaryStructure.objects.all(), required=False, allow_null=True)
    final_working_location = serializers.PrimaryKeyRelatedField(queryset=CompanyLocation.objects.all(), required=False, allow_null=True)
    final_department = serializers.PrimaryKeyRelatedField(queryset=CompanyDepartment.objects.all(), required=False, allow_null=True)
    effective_from = serializers.DateField()
    exclude = serializers.BooleanField(required=False, write_only=True)
    final_salary = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=0, required=False, write_only=True)

    class Meta:
        model = SalaryAppraisal
        fields = [
            'id', 'employee', 'action_type', 'appraisal_type', 'change_by', 'final_salary',
            'final_designation', 'final_salary_structure', 'final_working_location', 'final_department',
            'effective_from', 'effective_to', 'exclude', 'document',
        ]
        read_only_fields = ['id']

    def _employee(self, attrs):
        return attrs.get('employee', getattr(self.instance, 'employee', None))

    def validate_document(self, value):
        return validate_supporting_document(value)

    def validate_change_by(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Change must be greater than zero.")
        return value

    def validate(self, attrs):
        if 'final_salary' in attrs:
            # change_by and appraisal_type are derived from final_salary by the util
            attrs.pop('change_by', None)
            attrs.pop('appraisal_type', None)
        elif attrs.get('appraisal_type') == 'no_change':
            raise serializers.ValidationError({'final_salary': 'Send final_salary to keep the salary unchanged.'})
        elif self.instance is None and 'change_by' not in attrs:
            raise serializers.ValidationError({'change_by': 'Provide either change_by or final_salary.'})
        else:
            appraisal_type = attrs.get('appraisal_type', getattr(self.instance, 'appraisal_type', 'increment'))
            change_by = attrs.get('change_by', getattr(self.instance, 'change_by', None))
            if appraisal_type == 'decrement' and change_by is not None and change_by > 100:
                raise serializers.ValidationError({'change_by': 'A decrement cannot exceed 100%.'})

        effective_from = attrs.get('effective_from', getattr(self.instance, 'effective_from', None))
        effective_to = attrs.get('effective_to', getattr(self.instance, 'effective_to', None))
        if effective_from and effective_to and effective_to < effective_from:
            raise serializers.ValidationError({'effective_to': 'Effective to cannot be before effective from.'})

        employee = self._employee(attrs)
        validate_final_fields_company(attrs, getattr(employee, 'employee_company_id', None))
        return attrs


class SalaryAppraisalCreateSerializer(SalaryAppraisalWriteSerializer):
    pass


class SalaryAppraisalUpdateSerializer(SalaryAppraisalWriteSerializer):
    """The employee is fixed once an appraisal exists."""

    class Meta(SalaryAppraisalWriteSerializer.Meta):
        read_only_fields = ['id', 'employee']

    def validate(self, attrs):
        if self.instance is not None and self.instance.is_applied:
            raise serializers.ValidationError("Cannot update an appraisal that has already been applied.")
        if self.instance is not None and self.instance.auto_created:
            raise serializers.ValidationError("Auto-created appraisals are approved or rejected, not edited.")
        if self.instance is not None and self.instance.approval_status != 'draft':
            raise serializers.ValidationError("Only a draft appraisal can be updated.")
        return super().validate(attrs)


class AutoSalaryAppraisalApproveSerializer(serializers.Serializer):
    """HR may adjust an auto-created appraisal while approving it; every field is optional."""

    change_by = serializers.DecimalField(max_digits=15, decimal_places=2, required=False, allow_null=True)
    final_designation = serializers.PrimaryKeyRelatedField(queryset=Designation.objects.all(), required=False, allow_null=True)
    final_salary_structure = serializers.PrimaryKeyRelatedField(queryset=SalaryStructure.objects.all(), required=False, allow_null=True)
    final_working_location = serializers.PrimaryKeyRelatedField(queryset=CompanyLocation.objects.all(), required=False, allow_null=True)
    final_department = serializers.PrimaryKeyRelatedField(queryset=CompanyDepartment.objects.all(), required=False, allow_null=True)

    def validate_change_by(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Change must be greater than zero.")
        return value

    def validate(self, attrs):
        appraisal = self.context['appraisal']
        validate_final_fields_company(attrs, appraisal.company_id)
        return attrs

