"""
Employee salary structure — the per-employee assignment of a company salary
structure, optionally overriding its base salary or hourly rate.

The model allows only one assignment per employee (``EmployeeSalaryStructure.clean``),
so this block is treated as one-per-employee like the other profile blocks.
"""

from decimal import Decimal

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from service_payroll.models import EmployeeSalaryStructure
from utils.storage_helpers import validate_supporting_document
from .base_serializer import EmployeeSummaryMixin, FileURLMixin, WriteValidationMixin


BASE_SALARY = 'BASE_SALARY'
HOURLY_RATE = 'HOURLY_RATE'

FILE_FIELDS = ('salary_document',)

# Dates arrive from several front-end pickers.
DATE_INPUT_FORMATS = ['%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y']


class SalaryStructureMixin:
    """Resolves what the employee is actually paid, override or structure default."""

    @staticmethod
    def effective_salary_type(obj):
        if obj.custom_base_salary and obj.custom_base_salary > 0:
            return BASE_SALARY
        if obj.custom_hourly_rate and obj.custom_hourly_rate > 0:
            return HOURLY_RATE
        structure = obj.salary_structure
        if not structure:
            return None
        return BASE_SALARY if structure.base_salary else HOURLY_RATE

    def effective_base_salary(self, obj):
        if obj.custom_base_salary and obj.custom_base_salary > 0:
            return obj.custom_base_salary
        if obj.custom_hourly_rate and obj.custom_hourly_rate > 0:
            return None
        return obj.salary_structure.base_salary if obj.salary_structure else None

    def effective_hourly_rate(self, obj):
        if obj.custom_base_salary and obj.custom_base_salary > 0:
            return None
        if obj.custom_hourly_rate and obj.custom_hourly_rate > 0:
            return obj.custom_hourly_rate
        return obj.salary_structure.hourly_rate if obj.salary_structure else None

    @staticmethod
    def is_overridden(obj):
        return bool(
            (obj.custom_base_salary and obj.custom_base_salary > 0)
            or (obj.custom_hourly_rate and obj.custom_hourly_rate > 0)
        )


class EmployeeSalaryStructureListSerializer(SalaryStructureMixin,
                                            serializers.ModelSerializer):
    """Minimum payload for a salary assignment list/grid."""

    employee_full_name = serializers.SerializerMethodField()
    structure_name = serializers.CharField(source='salary_structure.structure_name', read_only=True)
    salary_type = serializers.SerializerMethodField()
    base_salary = serializers.SerializerMethodField()
    hourly_rate = serializers.SerializerMethodField()
    is_overridden = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id',
            'employee',
            'employee_full_name',
            'salary_structure',
            'structure_name',
            'salary_type',
            'base_salary',
            'hourly_rate',
            'is_overridden',
            'effective_from',
            'effective_to',
            'is_active',
        ]

    def get_employee_full_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_salary_type(self, obj):
        return self.effective_salary_type(obj)

    def get_base_salary(self, obj):
        return self.effective_base_salary(obj)

    def get_hourly_rate(self, obj):
        return self.effective_hourly_rate(obj)

    def get_is_overridden(self, obj):
        return self.is_overridden(obj)


class EmployeeSalaryStructureDetailSerializer(FileURLMixin,
                                              EmployeeSummaryMixin,
                                              SalaryStructureMixin,
                                              serializers.ModelSerializer):
    """Everything about the assignment, plus what it resolves to."""

    employee_details = serializers.SerializerMethodField()
    salary_structure_details = serializers.SerializerMethodField()

    salary_type = serializers.SerializerMethodField()
    base_salary = serializers.SerializerMethodField()
    hourly_rate = serializers.SerializerMethodField()
    is_overridden = serializers.SerializerMethodField()
    monthly_salary_amount = serializers.SerializerMethodField()
    salary_document_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id',
            'employee',
            'employee_details',
            'salary_structure',
            'salary_structure_details',
            'custom_base_salary',
            'custom_hourly_rate',
            'salary_type',
            'base_salary',
            'hourly_rate',
            'is_overridden',
            'monthly_salary_amount',
            'effective_from',
            'effective_to',
            'is_active',
            'remarks',
            'salary_document',
            'salary_document_url',
            'created_at',
            'updated_at',
        ]

    def get_salary_document_url(self, obj):
        return self.file_url_of(obj, 'salary_document')

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_salary_structure_details(self, obj):
        structure = obj.salary_structure
        if not structure:
            return None
        return {
            'id': structure.id,
            'structure_name': structure.structure_name,
            'company_name': structure.company.name if structure.company else None,
            'salary_grade': str(structure.salary_grade) if structure.salary_grade else None,
            'base_salary': structure.base_salary,
            'hourly_rate': structure.hourly_rate,
            'is_active': structure.is_active,
            'description': structure.description,
        }

    def get_salary_type(self, obj):
        return self.effective_salary_type(obj)

    def get_base_salary(self, obj):
        return self.effective_base_salary(obj)

    def get_hourly_rate(self, obj):
        return self.effective_hourly_rate(obj)

    def get_is_overridden(self, obj):
        return self.is_overridden(obj)

    def get_monthly_salary_amount(self, obj):
        # Depends on the company attendance settings for hourly-rate structures,
        # which may be missing; a partial profile must not break the read.
        try:
            amount = obj.salary_amount
        except Exception:
            return None
        return Decimal(amount) if amount is not None else None


class EmployeeSalaryStructureWriteSerializer(WriteValidationMixin,
                                             serializers.ModelSerializer):

    effective_from = serializers.DateField(input_formats=DATE_INPUT_FORMATS)
    effective_to = serializers.DateField(
        required=False, allow_null=True, input_formats=DATE_INPUT_FORMATS
    )

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id',
            'employee',
            'salary_structure',
            'custom_base_salary',
            'custom_hourly_rate',
            'effective_from',
            'effective_to',
            'is_active',
            'remarks',
            'salary_document',
        ]

    def validate_salary_document(self, value):
        return validate_supporting_document(value)

    def to_internal_value(self, data):
        # Front-end pickers send '' for a cleared date or a cleared override.
        blankable = ('effective_from', 'effective_to', 'custom_base_salary', 'custom_hourly_rate')
        if hasattr(data, 'get') and any(data.get(field) == '' for field in blankable):
            data = data.copy()
            for field in blankable:
                if data.get(field) == '':
                    data[field] = None
        return super().to_internal_value(data)

    def validate_custom_base_salary(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError(_("Custom base salary cannot be negative."))
        return value

    def validate_custom_hourly_rate(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError(_("Custom hourly rate cannot be negative."))
        return value

    def validate(self, data):
        self._validate_effective_period(data)
        self._validate_single_override(data)
        self._validate_override_matches_structure(data)
        self._validate_one_assignment_per_employee(data)
        return data

    def _validate_effective_period(self, data):
        effective_from = self.resolve(data, 'effective_from')
        effective_to = self.resolve(data, 'effective_to')

        self.require_ordered_dates(
            effective_from, effective_to, 'effective_to',
            "Effective to date cannot be earlier than the effective from date.",
        )

    def _validate_single_override(self, data):
        """The salary is either a fixed amount or an hourly rate, never both."""
        custom_base_salary = self.resolve(data, 'custom_base_salary')
        custom_hourly_rate = self.resolve(data, 'custom_hourly_rate')

        if (custom_base_salary and custom_base_salary > 0
                and custom_hourly_rate and custom_hourly_rate > 0):
            raise serializers.ValidationError({
                'custom_hourly_rate': [
                    _("Cannot provide both a custom base salary and a custom hourly rate. Choose one.")
                ]
            })

    def _validate_override_matches_structure(self, data):
        """
        An override replaces the structure's own figure, so it has to be the
        same kind: a base-salary structure cannot be overridden by an hourly
        rate, and the reverse.
        """
        structure = self.resolve(data, 'salary_structure')
        if not structure:
            return

        custom_base_salary = self.resolve(data, 'custom_base_salary')
        custom_hourly_rate = self.resolve(data, 'custom_hourly_rate')

        if structure.base_salary and custom_hourly_rate and custom_hourly_rate > 0:
            raise serializers.ValidationError({
                'custom_hourly_rate': [
                    _("'%s' is a base salary structure; override the base salary instead."
                      % structure.structure_name)
                ]
            })

        if structure.hourly_rate and custom_base_salary and custom_base_salary > 0:
            raise serializers.ValidationError({
                'custom_base_salary': [
                    _("'%s' is an hourly rate structure; override the hourly rate instead."
                      % structure.structure_name)
                ]
            })

    def _validate_one_assignment_per_employee(self, data):
        """
        The model permits a single assignment per employee. Catching it here
        returns a 400 instead of the model's ValidationError becoming a 500.
        """
        employee = self.resolve(data, 'employee')
        if not employee:
            return

        queryset = EmployeeSalaryStructure.objects.filter(employee=employee)
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError({
                'employee': [_("This employee is already assigned a salary structure.")]
            })


class EmployeeSalaryStructureCreateSerializer(EmployeeSalaryStructureWriteSerializer):
    pass


class EmployeeSalaryStructureUpdateSerializer(EmployeeSalaryStructureWriteSerializer):

    class Meta(EmployeeSalaryStructureWriteSerializer.Meta):
        read_only_fields = ['employee']
