import logging
from uuid import uuid4
from django.db import IntegrityError, transaction
from django.utils.text import slugify
from rest_framework import serializers
from business_company.serializers import CompanySerializer
from employee.serializer.employee_serializer.base_serializer import FileURLMixin
from .models import *
from business_company.models import Company
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from django.db.models import Count, Q, Sum
from django.core.exceptions import ObjectDoesNotExist

logger = logging.getLogger(__name__)


def actor_info(employee_or_owner, field=None):
    """Who created, updated or approved a record — for the "by whom" line in the UI.

    ``employee_designation`` and ``employee_department`` are both nullable, and three
    serializers (payroll run, employee loan, salary advance) each dereferenced them without
    a guard. A record touched by anyone who has neither raised AttributeError on *every*
    read of it — the list, the detail, and the response to the create that had just
    succeeded. The record existed; it simply could not be looked at.

    Pass ``(record, 'created_by')`` rather than ``record.created_by`` where the FK may
    dangle. ``created_by``/``updated_by`` on loans and advances are ``on_delete=DO_NOTHING``,
    so deleting an employee leaves the id behind pointing at nothing, and merely *reading*
    the attribute raises ``RelatedObjectDoesNotExist``. That turns into a 500 on every read
    of every record that person ever touched — including, during creation, the response to
    the create that had just succeeded.
    """
    if field is not None:
        owner = employee_or_owner
        if getattr(owner, f'{field}_id', None) is None:
            return {}
        try:
            employee = getattr(owner, field)
        except ObjectDoesNotExist:
            return {}
    else:
        employee = employee_or_owner

    if not employee:
        return {}
    return {
        'employee_id': employee.employee_id,
        'employee_full_name': employee.employee_full_name(),
        'employee_designation': (
            employee.employee_designation.title
            if employee.employee_designation else None
        ),
        'employee_department': (
            employee.employee_department.name
            if employee.employee_department else None
        ),
    }


def employee_details(employee):
    """The employee card shown beside a loan or advance.

    Company, designation and department are all nullable, and four serializers dereferenced
    the last two without a guard — so *any* list containing one employee who has no
    designation raised AttributeError and the whole page 500'd, not just that row.
    """
    if not employee:
        return {}
    return {
        'employee_id': employee.employee_id,
        'employee_full_name': employee.employee_full_name(),
        'company_name': (employee.employee_company.name
                         if employee.employee_company else None),
        'designation': (employee.employee_designation.title
                        if employee.employee_designation else None),
        'department': (employee.employee_department.name
                       if employee.employee_department else None),
    }


class EmployeeBasicInfoSerializer(serializers.ModelSerializer):
    """Basic employee information for dropdowns and references"""
    full_name = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id', 'employee_first_name', 'employee_middle_name', 
            'employee_last_name', 'full_name', 'employee_status'
        ]
    
    def get_full_name(self, obj):
        return obj.employee_full_name()
    
class PayrollSettingsSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = PayrollSettings
        fields = [
            'id',
            'company',
            'company_name',
            'payroll_frequency',
            'currency',
            'pay_period_start_day',
            'pay_period_end_day',
            'default_payment_date',
            'overtime_calculation_enabled',
            'standard_working_hours_per_day',
            'overtime_multiplier',
            'tax_calculation_enabled',
            'auto_calculate_tax',
            'round_tax',
            'auto_calculate_statutory_deductions',
            'allow_negative_pay',
            'allow_late_penalty',
            'round_to_nearest_cent',
            'fiscal_start',
            'fiscal_end',
            'exemption_type',
            'exemption_amount',
            'company_tax_percentage',
            'rebate_percentage',
            'late_days_amount',
            'late_days_threshold',
            'late_penalty_percentage',
            'use_fixed_30_days',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_name']
    
    def validate_company(self, value):
        """Validate that the company doesn't already have payroll settings"""
        if self.instance is None:  # Creating new instance
            if PayrollSettings.objects.filter(company=value).exists():
                raise serializers.ValidationError(
                    f"Payroll settings already exist for company '{value.name}'. Each company can have only one payroll settings configuration."
                )
        return value
    
    def validate_pay_period_start_day(self, value):
        """Validate pay period start day"""
        if not 1 <= value <= 31:
            raise serializers.ValidationError("Pay period start day must be between 1 and 31.")
        return value
    
    def validate_pay_period_end_day(self, value):
        """Validate pay period end day"""
        if not 1 <= value <= 31:
            raise serializers.ValidationError("Pay period end day must be between 1 and 31.")
        return value
    
    def validate_default_payment_date(self, value):
        """Validate default payment date"""
        if not 1 <= value <= 31:
            raise serializers.ValidationError("Default payment date must be between 1 and 31.")
        return value
    
    def validate_standard_working_hours_per_day(self, value):
        """Validate standard working hours per day"""
        if value <= 0:
            raise serializers.ValidationError("Standard working hours per day must be greater than 0.")
        if value > 24:
            raise serializers.ValidationError("Standard working hours per day cannot exceed 24 hours.")
        return value
    
    def validate_overtime_multiplier(self, value):
        """Validate overtime multiplier"""
        if value <= 0:
            raise serializers.ValidationError("Overtime multiplier must be greater than 0.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        pay_start = data.get('pay_period_start_day', getattr(self.instance, 'pay_period_start_day', None))
        pay_end = data.get('pay_period_end_day', getattr(self.instance, 'pay_period_end_day', None))
        
        if pay_start and pay_end and pay_start > pay_end:
            raise serializers.ValidationError({
                'pay_period_end_day': 'Pay period end day must be greater than or equal to start day.'
            })

        auto_calculate_tax = data.get(
            'auto_calculate_tax',
            getattr(self.instance, 'auto_calculate_tax', None)
        )

        round_tax = data.get(
            'round_tax',
            getattr(self.instance, 'round_tax', None)
        )

        if not auto_calculate_tax and round_tax:
            raise serializers.ValidationError({
                'round_tax': (
                    'Round tax cannot be enabled when auto tax calculation is disabled.'
                )
            })
        
        return data

class PayPeriodSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_short_name = serializers.CharField(source='company.short_name', read_only=True)
    can_delete = serializers.SerializerMethodField()
    
    class Meta:
        model = PayPeriod
        fields = [
            'id',
            'company',
            'company_name',
            'company_short_name',
            'period_name',
            'start_date',
            'end_date',
            'payment_date',
            'status',
            'payroll_processed_date',
            'payroll_finalized_date',
            'created_at',
            'updated_at',
            'can_delete'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'created_at', 'updated_at']

    def get_can_delete(self,obj):
        if obj.status in ['PROCESSING', 'CLOSED', 'FINALIZED']:
            return False
        return True
    
    def validate_period_name(self, value):
        """Validate period name uniqueness within company"""
        company = self.initial_data.get('company') or (self.instance.company.id if self.instance else None)
        
        if company:
            # Check for existing period with same name in same company
            existing_query = PayPeriod.objects.filter(company_id=company, period_name=value)
            
            # Exclude current instance when updating
            if self.instance:
                existing_query = existing_query.exclude(id=self.instance.id)
            
            if existing_query.exists():
                raise serializers.ValidationError(
                    f"A pay period with name '{value}' already exists for this company."
                )
        
        return value
    
    def validate_start_date(self, value):
        """Validate start date"""
        if not value:
            raise serializers.ValidationError("Start date is required.")
        return value
    
    def validate_end_date(self, value):
        """Validate end date"""
        if not value:
            raise serializers.ValidationError("End date is required.")
        return value
    
    def validate_payment_date(self, value):
        """Validate payment date"""
        if not value:
            raise serializers.ValidationError("Payment date is required.")
        return value
    
    def validate_status(self, value):
        """Validate status transitions"""
        if self.instance and self.instance.status == 'FINALIZED':
            # Once finalized, cannot change status
            if value != 'FINALIZED':
                raise serializers.ValidationError(
                    "Cannot change status of a finalized pay period."
                )
        
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        # Get field values (from data or existing instance)
        start_date = data.get('start_date', getattr(self.instance, 'start_date', None))
        end_date = data.get('end_date', getattr(self.instance, 'end_date', None))
        payment_date = data.get('payment_date', getattr(self.instance, 'payment_date', None))
        status = data.get('status', getattr(self.instance, 'status', None))
        
        # Validate date relationships
        if start_date and end_date:
            if end_date < start_date:
                raise serializers.ValidationError({
                    'end_date': 'End date cannot be before start date.'
                })
        
        if end_date and payment_date:
            if payment_date < end_date:
                raise serializers.ValidationError({
                    'payment_date': 'Payment date should be after or on the end date.'
                })
        
        # Validate status-related constraints
        if status in ['PROCESSING', 'CLOSED', 'FINALIZED']:
            payroll_processed_date = data.get('payroll_processed_date', 
                                            getattr(self.instance, 'payroll_processed_date', None))
            if not payroll_processed_date and status != 'PROCESSING':
                raise serializers.ValidationError({
                    'payroll_processed_date': f'Payroll processed date is required for status "{status}".'
                })
        
        if status == 'FINALIZED':
            payroll_finalized_date = data.get('payroll_finalized_date', 
                                            getattr(self.instance, 'payroll_finalized_date', None))
            if not payroll_finalized_date:
                raise serializers.ValidationError({
                    'payroll_finalized_date': 'Payroll finalized date is required for finalized status.'
                })
        
        return data
    
    def create(self, validated_data):
        """Create pay period with validation"""
        try:
            return super().create(validated_data)
        except ValidationError as e:
            raise serializers.ValidationError(str(e))
    
    def update(self, instance, validated_data):
        """Update pay period with validation"""
        try:
            return super().update(instance, validated_data)
        except ValidationError as e:
            raise serializers.ValidationError(str(e))

class PayPeriodListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing pay periods"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_short_name = serializers.CharField(source='company.short_name', read_only=True)
    days_count = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    
    class Meta:
        model = PayPeriod
        fields = [
            'id',
            'company',
            'company_name',
            'company_short_name',
            'period_name',
            'start_date',
            'end_date',
            'payment_date',
            'status',
            'days_count',
            'created_at',
            'updated_at',
            'can_delete'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'days_count', 'created_at', 'updated_at']
    
    def get_days_count(self, obj):
        """Calculate number of days in the pay period"""
        if obj.start_date and obj.end_date:
            return (obj.end_date - obj.start_date).days + 1
        return 0

    def get_can_delete(self,obj):
        if obj.status in ['PROCESSING', 'CLOSED', 'FINALIZED']:
            return False
        return True

class PayPeriodStatusUpdateSerializer(serializers.ModelSerializer):
    """Specialized serializer for status updates"""
    
    class Meta:
        model = PayPeriod
        fields = ['status', 'payroll_processed_date', 'payroll_finalized_date']
    
    def validate(self, data):
        """Validate status update requirements"""
        status = data.get('status')
        
        if status == 'PROCESSING':
            # When moving to processing, set processed date if not provided
            if not data.get('payroll_processed_date'):
                from django.utils import timezone
                data['payroll_processed_date'] = timezone.now()
        
        elif status == 'FINALIZED':
            # When finalizing, ensure both dates are set
            if not data.get('payroll_processed_date'):
                if not self.instance.payroll_processed_date:
                    from django.utils import timezone
                    data['payroll_processed_date'] = timezone.now()
            
            if not data.get('payroll_finalized_date'):
                from django.utils import timezone
                data['payroll_finalized_date'] = timezone.now()
        
        return data

class SalaryGradeSerializer(serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()

    class Meta:
        model = SalaryGrade
        fields = [
            'id',
            'company_details',
            'grade_name',
            'grade_code',
            'min_salary',
            'max_salary',
            'description',
            'is_active',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'grade_code', 'created_at', 'updated_at']

    def get_company_details(self, obj):
        """Return company details for the salary grade"""
        if obj.company:
            return {
                'id': obj.company.id,
                'name': obj.company.name,
                'short_name': obj.company.short_name
            }
        return {}

class BlankToNoneMixin:
    """Treat '' as None for the fields in ``blank_to_none_fields``.

    Form posts send an empty string for a cleared date or amount, which the
    DateField / DecimalField would otherwise reject as invalid.
    """
    blank_to_none_fields = ()

    def to_internal_value(self, data):
        blanks = [f for f in self.blank_to_none_fields if f in data and data[f] == '']
        if blanks:
            data = data.copy()  # Don't modify original data
            for field in blanks:
                data[field] = None
        return super().to_internal_value(data)


def create_with_generated_code(serializer, validated_data, code_field, name_field, fallback):
    """Create a company-scoped record with a ``<NAME>-<RANDOM>`` code.

    The code columns are ``max_length=20`` and unique per company, so nine characters
    are reserved for the separator and random suffix.
    """
    model = serializer.Meta.model
    prefix = (slugify(validated_data[name_field]) or fallback).upper()[:11]
    company = validated_data['company']
    while True:
        code = f"{prefix}-{uuid4().hex[:8].upper()}"
        if model.objects.filter(company=company, **{code_field: code}).exists():
            continue
        validated_data[code_field] = code
        try:
            with transaction.atomic():
                return serializers.ModelSerializer.create(serializer, validated_data)
        except IntegrityError:
            # Retry concurrent code collisions after rolling back the savepoint.
            if model.objects.filter(company=company, **{code_field: code}).exists():
                continue
            raise


def reject_supplied_code(serializer, code_field, label):
    if code_field in serializer.initial_data:
        raise serializers.ValidationError({
            code_field: f'{label} code is generated automatically and cannot be supplied or updated.'
        })


def validate_type_amounts(serializer, attrs):
    """Percentage types must stay within (0, 100), mirroring the model's clean()."""
    instance = serializer.instance
    calculation_type = attrs.get('calculation_type', getattr(instance, 'calculation_type', None))
    default_amount = attrs.get('default_amount', getattr(instance, 'default_amount', None))
    if calculation_type == 'PERCENTAGE' and default_amount is not None and not (0 < default_amount < 100):
        raise serializers.ValidationError({
            'default_amount': 'For percentage calculation type, default amount must be between 0 and 100.'
        })


def company_details(obj):
    if obj.company:
        return {
            'id': obj.company.id,
            'name': obj.company.name,
            'short_name': obj.company.short_name
        }
    return {}


def validate_non_blank_name(value, label):
    value = value.strip()
    if not value:
        raise serializers.ValidationError(f'{label} cannot be empty.')
    return value


class SalaryGradeCreateSerializer(serializers.ModelSerializer):
    """Create a salary grade with an automatically generated code."""

    class Meta:
        model = SalaryGrade
        fields = ['id', 'company', 'grade_name', 'grade_code', 'min_salary', 'max_salary', 'description', 'is_active']
        read_only_fields = ['id', 'grade_code']
        validators = []  # Validate the generated code during creation.

    def validate_grade_name(self, value):
        return validate_non_blank_name(value, 'Grade name')

    def validate(self, attrs):
        reject_supplied_code(self, 'grade_code', 'Grade')
        min_salary = attrs.get('min_salary', getattr(self.instance, 'min_salary', None))
        max_salary = attrs.get('max_salary', getattr(self.instance, 'max_salary', None))
        if min_salary is not None and max_salary is not None and max_salary < min_salary:
            raise serializers.ValidationError({
                'max_salary': 'Maximum salary cannot be less than minimum salary.'
            })
        return attrs

    def create(self, validated_data):
        return create_with_generated_code(self, validated_data, 'grade_code', 'grade_name', 'GRADE')


class SalaryGradeUpdateSerializer(SalaryGradeCreateSerializer):
    """Update a grade without regenerating or changing its code."""

    def update(self, instance, validated_data):
        if 'grade_code' in validated_data:
            raise serializers.ValidationError({'grade_code': 'Grade code cannot be updated.'})
        return super().update(instance, validated_data)


# ---------------------------------------------------------------------------
# Allowance type: list, detail, create, update
# ---------------------------------------------------------------------------

class AllowanceTypeListSerializer(serializers.ModelSerializer):
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)

    class Meta:
        model = AllowanceType
        fields = [
            'id',
            'allowance_name',
            'allowance_code',
            'calculation_type',
            'calculation_type_display',
            'default_amount',
            'is_taxable',
            'is_mandatory',
            'is_active',
        ]


class AllowanceTypeDetailSerializer(serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)

    class Meta:
        model = AllowanceType
        fields = [
            'id',
            'company_details',
            'allowance_name',
            'allowance_code',
            'calculation_type',
            'calculation_type_display',
            'default_amount',
            'is_taxable',
            'is_mandatory',
            'is_active',
            'description',
            'created_at',
            'updated_at'
        ]

    def get_company_details(self, obj):
        return company_details(obj)


class AllowanceTypeCreateSerializer(serializers.ModelSerializer):
    """Create an allowance type with an automatically generated code."""

    class Meta:
        model = AllowanceType
        fields = [
            'id', 'company', 'allowance_name', 'allowance_code', 'calculation_type', 'default_amount',
            'is_taxable', 'is_mandatory', 'is_active', 'description'
        ]
        read_only_fields = ['id', 'allowance_code']
        validators = []  # Validate the generated code during creation.

    def validate_allowance_name(self, value):
        return validate_non_blank_name(value, 'Allowance name')

    def validate(self, attrs):
        reject_supplied_code(self, 'allowance_code', 'Allowance')
        validate_type_amounts(self, attrs)
        return attrs

    def create(self, validated_data):
        return create_with_generated_code(self, validated_data, 'allowance_code', 'allowance_name', 'ALLOWANCE')


class AllowanceTypeUpdateSerializer(AllowanceTypeCreateSerializer):
    """Update an allowance type; its company and code are fixed once created."""

    class Meta(AllowanceTypeCreateSerializer.Meta):
        read_only_fields = ['id', 'company', 'allowance_code']


# ---------------------------------------------------------------------------
# Deduction type: list, detail, create, update
# ---------------------------------------------------------------------------

class DeductionTypeListSerializer(serializers.ModelSerializer):
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)

    class Meta:
        model = DeductionType
        fields = [
            'id',
            'deduction_name',
            'deduction_code',
            'category',
            'category_display',
            'calculation_type',
            'calculation_type_display',
            'default_amount',
            'max_deduction_amount',
            'is_mandatory',
            'is_active',
        ]


class DeductionTypeDetailSerializer(serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)

    class Meta:
        model = DeductionType
        fields = [
            'id',
            'company_details',
            'deduction_name',
            'deduction_code',
            'category',
            'category_display',
            'calculation_type',
            'calculation_type_display',
            'default_amount',
            'max_deduction_amount',
            'is_mandatory',
            'is_active',
            'description',
            'created_at',
            'updated_at'
        ]

    def get_company_details(self, obj):
        return company_details(obj)


class DeductionTypeCreateSerializer(BlankToNoneMixin, serializers.ModelSerializer):
    """Create a deduction type with an automatically generated code."""
    blank_to_none_fields = ('max_deduction_amount',)

    class Meta:
        model = DeductionType
        fields = [
            'id', 'company', 'deduction_name', 'deduction_code', 'category', 'calculation_type',
            'default_amount', 'max_deduction_amount', 'is_mandatory', 'is_active', 'description'
        ]
        read_only_fields = ['id', 'deduction_code']
        validators = []  # Validate the generated code during creation.

    def validate_deduction_name(self, value):
        return validate_non_blank_name(value, 'Deduction name')

    def validate_max_deduction_amount(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError('Maximum deduction amount cannot be negative.')
        return value

    def validate(self, attrs):
        reject_supplied_code(self, 'deduction_code', 'Deduction')
        validate_type_amounts(self, attrs)

        # A percentage default is a rate, not an amount, so the cap only bounds fixed deductions.
        calculation_type = attrs.get('calculation_type', getattr(self.instance, 'calculation_type', None))
        default_amount = attrs.get('default_amount', getattr(self.instance, 'default_amount', None))
        max_deduction_amount = attrs.get('max_deduction_amount', getattr(self.instance, 'max_deduction_amount', None))
        if (calculation_type == 'FIXED' and default_amount is not None
                and max_deduction_amount is not None and max_deduction_amount < default_amount):
            raise serializers.ValidationError({
                'max_deduction_amount': 'Maximum deduction amount cannot be less than default amount.'
            })
        return attrs

    def create(self, validated_data):
        return create_with_generated_code(self, validated_data, 'deduction_code', 'deduction_name', 'DEDUCTION')


class DeductionTypeUpdateSerializer(DeductionTypeCreateSerializer):
    """Update a deduction type; its company and code are fixed once created."""

    class Meta(DeductionTypeCreateSerializer.Meta):
        read_only_fields = ['id', 'company', 'deduction_code']


class SalaryStructureSerializer(serializers.ModelSerializer):
    """Serializer for SalaryStructure model"""
    
    # Read-only fields for display
    company_name = serializers.CharField(source='company.name', read_only=True)
    salary_grade_name = serializers.CharField(source='salary_grade.grade_name', read_only=True)
    allowances_count = serializers.SerializerMethodField()
    deductions_count = serializers.SerializerMethodField()
    salary_type = serializers.CharField(read_only=True)
    salary_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    
    class Meta:
        model = SalaryStructure
        fields = [
            'id', 'company', 'company_name', 'structure_name', 'salary_grade', 
            'salary_grade_name', 'base_salary','hourly_rate', 'allowances', 'deductions',
            'is_active', 'description', 'allowances_count', 'deductions_count', 
            'salary_type', 'salary_amount', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_allowances_count(self, obj):
        """Get count of allowances in this structure"""
        return obj.allowances.count()
    
    def get_deductions_count(self, obj):
        """Get count of deductions in this structure"""
        return obj.deductions.count()
    
    def validate(self, data):
        """Validate that exactly one of base_salary or hourly_rate is provided"""
        base_salary = data.get('base_salary')
        hourly_rate = data.get('hourly_rate')
        
        # For updates, check if either field exists in current instance
        if self.instance:
            current_base = self.instance.base_salary
            current_hourly = self.instance.hourly_rate
            
            # If updating, use existing values if not provided in data
            if base_salary is None and 'base_salary' not in data:
                base_salary = current_base
            if hourly_rate is None and 'hourly_rate' not in data:
                hourly_rate = current_hourly
        
        # Check that exactly one is provided
        if not base_salary and not hourly_rate:
            raise serializers.ValidationError(
                "Either 'base_salary' or 'hourly_rate' must be provided."
            )
        
        if base_salary and hourly_rate:
            raise serializers.ValidationError(
                "Cannot provide both 'base_salary' and 'hourly_rate'. Choose one."
            )
        
        return data
    
    def validate_company(self, value):
        """Validate that the company exists and is active"""
        if not value.status == 'ACTIVE':
            raise serializers.ValidationError("Cannot create salary structure for inactive company.")
        return value
    
    def validate_salary_grade(self, value):
        """Validate salary grade if provided"""
        if value and not value.is_active:
            raise serializers.ValidationError("Cannot assign inactive salary grade.")
        return value
    
    def validate_base_salary(self, value):
        """Validate base salary amount if provided"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Base salary must be greater than zero.")
        return value
    
    def validate_hourly_rate(self, value):
        """Validate hourly rate amount if provided"""
        if value is not None and value <0:
            raise serializers.ValidationError("Hourly rate must be greater than zero.")
        return value
    
    def validate_allowances(self, value):
        """Validate allowances belong to the same company"""
        if value:
            company = self.initial_data.get('company') or (self.instance.company if self.instance else None)
            if company:
                for allowance in value:
                    if allowance.company_id != company:
                        raise serializers.ValidationError(
                            f"Allowance '{allowance.allowance_name}' must belong to the same company."
                        )
        return value
    
    def validate_deductions(self, value):
        """Validate deductions belong to the same company"""
        if value:
            company = self.initial_data.get('company') or (self.instance.company if self.instance else None)
            if company:
                for deduction in value:
                    if deduction.company_id != company:
                        raise serializers.ValidationError(
                            f"Deduction '{deduction.deduction_name}' must belong to the same company."
                        )
        return value


# Additional serializers for related models (for dropdown/selection purposes)
class SalaryGradeListSerializer(serializers.ModelSerializer):
    """Simple serializer for salary grade selection"""
    class Meta:
        model = SalaryGrade
        fields = ['id', 'grade_name', 'grade_code', 'min_salary', 'max_salary']


class CompanyListSerializer(serializers.ModelSerializer):
    """Simple serializer for company selection"""
    class Meta:
        model = Company
        fields = ['id', 'name', 'short_name']

class SalaryStructureBasicSerializer(serializers.ModelSerializer):
    """Basic salary structure information for references"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    salary_grade_name = serializers.CharField(source='salary_grade.grade_name', read_only=True)
    
    class Meta:
        model = SalaryStructure
        fields = [
            'id', 'structure_name', 'company_name', 'salary_grade_name', 
            'base_salary', 'is_active'
        ]


class AllowanceTypeBasicSerializer(serializers.ModelSerializer):
    """Basic allowance type information for references"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = AllowanceType
        fields = [
            'id', 'allowance_name', 'allowance_code', 'company_name',
            'calculation_type', 'default_amount', 'is_taxable', 'is_active'
        ]


class DeductionTypeBasicSerializer(serializers.ModelSerializer):
    """Basic deduction type information for references"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = DeductionType
        fields = [
            'id', 'deduction_name', 'deduction_code', 'company_name',
            'category', 'calculation_type', 'default_amount', 'is_active'
        ]

class SalaryStructureAllowanceSerializer(serializers.ModelSerializer):
    """Serializer for managing allowances and deductions in salary structure"""
    
    allowance_details = AllowanceTypeBasicSerializer(source='allowances', many=True, read_only=True)
    
    class Meta:
        model = SalaryStructure
        fields = ['id', 'allowances','allowance_details']
    
    def update(self, instance, validated_data):
        """Custom update to handle many-to-many relationships"""
        allowances = validated_data.pop('allowances', None)
        
        # Update other fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        
        # Update many-to-many relationships
        if allowances is not None:
            instance.allowances.set(allowances)
        return instance


class EmployeeSalaryStructureSerializer(serializers.ModelSerializer):
    """Serializer for employee salary structure assignments"""
    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    structure_name = serializers.CharField(source='salary_structure.structure_name', read_only=True)
    company_name = serializers.CharField(source='salary_structure.company.name', read_only=True)

    # These will be computed in to_representation
    salary_type = serializers.CharField(read_only=True)
    base_salary = serializers.CharField(read_only=True)
    hourly_rate = serializers.CharField(read_only=True)
    effective_from = serializers.DateField(
        input_formats=['%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y']
    )
    effective_to = serializers.DateField(
        required=False,
        allow_null=True,
        input_formats=['%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y']
    )
    
    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'salary_structure', 'structure_name', 'company_name',
            'effective_from', 'effective_to', 
            'base_salary','hourly_rate','salary_type',
            'is_active', 'remarks', 'created_at', 'updated_at','custom_base_salary',
            'custom_hourly_rate'
        ]
    
    def get_employee_full_name(self, obj):
        parts = [
            obj.employee.employee_first_name,
            obj.employee.employee_middle_name,
            obj.employee.employee_last_name
        ]
        return ' '.join(filter(None, parts))
    
    def validate(self, data):
        """Validate the salary structure assignment"""
        # Validate effective dates

        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')

        
        if effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                "Effective to date cannot be before effective from date."
            )
        
        # Validate that both custom values > 0 are not provided
        custom_base_salary = data.get('custom_base_salary')
        custom_hourly_rate = data.get('custom_hourly_rate')
        
        # For updates, check existing values if not in data
        if self.instance:
            if custom_base_salary is None and 'custom_base_salary' not in data:
                custom_base_salary = self.instance.custom_base_salary
            if custom_hourly_rate is None and 'custom_hourly_rate' not in data:
                custom_hourly_rate = self.instance.custom_hourly_rate
        
        # Check that both custom values > 0 are not provided
        if (custom_base_salary and custom_base_salary > 0 and 
            custom_hourly_rate and custom_hourly_rate > 0):
            raise serializers.ValidationError(
                "Cannot provide both custom base salary and custom hourly rate. Choose one."
            )
        
        return data
    
    def to_internal_value(self, data):
        """
        Convert empty string ('') date values to None before DRF parsing.
        """
        if data.get('effective_to') == '':
            data['effective_to'] = None
        if data.get('effective_from') == '':
            data['effective_from'] = None
        return super().to_internal_value(data)
    
    def validate_custom_base_salary(self, value):
        """Validate custom base salary if provided"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Custom base salary cannot be negative.")
        return value
    
    def validate_custom_hourly_rate(self, value):
        """Validate custom hourly rate if provided"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Custom hourly rate cannot be negative.")
        return value
    
    def to_representation(self, instance):
        """Override to show computed values in responses"""
        data = super().to_representation(instance)
        
        # Show the effective salary values (override or default from structure)
        if instance.custom_base_salary and instance.custom_base_salary > 0:
            # Using custom base salary
            data['base_salary'] = instance.custom_base_salary
            data['hourly_rate'] = None
            data['salary_type'] = 'BASE_SALARY'
        elif instance.custom_hourly_rate and instance.custom_hourly_rate > 0:
            # Using custom hourly rate
            data['base_salary'] = None
            data['hourly_rate'] = instance.custom_hourly_rate
            data['salary_type'] = 'HOURLY_RATE'
        else:
            # Using values from salary structure
            data['base_salary'] = instance.salary_structure.base_salary
            data['hourly_rate'] = instance.salary_structure.hourly_rate
            data['salary_type'] = instance.salary_structure.salary_type
            
        return data


class EmployeeSalaryStructureDetailSerializer(EmployeeSalaryStructureSerializer):
    """Detailed serializer with nested objects"""
    employee = EmployeeBasicInfoSerializer(read_only=True)
    salary_structure = SalaryStructureBasicSerializer(read_only=True)
    actual_base_salary = serializers.DecimalField(
        max_digits=15, 
        decimal_places=2, 
        read_only=True
    )
    
    class Meta(EmployeeSalaryStructureSerializer.Meta):
        fields = EmployeeSalaryStructureSerializer.Meta.fields + ['actual_base_salary']


# ---------------------------------------------------------------------------
# Employee allowance / deduction: list, detail, create, update
# ---------------------------------------------------------------------------

def validate_effective_dates(serializer, data):
    """Check effective_to >= effective_from, falling back to the instance.

    On a partial update only one of the two dates may be sent, so each side is
    resolved from validated data first and the saved row second.
    """
    instance = serializer.instance
    effective_from = data.get('effective_from', getattr(instance, 'effective_from', None))
    effective_to = data.get('effective_to', getattr(instance, 'effective_to', None))

    if effective_from and effective_to and effective_to < effective_from:
        raise serializers.ValidationError({
            'effective_to': "Effective to date cannot be before effective from date."
        })


def validate_type_company(employee, type_obj, field_name, label):
    """The allowance/deduction type must belong to the employee's company."""
    if not type_obj.is_active:
        raise serializers.ValidationError({field_name: f"Selected {label} is inactive."})

    company_id = getattr(employee, 'employee_company_id', None)
    if company_id and type_obj.company_id != company_id:
        raise serializers.ValidationError({
            field_name: f"Selected {label} does not belong to the employee's company."
        })


class EmployeeAllowanceListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing employee allowances"""
    employee_code = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_full_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    allowance_name = serializers.CharField(source='allowance_type.allowance_name', read_only=True)
    allowance_code = serializers.CharField(source='allowance_type.allowance_code', read_only=True)
    calculation_type = serializers.CharField(source='allowance_type.calculation_type', read_only=True)
    is_taxable = serializers.BooleanField(source='allowance_type.is_taxable', read_only=True)
    amount = serializers.DecimalField(source='get_amount', max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = EmployeeAllowance
        fields = [
            'id', 'employee', 'employee_code', 'employee_full_name',
            'allowance_type', 'allowance_name', 'allowance_code', 'calculation_type', 'is_taxable',
            'amount', 'effective_from', 'effective_to', 'is_active',
        ]
        read_only_fields = fields


class EmployeeAllowanceDetailSerializer(serializers.ModelSerializer):
    """Full serializer for a single employee allowance"""
    employee_details = serializers.SerializerMethodField()
    allowance_type_details = serializers.SerializerMethodField()
    # `amount` is the effective amount; `override_amount` is what is stored on the row
    amount = serializers.DecimalField(source='get_amount', max_digits=15, decimal_places=2, read_only=True)
    override_amount = serializers.DecimalField(source='amount', max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = EmployeeAllowance
        fields = [
            'id', 'employee', 'employee_details',
            'allowance_type', 'allowance_type_details',
            'amount', 'override_amount', 'effective_from', 'effective_to',
            'is_active', 'remarks', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return employee_details(obj.employee)

    def get_allowance_type_details(self, obj):
        allowance_type = obj.allowance_type
        return {
            'id': allowance_type.id,
            'allowance_name': allowance_type.allowance_name,
            'allowance_code': allowance_type.allowance_code,
            'calculation_type': allowance_type.calculation_type,
            'default_amount': allowance_type.default_amount,
            'is_taxable': allowance_type.is_taxable,
            'is_mandatory': allowance_type.is_mandatory,
        }


class EmployeeAllowanceCreateSerializer(BlankToNoneMixin, serializers.ModelSerializer):
    """Serializer for assigning an allowance to an employee"""
    blank_to_none_fields = ('amount', 'effective_to')

    class Meta:
        model = EmployeeAllowance
        fields = [
            'id', 'employee', 'allowance_type', 'amount',
            'effective_from', 'effective_to', 'is_active', 'remarks',
        ]
        read_only_fields = ['id']

    def validate(self, data):
        validate_effective_dates(self, data)
        validate_type_company(data['employee'], data['allowance_type'], 'allowance_type', 'allowance type')
        return data

    def to_representation(self, instance):
        return EmployeeAllowanceDetailSerializer(instance, context=self.context).data


class EmployeeAllowanceUpdateSerializer(BlankToNoneMixin, serializers.ModelSerializer):
    """Serializer for updating an employee allowance.

    Employee and allowance type are fixed once assigned; changing either is a
    new assignment, not an edit.
    """
    blank_to_none_fields = ('amount', 'effective_to')

    class Meta:
        model = EmployeeAllowance
        fields = [
            'id', 'employee', 'allowance_type', 'amount',
            'effective_from', 'effective_to', 'is_active', 'remarks',
        ]
        read_only_fields = ['id', 'employee', 'allowance_type']

    def validate(self, data):
        validate_effective_dates(self, data)
        return data

    def to_representation(self, instance):
        return EmployeeAllowanceDetailSerializer(instance, context=self.context).data


class EmployeeDeductionListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing employee deductions"""
    employee_code = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_full_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    deduction_name = serializers.CharField(source='deduction_type.deduction_name', read_only=True)
    deduction_code = serializers.CharField(source='deduction_type.deduction_code', read_only=True)
    deduction_category = serializers.CharField(source='deduction_type.category', read_only=True)
    calculation_type = serializers.CharField(source='deduction_type.calculation_type', read_only=True)
    amount = serializers.DecimalField(source='get_amount', max_digits=15, decimal_places=2, read_only=True)
    max_deduction_amount = serializers.DecimalField(
        source='get_max_deduction_amount', max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = EmployeeDeduction
        fields = [
            'id', 'employee', 'employee_code', 'employee_full_name',
            'deduction_type', 'deduction_name', 'deduction_code', 'deduction_category', 'calculation_type',
            'amount', 'max_deduction_amount', 'effective_from', 'effective_to', 'is_active',
        ]
        read_only_fields = fields


class EmployeeDeductionDetailSerializer(serializers.ModelSerializer):
    """Full serializer for a single employee deduction"""
    employee_details = serializers.SerializerMethodField()
    deduction_type_details = serializers.SerializerMethodField()
    # Effective values (override or type default) alongside the stored overrides
    amount = serializers.DecimalField(source='get_amount', max_digits=15, decimal_places=2, read_only=True)
    max_deduction_amount = serializers.DecimalField(
        source='get_max_deduction_amount', max_digits=15, decimal_places=2, read_only=True)
    override_amount = serializers.DecimalField(source='amount', max_digits=15, decimal_places=2, read_only=True)
    override_max_deduction_amount = serializers.DecimalField(
        source='max_deduction_amount', max_digits=15, decimal_places=2, read_only=True)

    class Meta:
        model = EmployeeDeduction
        fields = [
            'id', 'employee', 'employee_details',
            'deduction_type', 'deduction_type_details',
            'amount', 'override_amount', 'max_deduction_amount', 'override_max_deduction_amount',
            'effective_from', 'effective_to', 'is_active', 'remarks', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return employee_details(obj.employee)

    def get_deduction_type_details(self, obj):
        deduction_type = obj.deduction_type
        return {
            'id': deduction_type.id,
            'deduction_name': deduction_type.deduction_name,
            'deduction_code': deduction_type.deduction_code,
            'category': deduction_type.category,
            'calculation_type': deduction_type.calculation_type,
            'default_amount': deduction_type.default_amount,
            'max_deduction_amount': deduction_type.max_deduction_amount,
            'is_mandatory': deduction_type.is_mandatory,
        }


class EmployeeDeductionWriteMixin(BlankToNoneMixin):
    """Validation shared by the deduction create and update serializers"""
    blank_to_none_fields = ('amount', 'max_deduction_amount', 'effective_to')

    def validate_max_deduction_amount(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Maximum deduction amount cannot be less than 0.")
        return value

    def validate_amount_within_max(self, data):
        """Effective amount must not exceed the effective maximum.

        Mirrors EmployeeDeduction.get_amount / get_max_deduction_amount: an
        override of 0 or None falls back to the deduction type's value.
        """
        instance = self.instance
        deduction_type = data.get('deduction_type') or getattr(instance, 'deduction_type', None)
        if deduction_type is None:
            return

        amount = data.get('amount', getattr(instance, 'amount', None))
        max_amount = data.get('max_deduction_amount', getattr(instance, 'max_deduction_amount', None))

        effective_amount = amount if amount and amount > 0 else deduction_type.default_amount
        effective_max = max_amount if max_amount and max_amount > 0 else deduction_type.max_deduction_amount

        if effective_max and effective_amount > effective_max:
            raise serializers.ValidationError({
                'amount': f"Deduction amount cannot exceed maximum deduction amount of {effective_max}."
            })

    def to_representation(self, instance):
        return EmployeeDeductionDetailSerializer(instance, context=self.context).data


class EmployeeDeductionCreateSerializer(EmployeeDeductionWriteMixin, serializers.ModelSerializer):
    """Serializer for assigning a deduction to an employee"""

    class Meta:
        model = EmployeeDeduction
        fields = [
            'id', 'employee', 'deduction_type', 'amount', 'max_deduction_amount',
            'effective_from', 'effective_to', 'is_active', 'remarks',
        ]
        read_only_fields = ['id']

    def validate(self, data):
        validate_effective_dates(self, data)
        validate_type_company(data['employee'], data['deduction_type'], 'deduction_type', 'deduction type')
        self.validate_amount_within_max(data)
        return data


class EmployeeDeductionUpdateSerializer(EmployeeDeductionWriteMixin, serializers.ModelSerializer):
    """Serializer for updating an employee deduction.

    Employee and deduction type are fixed once assigned; changing either is a
    new assignment, not an edit.
    """

    class Meta:
        model = EmployeeDeduction
        fields = [
            'id', 'employee', 'deduction_type', 'amount', 'max_deduction_amount',
            'effective_from', 'effective_to', 'is_active', 'remarks',
        ]
        read_only_fields = ['id', 'employee', 'deduction_type']

    def validate(self, data):
        validate_effective_dates(self, data)
        self.validate_amount_within_max(data)
        return data


# ---------------------------------------------------------------------------
# Employee salary structure: list, detail, create, update
# ---------------------------------------------------------------------------

SALARY_DATE_INPUT_FORMATS = ['%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y']
TWO_PLACES = Decimal('0.01')


def _money(value):
    return str(Decimal(value or 0).quantize(TWO_PLACES))


def structure_type_payroll_amount(type_obj, monthly_salary):
    """What the payroll run charges for an allowance/deduction type on a salary structure.

    Delegates to the function ``PayrollUtils`` prices with, so previews match the
    payslip. Payroll skips inactive types; callers pass active ones only.
    """
    from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils
    return PayrollCalculationUtils.calculate_structure_type_amount(type_obj, monthly_salary)


def payroll_total(lines):
    """Payroll rounds the allowance and deduction totals to whole units, not the lines."""
    total = sum((Decimal(line['amount']) for line in lines), Decimal('0'))
    return total.quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def effective_salary_values(assignment):
    """(salary_type, base_salary, hourly_rate) actually used for an assignment.

    A custom base salary wins over a custom hourly rate, and either wins over
    the salary structure's own values.
    """
    if assignment.custom_base_salary and assignment.custom_base_salary > 0:
        return 'BASE_SALARY', assignment.custom_base_salary, None
    if assignment.custom_hourly_rate and assignment.custom_hourly_rate > 0:
        return 'HOURLY_RATE', None, assignment.custom_hourly_rate
    structure = assignment.salary_structure
    return structure.salary_type, structure.base_salary, structure.hourly_rate


class EffectiveSalaryMixin:
    """Fills salary_type / base_salary / hourly_rate from the overrides or the structure"""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        salary_type, base_salary, hourly_rate = effective_salary_values(instance)
        data['salary_type'] = salary_type
        # Through the fields, so decimals are formatted like every other amount
        for name, value in (('base_salary', base_salary), ('hourly_rate', hourly_rate)):
            data[name] = None if value is None else self.fields[name].to_representation(value)
        return data


class EmployeeSalaryStructureListSerializer(EffectiveSalaryMixin, serializers.ModelSerializer):
    """Lightweight serializer for listing employee salary structure assignments"""
    employee_code = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_full_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    structure_name = serializers.CharField(source='salary_structure.structure_name', read_only=True)
    company_name = serializers.CharField(source='salary_structure.company.name', read_only=True)
    # Filled in by EffectiveSalaryMixin
    salary_type = serializers.CharField(read_only=True, default=None)
    base_salary = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True, default=None)
    hourly_rate = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True, default=None)

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id', 'employee', 'employee_code', 'employee_full_name',
            'salary_structure', 'structure_name', 'company_name',
            'salary_type', 'base_salary', 'hourly_rate',
            'effective_from', 'effective_to', 'is_active',
        ]
        read_only_fields = fields


class EmployeeSalaryStructureAssignmentDetailSerializer(
    FileURLMixin, EffectiveSalaryMixin, serializers.ModelSerializer,
):
    """Full serializer for one employee salary structure assignment, with the
    monthly salary breakdown.

    Named "Assignment" because ``EmployeeSalaryStructureDetailSerializer``
    above is still used by the salary appraisal views.

    Pass ``context={'calculation_date': date}`` to break the salary down for a
    date other than today.
    """
    employee_details = serializers.SerializerMethodField()
    salary_structure_details = serializers.SerializerMethodField()
    # Filled in by EffectiveSalaryMixin
    salary_type = serializers.CharField(read_only=True, default=None)
    base_salary = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True, default=None)
    hourly_rate = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True, default=None)
    salary_breakdown = serializers.SerializerMethodField()
    salary_document_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id', 'employee', 'employee_details',
            'salary_structure', 'salary_structure_details',
            'salary_type', 'base_salary', 'hourly_rate',
            'custom_base_salary', 'custom_hourly_rate',
            'effective_from', 'effective_to', 'is_active', 'remarks',
            'salary_document_url', 'salary_breakdown', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return employee_details(obj.employee)

    def get_salary_document_url(self, obj):
        return self.file_url_of(obj, 'salary_document')

    def get_salary_structure_details(self, obj):
        structure = obj.salary_structure
        return {
            'id': structure.id,
            'structure_name': structure.structure_name,
            'company_name': structure.company.name if structure.company else None,
            'salary_grade_name': structure.salary_grade.grade_name if structure.salary_grade else None,
            'salary_type': structure.salary_type,
            'base_salary': structure.base_salary,
            'hourly_rate': structure.hourly_rate,
            'is_active': structure.is_active,
        }

    def get_salary_breakdown(self, obj):
        """Monthly salary with the allowances and deductions in effect on the date.

        Follows the monthly payroll run: an employee's own allowance/deduction
        (EmployeeAllowance / EmployeeDeduction active on the date) is priced by
        PayrollCalculationUtils and replaces the structure's line of the same
        type; the structure's remaining types are priced by
        ``structure_type_payroll_amount``, and the totals are rounded like payroll's.
        """
        from django.utils import timezone
        from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils

        calculation_date = self.context.get('calculation_date') or timezone.localdate()
        monthly_salary = Decimal(obj.salary_amount or 0)
        structure = obj.salary_structure

        def active_on_date(queryset):
            return queryset.filter(
                employee=obj.employee,
                is_active=True,
                effective_from__lte=calculation_date,
            ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=calculation_date))

        def line(source, record_id, type_obj, name, code, amount, rate, is_overridden):
            return {
                'id': record_id,
                'source': source,
                'type_id': type_obj.id,
                'name': name,
                'code': code,
                'calculation_type': type_obj.calculation_type,
                'rate': _money(rate),
                'is_overridden': is_overridden,
                'amount': _money(amount),
            }

        allowances, covered = [], set()
        for allowance in active_on_date(EmployeeAllowance.objects.select_related('allowance_type')):
            allowance_type = allowance.allowance_type
            covered.add(allowance_type.id)
            allowances.append(line(
                'EMPLOYEE', allowance.id, allowance_type,
                allowance_type.allowance_name, allowance_type.allowance_code,
                PayrollCalculationUtils.calculate_allowance_amount(allowance, monthly_salary) or 0,
                allowance.get_amount(), bool(allowance.amount and allowance.amount > 0),
            ))
        for allowance_type in structure.allowances.filter(is_active=True).exclude(id__in=covered):
            allowances.append(line(
                'STRUCTURE', None, allowance_type,
                allowance_type.allowance_name, allowance_type.allowance_code,
                structure_type_payroll_amount(allowance_type, monthly_salary), allowance_type.default_amount, False,
            ))

        deductions, covered = [], set()
        for deduction in active_on_date(EmployeeDeduction.objects.select_related('deduction_type')):
            deduction_type = deduction.deduction_type
            covered.add(deduction_type.id)
            deductions.append(line(
                'EMPLOYEE', deduction.id, deduction_type,
                deduction_type.deduction_name, deduction_type.deduction_code,
                PayrollCalculationUtils.calculate_deduction_amount(deduction, monthly_salary) or 0,
                deduction.get_amount(), bool(deduction.amount and deduction.amount > 0),
            ))
        for deduction_type in structure.deductions.filter(is_active=True).exclude(id__in=covered):
            deductions.append(line(
                'STRUCTURE', None, deduction_type,
                deduction_type.deduction_name, deduction_type.deduction_code,
                structure_type_payroll_amount(deduction_type, monthly_salary), deduction_type.default_amount, False,
            ))

        total_allowances = payroll_total(allowances)
        total_deductions = payroll_total(deductions)
        gross_salary = monthly_salary + total_allowances
        return {
            'calculation_date': calculation_date.isoformat(),
            'monthly_salary': _money(monthly_salary),
            'allowances': allowances,
            'deductions': deductions,
            'totals': {
                'total_allowances': _money(total_allowances),
                'total_deductions': _money(total_deductions),
                'gross_salary': _money(gross_salary),
                'net_salary': _money(gross_salary - total_deductions),
            },
        }


class EmployeeSalaryStructureWriteMixin(BlankToNoneMixin):
    """Validation shared by the salary structure create and update serializers"""
    blank_to_none_fields = ('effective_from', 'effective_to', 'custom_base_salary', 'custom_hourly_rate')

    def validate_custom_base_salary(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Custom base salary cannot be negative.")
        return value

    def validate_custom_hourly_rate(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Custom hourly rate cannot be negative.")
        return value

    def validate(self, data):
        instance = self.instance
        validate_effective_dates(self, data)

        custom_base_salary = data.get('custom_base_salary', getattr(instance, 'custom_base_salary', None))
        custom_hourly_rate = data.get('custom_hourly_rate', getattr(instance, 'custom_hourly_rate', None))
        if (custom_base_salary and custom_base_salary > 0
                and custom_hourly_rate and custom_hourly_rate > 0):
            raise serializers.ValidationError(
                "Cannot provide both custom base salary and custom hourly rate. Choose one."
            )

        employee = data.get('employee') or getattr(instance, 'employee', None)
        salary_structure = data.get('salary_structure')
        if salary_structure is not None:
            if not salary_structure.is_active:
                raise serializers.ValidationError({'salary_structure': "Selected salary structure is inactive."})
            company_id = getattr(employee, 'employee_company_id', None)
            if company_id and salary_structure.company_id != company_id:
                raise serializers.ValidationError({
                    'salary_structure': "Selected salary structure does not belong to the employee's company."
                })
        return data


class EmployeeSalaryStructureCreateSerializer(EmployeeSalaryStructureWriteMixin, serializers.ModelSerializer):
    """Serializer for assigning a salary structure to an employee.

    An employee holds a single salary structure assignment; a second one is
    rejected (move the employee to another structure with an update instead).
    """
    effective_from = serializers.DateField(input_formats=SALARY_DATE_INPUT_FORMATS)
    effective_to = serializers.DateField(
        required=False, allow_null=True, input_formats=SALARY_DATE_INPUT_FORMATS)

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id', 'employee', 'salary_structure',
            'custom_base_salary', 'custom_hourly_rate',
            'effective_from', 'effective_to', 'is_active', 'remarks',
        ]
        read_only_fields = ['id']

    def validate_employee(self, value):
        if EmployeeSalaryStructure.objects.filter(employee=value).exists():
            raise serializers.ValidationError(
                f"Employee '{value.employee_id}' already has a salary structure assigned. "
                "Update the existing assignment instead."
            )
        return value


class EmployeeSalaryStructureUpdateSerializer(EmployeeSalaryStructureWriteMixin, serializers.ModelSerializer):
    """Serializer for updating an employee salary structure assignment.

    The employee is fixed. The structure stays editable: an employee can only
    hold one assignment, so moving them to another structure is an update.
    """
    effective_from = serializers.DateField(input_formats=SALARY_DATE_INPUT_FORMATS)
    effective_to = serializers.DateField(
        required=False, allow_null=True, input_formats=SALARY_DATE_INPUT_FORMATS)

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'id', 'employee', 'salary_structure',
            'custom_base_salary', 'custom_hourly_rate',
            'effective_from', 'effective_to', 'is_active', 'remarks',
        ]
        read_only_fields = ['id', 'employee']


# ---------------------------------------------------------------------------
# Salary structure: list, detail, create, update, employee assignment
# ---------------------------------------------------------------------------

class SalaryStructureListSerializer(serializers.ModelSerializer):
    """Expects the queryset annotated with allowances_count, deductions_count and employees_count."""
    salary_grade_name = serializers.CharField(source='salary_grade.grade_name', read_only=True, default=None)
    salary_type = serializers.CharField(read_only=True)
    allowances_count = serializers.IntegerField(read_only=True)
    deductions_count = serializers.IntegerField(read_only=True)
    employees_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = SalaryStructure
        fields = [
            'id',
            'structure_name',
            'salary_grade',
            'salary_grade_name',
            'salary_type',
            'base_salary',
            'hourly_rate',
            'allowances_count',
            'deductions_count',
            'employees_count',
            'is_active',
        ]


class SalaryStructureDetailSerializer(serializers.ModelSerializer):
    """One salary structure with its grade, allowances and deductions."""
    company_details = serializers.SerializerMethodField()
    salary_grade_details = serializers.SerializerMethodField()
    salary_type = serializers.CharField(read_only=True)
    allowances = AllowanceTypeListSerializer(many=True, read_only=True)
    deductions = DeductionTypeListSerializer(many=True, read_only=True)
    employees_count = serializers.SerializerMethodField()

    class Meta:
        model = SalaryStructure
        fields = [
            'id',
            'company_details',
            'structure_name',
            'salary_grade_details',
            'salary_type',
            'base_salary',
            'hourly_rate',
            'allowances',
            'deductions',
            'employees_count',
            'is_active',
            'description',
            'created_at',
            'updated_at'
        ]

    def get_company_details(self, obj):
        return company_details(obj)

    def get_salary_grade_details(self, obj):
        grade = obj.salary_grade
        if not grade:
            return None
        return {
            'id': grade.id,
            'grade_name': grade.grade_name,
            'grade_code': grade.grade_code,
            'min_salary': _money(grade.min_salary),
            'max_salary': _money(grade.max_salary),
        }

    def get_employees_count(self, obj):
        return obj.employeesalarystructure_set.count()


class SalaryStructureCreateSerializer(BlankToNoneMixin, serializers.ModelSerializer):
    """Create a salary structure, with its allowances and deductions."""
    blank_to_none_fields = ('salary_grade', 'base_salary', 'hourly_rate')

    class Meta:
        model = SalaryStructure
        fields = [
            'id', 'company', 'structure_name', 'salary_grade', 'base_salary', 'hourly_rate',
            'allowances', 'deductions', 'is_active', 'description'
        ]
        read_only_fields = ['id']

    def validate_structure_name(self, value):
        return validate_non_blank_name(value, 'Structure name')

    def validate_company(self, value):
        if value.status != 'ACTIVE':
            raise serializers.ValidationError("Cannot create salary structure for inactive company.")
        return value

    def validate_base_salary(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Base salary must be greater than zero.")
        return value

    def validate_hourly_rate(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Hourly rate must be greater than zero.")
        return value

    def validate(self, attrs):
        from .utils.utils_workhours import get_working_hours_per_month

        instance = self.instance
        company = attrs.get('company', getattr(instance, 'company', None))
        base_salary = attrs.get('base_salary', getattr(instance, 'base_salary', None))
        hourly_rate = attrs.get('hourly_rate', getattr(instance, 'hourly_rate', None))
        salary_grade = attrs.get('salary_grade', getattr(instance, 'salary_grade', None))

        if not base_salary and not hourly_rate:
            raise serializers.ValidationError("Either base salary or hourly rate must be provided.")
        if base_salary and hourly_rate:
            raise serializers.ValidationError(
                "Cannot provide both base salary and hourly rate. Choose one (send the other as null)."
            )

        if 'salary_grade' in attrs and salary_grade is not None:
            if salary_grade.company_id != company.id:
                raise serializers.ValidationError({'salary_grade': "Salary grade must belong to the same company."})
            if not salary_grade.is_active:
                raise serializers.ValidationError({'salary_grade': "Cannot assign inactive salary grade."})
        if salary_grade is not None:
            monthly_salary = base_salary if base_salary else Decimal(get_working_hours_per_month(company) * hourly_rate)
            if not (salary_grade.min_salary <= monthly_salary <= salary_grade.max_salary):
                raise serializers.ValidationError({
                    'base_salary' if base_salary else 'hourly_rate':
                        f"Monthly salary {monthly_salary:.2f} must be within {salary_grade.min_salary} "
                        f"and {salary_grade.max_salary}, according to the salary grade."
                })

        for field, label, name_attr in (('allowances', 'Allowance', 'allowance_name'),
                                        ('deductions', 'Deduction', 'deduction_name')):
            for type_obj in attrs.get(field) or []:
                if type_obj.company_id != company.id:
                    raise serializers.ValidationError({
                        field: f"{label} '{getattr(type_obj, name_attr)}' must belong to the same company."
                    })
                if not type_obj.is_active:
                    raise serializers.ValidationError({
                        field: f"{label} '{getattr(type_obj, name_attr)}' is inactive."
                    })
        return attrs


class SalaryStructureUpdateSerializer(SalaryStructureCreateSerializer):
    """Update a salary structure; its company is fixed once created."""

    class Meta(SalaryStructureCreateSerializer.Meta):
        read_only_fields = ['id', 'company']


class SalaryStructureAssignEmployeesSerializer(BlankToNoneMixin, serializers.Serializer):
    """Request body for assigning one or more employees to a salary structure."""
    blank_to_none_fields = ('effective_to', 'custom_base_salary', 'custom_hourly_rate')

    employees = serializers.ListField(child=serializers.CharField(), allow_empty=False)
    effective_from = serializers.DateField(input_formats=SALARY_DATE_INPUT_FORMATS)
    effective_to = serializers.DateField(required=False, allow_null=True, input_formats=SALARY_DATE_INPUT_FORMATS)
    custom_base_salary = serializers.DecimalField(
        max_digits=15, decimal_places=2, required=False, allow_null=True, min_value=0)
    custom_hourly_rate = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, allow_null=True, min_value=0)
    remarks = serializers.CharField(required=False, allow_blank=True, default='')

    def validate_employees(self, value):
        return list(dict.fromkeys(value))


class SalaryStructureRemoveEmployeesSerializer(BlankToNoneMixin, serializers.Serializer):
    """Request body for removing one or more employees from a salary structure.

    With ``effective_to`` the assignments are ended on that date and kept as
    inactive; without it they are deleted.
    """
    blank_to_none_fields = ('effective_to',)

    employees = serializers.ListField(child=serializers.CharField(), allow_empty=False)
    effective_to = serializers.DateField(required=False, allow_null=True, input_formats=SALARY_DATE_INPUT_FORMATS)

    def validate_employees(self, value):
        return list(dict.fromkeys(value))


# List serializers for dropdowns and related data
class CompanyListSerializer(serializers.ModelSerializer):
    """Simple company serializer for lists"""
    class Meta:
        model = Company
        fields = ['id', 'name', 'short_name', 'status']


class SalaryGradeListSerializer(serializers.ModelSerializer):
    """Simple salary grade serializer for lists"""
    class Meta:
        model = SalaryGrade
        fields = ['company','id', 'grade_name', 'grade_code', 'min_salary', 'max_salary','is_active']


class EmployeeListSerializer(serializers.ModelSerializer):
    """Simple employee serializer for lists"""
    full_name = serializers.SerializerMethodField()
    company_name = serializers.CharField(source='employee_company.name', read_only=True)
    department_name = serializers.CharField(source='employee_department.name', read_only=True)
    designation_title = serializers.CharField(source='employee_designation.title', read_only=True)
    
    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id', 'employee_first_name', 'employee_middle_name',
            'employee_last_name', 'full_name', 'employee_status',
            'company_name', 'department_name', 'designation_title',
            'employee_joining_date'
        ]
    
    def get_full_name(self, obj):
        parts = [obj.employee_first_name, obj.employee_middle_name, obj.employee_last_name]
        return ' '.join(filter(None, parts))

class TaxBracketSerializer(serializers.ModelSerializer):
    """Serializer for TaxBracket model"""
    
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = TaxBracket
        fields = [
            'id',
            'company',
            'gender',
            'company_name',
            'bracket_name',
            'min_amount',
            'max_amount',
            'tax_rate',
            'effective_from',
            'effective_to',
            'is_active',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_name']

    def validate(self, data):
        """Custom validation for TaxBracket"""
        min_amount = data.get('min_amount')
        max_amount = data.get('max_amount')
        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')
        company = data.get('company')
        gender = data.get('gender')
        
        # Validate amount range
        if max_amount and min_amount and max_amount < min_amount:
            raise serializers.ValidationError({
                'max_amount': 'Maximum amount cannot be less than minimum amount.'
            })
        
        # Validate date range
        if effective_to and effective_from and effective_to < effective_from:
            raise serializers.ValidationError({
                'effective_to': 'Effective to date cannot be before effective from date.'
            })
        
        # Check for overlapping tax brackets in the same company
        if company:
            queryset = TaxBracket.objects.filter(
                company=company,
                is_active=True,
                gender=gender
            )
            
            # Exclude current instance if updating
            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)
            
            # Check for overlapping amount ranges
            for bracket in queryset:
                # Check if the new bracket overlaps with existing ones
                new_min = min_amount
                new_max = max_amount or Decimal('999999999999.99')  # Use large number if no max
                
                existing_min = bracket.min_amount
                existing_max = bracket.max_amount or Decimal('999999999999.99')
                
                # Check for overlap
                if not (new_max < existing_min or new_min > existing_max):
                    raise serializers.ValidationError({
                        'min_amount': f'Tax bracket range overlaps with existing bracket: {bracket.bracket_name}'
                    })
        
        return data

    def validate_tax_rate(self, value):
        """Validate tax rate"""
        if value < 0 or value > 100:
            raise serializers.ValidationError('Tax rate must be between 0 and 100 percent.')
        return value

    def validate_min_amount(self, value):
        """Validate minimum amount"""
        if value < 0:
            raise serializers.ValidationError('Minimum amount cannot be negative.')
        return value

    def validate_max_amount(self, value):
        """Validate maximum amount"""
        if value is not None and value < 0:
            raise serializers.ValidationError('Maximum amount cannot be negative.')
        return value

class TaxBracketDetailSerializer(TaxBracketSerializer):
    """Detailed serializer for TaxBracket with additional company information"""
    
    company_details = serializers.SerializerMethodField()
    
    class Meta(TaxBracketSerializer.Meta):
        fields = TaxBracketSerializer.Meta.fields + ['company_details']
    
    def get_company_details(self, obj):
        """Get additional company details"""
        if obj.company:
            return {
                'id': obj.company.id,
                'name': obj.company.name,
                'short_name': obj.company.short_name,
                'company_type': obj.company.company_type
            }
        return None

class TaxBracketCreateUpdateSerializer(TaxBracketSerializer):
    """Serializer for creating and updating tax brackets with enhanced validation"""
    
    def validate_company(self, value):
        """Validate company exists and is active"""
        if not value:
            raise serializers.ValidationError('Company is required.')
        
        if value.status != 'ACTIVE':
            raise serializers.ValidationError('Cannot create tax bracket for inactive company.')
        
        return value

class TaxBracketListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing tax brackets"""
    
    company_name = serializers.CharField(source='company.name', read_only=True)
    amount_range = serializers.SerializerMethodField()
    
    class Meta:
        model = TaxBracket
        fields = [
            'id',
            'company',
            'company_name',
            'gender',
            'bracket_name',
            'amount_range',
            'tax_rate',
            'effective_from',
            'effective_to',
            'is_active'
        ]
    
    def get_amount_range(self, obj):
        """Get formatted amount range"""
        if obj.max_amount:
            return f"{obj.min_amount} - {obj.max_amount}"
        else:
            return f"{obj.min_amount}+"

class OvertimeTypeSerializer(serializers.ModelSerializer):
    """Serializer for OvertimeType model"""
    
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = OvertimeType
        fields = [
            'id', 'company', 'company_name', 'overtime_name', 'overtime_code',
            'calculation_type', 'rate_multiplier', 'is_active', 'description',
            'created_at', 'updated_at'
        ]
        read_only_fields = ('id', 'created_at', 'updated_at', 'company_name','overtime_code')
    
    def validate(self, data):
        """Custom validation for OvertimeType"""
        company = data.get('company')
        overtime_name = data.get('overtime_name')
        
        # Check for a duplicate overtime *name* within the same company. The code is
        # derived from the name and is read-only, so the name is the only thing a caller
        # can collide on — and the error therefore belongs on the name, not on a field
        # they cannot set.
        if company and overtime_name:
            queryset = OvertimeType.objects.filter(
                company=company, 
                overtime_name=overtime_name
            )
            
            # Exclude current instance during update
            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)
            
            if queryset.exists():
                raise serializers.ValidationError({
                    'overtime_name': f'Overtime type with name "{overtime_name}" already exists for this company.'
                })
        
        return data
    
    def validate_rate_multiplier(self, value):
        """Validate rate multiplier"""
        if value <= 0:
            raise serializers.ValidationError("Rate multiplier must be greater than 0.")
        if value > 10:  # Reasonable upper limit
            raise serializers.ValidationError("Rate multiplier cannot exceed 10.")
        return value


class OvertimeRecordSerializer(serializers.ModelSerializer):
    """Serializer for OvertimeRecord model"""
    
    employee_name = serializers.SerializerMethodField()
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    overtime_type_name = serializers.CharField(source='overtime_type.overtime_name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    approved_by_name = serializers.SerializerMethodField()
    calculated_total = serializers.SerializerMethodField()
    can_update = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_approve = serializers.SerializerMethodField()
    can_reject = serializers.SerializerMethodField()
    
    class Meta:
        model = OvertimeRecord
        fields = [
            'id', 'employee', 'employee_name', 'employee_id_display',
            'overtime_type', 'overtime_type_name', 'pay_period', 'pay_period_name',
            'overtime_date', 'hours_worked', 'hourly_rate', 'total_amount',
            'calculated_total', 'status', 'approved_by', 'approved_by_name',
            'approved_at', 'remarks', 'created_at', 'updated_at',
            'can_update','can_delete','can_approve','can_reject'
        ]
        # status/approved_by change only through OvertimeRecordApprovalSerializer.
        read_only_fields = (
            'id', 'total_amount', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'employee_id_display', 'overtime_type_name',
            'pay_period_name', 'approved_by_name', 'calculated_total',
            'status', 'approved_by'
        )

    def get_can_approve(self,obj):
        if obj.status == 'PENDING':
            return True
        return False

    def get_can_reject(self,obj):
        if obj.status == 'PENDING':
            return True
        return False

    def get_can_delete(self,obj):
        if obj.status in ['APPROVED', 'PAID']:
            return False
        return True

    def get_can_update(self,obj):
        if obj.status == 'PAID':
            return False
        return True
    
    def get_employee_name(self, obj):
        """Get employee full name"""
        if obj.employee:
            names = [
                obj.employee.employee_first_name,
                obj.employee.employee_middle_name,
                obj.employee.employee_last_name
            ]
            return ' '.join(filter(None, names))
        return None
    
    def get_approved_by_name(self, obj):
        """Get approver full name"""
        if obj.approved_by:
            names = [
                obj.approved_by.employee_first_name,
                obj.approved_by.employee_middle_name,
                obj.approved_by.employee_last_name
            ]
            return ' '.join(filter(None, names))
        return None
    
    def get_calculated_total(self, obj):
        """Get calculated total amount"""
        if obj.hours_worked and obj.hourly_rate and obj.overtime_type:
            return obj.hours_worked * obj.hourly_rate * obj.overtime_type.rate_multiplier
        return 0
    
    def validate(self, data):
        """Custom validation for OvertimeRecord"""
        overtime_date = data.get('overtime_date')
        pay_period = data.get('pay_period')
        employee = data.get('employee')
        overtime_type = data.get('overtime_type')
        
        # Validate overtime date is within pay period
        if overtime_date and pay_period:
            if not (pay_period.start_date <= overtime_date <= pay_period.end_date):
                raise serializers.ValidationError({
                    'overtime_date': 'Overtime date must be within the selected pay period.'
                })
        
        # Validate employee belongs to the same company as overtime type
        if employee and overtime_type:
            if employee.employee_company != overtime_type.company:
                raise serializers.ValidationError({
                    'employee': 'Employee must belong to the same company as the overtime type.'
                })
        
        # Validate pay period belongs to the same company
        if pay_period and overtime_type:
            if pay_period.company != overtime_type.company:
                raise serializers.ValidationError({
                    'pay_period': 'Pay period must belong to the same company as the overtime type.'
                })
        
        return data
    
    def validate_hours_worked(self, value):
        """Validate hours worked"""
        if value <= 0:
            raise serializers.ValidationError("Hours worked must be greater than 0.")
        if value > 24:  # Reasonable daily limit
            raise serializers.ValidationError("Hours worked cannot exceed 24 hours per day.")
        return value
    
    def validate_hourly_rate(self, value):
        """Validate hourly rate"""
        if value <= 0:
            raise serializers.ValidationError("Hourly rate must be greater than 0.")
        return value
    
    def validate_status(self, value):
        """Validate status changes"""
        if self.instance and self.instance.status == 'PAID':
            # Cannot change status of paid overtime
            if value != 'PAID':
                raise serializers.ValidationError("Cannot change status of paid overtime records.")
        return value
    
    def update(self, instance, validated_data):
        """Custom update to ensure total_amount is recalculated"""
        # Use the default update behavior first
        instance = super().update(instance, validated_data)
        
        # Force recalculation by calling save again
        instance.save()
        
        return instance


class OvertimeRecordApprovalSerializer(serializers.ModelSerializer):
    """Serializer specifically for overtime approval operations"""
    
    class Meta:
        model = OvertimeRecord
        fields = ['id', 'status', 'approved_by', 'approved_at', 'remarks']
        read_only_fields = ('id', 'approved_at')
    
    def validate_status(self, value):
        """Validate status for approval"""
        if value not in ['APPROVED', 'REJECTED']:
            raise serializers.ValidationError("Status must be either 'APPROVED' or 'REJECTED' for approval operations.")
        return value
    
    def update(self, instance, validated_data):
        """Custom update logic for approval"""
        from django.utils import timezone
        
        if validated_data.get('status') in ['APPROVED', 'REJECTED']:
            validated_data['approved_at'] = timezone.now()

        if validated_data.get('status') == 'REJECTED' and not validated_data.get('remarks'):
            raise serializers.ValidationError("Remarks is required for rejected overtime record")
        
        return super().update(instance, validated_data)


class OvertimeRecordListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing overtime records"""
    
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField()
    overtime_type_name = serializers.CharField(source='overtime_type.overtime_name', read_only=True)
    overtime_code = serializers.CharField(source='overtime_type.overtime_code', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    can_delete = serializers.SerializerMethodField()
    
    class Meta:
        model = OvertimeRecord
        fields = [
            'id', 'employee_id_display', 'employee_name', 'overtime_type_name',
            'overtime_code',
            'pay_period_name', 'overtime_date', 'hours_worked', 'total_amount',
            'status', 'created_at',
            'can_delete'
        ]

    def get_can_delete(self,obj):
        if obj.status in ['APPROVED', 'PAID']:
            return False
        return True
    
    def get_employee_name(self, obj):
        """Get employee full name"""
        if obj.employee:
            names = [
                obj.employee.employee_first_name,
                obj.employee.employee_middle_name,
                obj.employee.employee_last_name
            ]
            return ' '.join(filter(None, names))
        return None

# ---------------------------------------------------------------------------
# Bonus type: list, detail, create, update
# ---------------------------------------------------------------------------

def validate_bonus_type_amounts(serializer, attrs):
    """Mirror ``BonusType.clean`` so a refusal arrives keyed by field.

    FIXED needs ``default_amount``, PERCENTAGE needs ``percentage``, PERFORMANCE takes an
    optional base ``default_amount``. A value the client sent for a field the calculation
    type does not use is refused; one carried over from the stored row (e.g. after switching
    the calculation type on update) is cleared instead.
    """
    instance = serializer.instance
    calculation_type = attrs.get('calculation_type', getattr(instance, 'calculation_type', None))

    def current(field):
        return attrs[field] if field in attrs else getattr(instance, field, None)

    unused = 'default_amount' if calculation_type == 'PERCENTAGE' else 'percentage'
    if current(unused) is not None:
        if attrs.get(unused) is not None:
            raise serializers.ValidationError({
                unused: f"{unused.replace('_', ' ').capitalize()} should not be set for {calculation_type} calculation type."
            })
        attrs[unused] = None

    default_amount = current('default_amount')
    percentage = current('percentage')

    if calculation_type == 'FIXED':
        if default_amount is None or default_amount <= 0:
            raise serializers.ValidationError({
                'default_amount': 'Default amount must be greater than 0 for FIXED calculation type.'
            })
    elif calculation_type == 'PERCENTAGE':
        if percentage is None or not (0 < percentage <= 100):
            raise serializers.ValidationError({
                'percentage': 'Percentage must be greater than 0 and at most 100 for PERCENTAGE calculation type.'
            })
    elif calculation_type == 'PERFORMANCE':
        if default_amount is not None and default_amount < 0:
            raise serializers.ValidationError({
                'default_amount': 'Default amount cannot be negative for PERFORMANCE calculation type.'
            })


class BonusTypeListSerializer(serializers.ModelSerializer):
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)

    class Meta:
        model = BonusType
        fields = [
            'id',
            'bonus_name',
            'bonus_code',
            'calculation_type',
            'calculation_type_display',
            'default_amount',
            'percentage',
            'is_taxable',
            'is_recurring',
            'is_active',
        ]


class BonusTypeDetailSerializer(serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)

    class Meta:
        model = BonusType
        fields = [
            'id',
            'company_details',
            'bonus_name',
            'bonus_code',
            'calculation_type',
            'calculation_type_display',
            'default_amount',
            'percentage',
            'amount_display',
            'is_taxable',
            'is_recurring',
            'is_active',
            'description',
            'created_at',
            'updated_at'
        ]

    def get_company_details(self, obj):
        return company_details(obj)


class BonusTypeCreateSerializer(BlankToNoneMixin, serializers.ModelSerializer):
    """Create a bonus type with an automatically generated code."""
    blank_to_none_fields = ('default_amount', 'percentage')

    class Meta:
        model = BonusType
        fields = [
            'id', 'company', 'bonus_name', 'bonus_code', 'calculation_type', 'default_amount',
            'percentage', 'is_taxable', 'is_recurring', 'is_active', 'description'
        ]
        read_only_fields = ['id', 'bonus_code']
        validators = []  # Validate the generated code during creation.

    def validate_bonus_name(self, value):
        value = validate_non_blank_name(value, 'Bonus name')
        if len(value) < 3:
            raise serializers.ValidationError('Bonus name must be at least 3 characters long.')
        return value

    def validate(self, attrs):
        reject_supplied_code(self, 'bonus_code', 'Bonus')
        validate_bonus_type_amounts(self, attrs)
        return attrs

    def create(self, validated_data):
        return create_with_generated_code(self, validated_data, 'bonus_code', 'bonus_name', 'BONUS')


class BonusTypeUpdateSerializer(BonusTypeCreateSerializer):
    """Update a bonus type; its company and code are fixed once created."""

    class Meta(BonusTypeCreateSerializer.Meta):
        read_only_fields = ['id', 'company', 'bonus_code']


# ---------------------------------------------------------------------------
# Bonus record: list, detail, create, update
# ---------------------------------------------------------------------------

BONUS_RECORD_PERMISSION = 'bonus-records'
# Only a pending bonus can be edited, approved, rejected or deleted. Once it has been
# decided it stays on record: an approved or paid one is money already committed, and a
# rejected one is the trail of that decision.
BONUS_RECORD_EDITABLE_STATUSES = ('PENDING',)
BONUS_RECORD_DELETABLE_STATUSES = ('PENDING',)
#: The grant `mark-as-paid` is gated on — the same action payroll runs and payment collections use.
BONUS_RECORD_MARK_AS_PAID_ACTION = 'mark-as-pay'


class BonusRecordListSerializer(serializers.ModelSerializer):
    employee_full_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    bonus_type_name = serializers.CharField(source='bonus_type.bonus_name', read_only=True)
    bonus_type_code = serializers.CharField(source='bonus_type.bonus_code', read_only=True)
    calculation_type = serializers.CharField(source='bonus_type.calculation_type', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    calculated_amount = serializers.SerializerMethodField()

    class Meta:
        model = BonusRecord
        fields = [
            'id', 'employee', 'employee_full_name',
            'bonus_type', 'bonus_type_name', 'bonus_type_code', 'calculation_type',
            'pay_period', 'pay_period_name',
            'bonus_amount','calculated_amount', 'bonus_date', 'status', 'status_display', 'created_at',
        ]
        read_only_fields = fields

    def get_calculated_amount(self, obj):
        """What the bonus type works out to from the employee's salary; `bonus_amount` is what the user entered."""
        try:
            return obj.calculate_bonus_amount()
        except ValueError:
            return None


class BonusRecordDetailSerializer(serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    bonus_type_details = serializers.SerializerMethodField()
    pay_period_details = serializers.SerializerMethodField()
    approved_by_details = serializers.SerializerMethodField()
    calculated_amount = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_approve = serializers.SerializerMethodField()
    can_reject = serializers.SerializerMethodField()
    can_mark_as_paid = serializers.SerializerMethodField()

    class Meta:
        model = BonusRecord
        fields = [
            'id',
            'employee_details',
            'bonus_type_details',
            'pay_period_details',
            'bonus_amount',
            'calculated_amount',
            'bonus_date',
            'status',
            'status_display',
            'approved_by_details',
            'approved_at',
            'remarks',
            'created_at',
            'updated_at',
            'can_edit',
            'can_delete',
            'can_approve',
            'can_reject',
            'can_mark_as_paid',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return employee_details(obj.employee)

    def get_bonus_type_details(self, obj):
        bonus_type = obj.bonus_type
        return {
            'id': bonus_type.id,
            'bonus_name': bonus_type.bonus_name,
            'bonus_code': bonus_type.bonus_code,
            'calculation_type': bonus_type.calculation_type,
            'default_amount': bonus_type.default_amount,
            'percentage': bonus_type.percentage,
            'is_taxable': bonus_type.is_taxable,
        }

    def get_pay_period_details(self, obj):
        # pay_period is SET_NULL: a bonus raised before its period exists has none.
        if not obj.pay_period_id:
            return {}
        pay_period = obj.pay_period
        return {
            'id': pay_period.id,
            'period_name': pay_period.period_name,
            'start_date': str(pay_period.start_date),
            'end_date': str(pay_period.end_date),
        }

    def get_approved_by_details(self, obj):
        return actor_info(obj, 'approved_by')

    def get_calculated_amount(self, obj):
        """What the bonus type works out to from the employee's salary; `bonus_amount` is what the user entered."""
        try:
            return obj.calculate_bonus_amount()
        except ValueError:
            return None

    def _has_permission(self, action):
        from manage_permissions.manage_permission_decorators import check_user_permission
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        employee_profile = getattr(user, 'employee_profile', None)
        company_id = getattr(employee_profile, 'employee_company_id', None)
        return check_user_permission(user, BONUS_RECORD_PERMISSION, action, company_id)

    def get_can_edit(self, obj):
        return obj.status in BONUS_RECORD_EDITABLE_STATUSES and self._has_permission('update')

    def get_can_delete(self, obj):
        return obj.status in BONUS_RECORD_DELETABLE_STATUSES and self._has_permission('delete')

    def get_can_approve(self, obj):
        return obj.status == 'PENDING' and self._has_permission('approve')

    def get_can_reject(self, obj):
        return obj.status == 'PENDING' and self._has_permission('reject')

    def get_can_mark_as_paid(self, obj):
        return obj.status == 'APPROVED' and self._has_permission(BONUS_RECORD_MARK_AS_PAID_ACTION)


#: The user always states what to pay; `calculated_amount` is only the reference.
BONUS_AMOUNT_REQUIRED = {
    'required': True,
    'allow_null': False,
    'error_messages': {'required': "Bonus amount is required.", 'null': "Bonus amount is required."},
}


class BonusRecordWriteMixin(BlankToNoneMixin):
    """Validation shared by the bonus record create and update serializers"""
    blank_to_none_fields = ('bonus_amount', 'pay_period')

    def validate_bonus_amount(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Bonus amount must be greater than zero.")
        return value

    def validate_bonus_type(self, value):
        if not value.is_active:
            raise serializers.ValidationError("Selected bonus type is inactive.")
        return value

    def validate_company_links(self, data):
        instance = self.instance
        employee = data.get('employee', getattr(instance, 'employee', None))
        bonus_type = data.get('bonus_type', getattr(instance, 'bonus_type', None))
        pay_period = data.get('pay_period', getattr(instance, 'pay_period', None))

        if employee and bonus_type and employee.employee_company_id != bonus_type.company_id:
            raise serializers.ValidationError({
                'bonus_type': "Selected bonus type does not belong to the employee's company."
            })
        if pay_period and bonus_type and pay_period.company_id != bonus_type.company_id:
            raise serializers.ValidationError({
                'pay_period': "Selected pay period does not belong to the bonus type's company."
            })

    def validate_pay_period_required(self, data):
        # The model keeps pay_period nullable (SET_NULL), but every bonus raised
        # or edited here must name one. Checked on the resolved value so a
        # partial update cannot clear it, nor leave an old record without one.
        pay_period = data.get('pay_period', getattr(self.instance, 'pay_period', None))
        if pay_period is None:
            raise serializers.ValidationError({'pay_period': "Pay period is required."})

    def validate_one_per_period(self, data):
        """An employee gets at most one bonus of a type per pay period. A rejected one does not count."""
        instance = self.instance
        employee = data.get('employee', getattr(instance, 'employee', None))
        bonus_type = data.get('bonus_type', getattr(instance, 'bonus_type', None))
        pay_period = data.get('pay_period', getattr(instance, 'pay_period', None))
        if not (employee and bonus_type and pay_period):
            return

        existing = BonusRecord.objects.filter(
            employee=employee, bonus_type=bonus_type, pay_period=pay_period,
        ).exclude(status='REJECTED')
        if instance is not None:
            existing = existing.exclude(pk=instance.pk)
        if existing.exists():
            raise serializers.ValidationError({
                'bonus_type': (
                    f"{employee.employee_id} already has a {bonus_type.bonus_name} bonus "
                    f"for pay period {pay_period.period_name}."
                )
            })

    def validate(self, data):
        self.validate_pay_period_required(data)
        self.validate_company_links(data)
        self.validate_one_per_period(data)
        return data


class BonusRecordCreateSerializer(BonusRecordWriteMixin, serializers.ModelSerializer):
    """Raise a bonus for an employee; it starts out pending approval."""

    class Meta:
        model = BonusRecord
        fields = ['id', 'employee', 'bonus_type', 'pay_period', 'bonus_amount', 'bonus_date', 'remarks']
        read_only_fields = ['id']
        extra_kwargs = {'pay_period': {'required': True}, 'bonus_amount': BONUS_AMOUNT_REQUIRED}


class BonusRecordUpdateSerializer(BonusRecordWriteMixin, serializers.ModelSerializer):
    """Edit a pending bonus. The employee is fixed; a bonus for someone else is a new record."""

    class Meta:
        model = BonusRecord
        fields = ['id', 'employee', 'bonus_type', 'pay_period', 'bonus_amount', 'bonus_date', 'remarks']
        read_only_fields = ['id', 'employee']
        # Partial updates may leave it out, but cannot clear it.
        extra_kwargs = {'bonus_amount': BONUS_AMOUNT_REQUIRED}


class BonusRecordDecisionSerializer(serializers.Serializer):
    """Body of an approve or reject call."""
    remarks = serializers.CharField(required=False, allow_blank=True)


class BonusRecordBulkDecisionSerializer(BonusRecordDecisionSerializer):
    """Body of a bulk approve or reject call."""
    action = serializers.ChoiceField(choices=('approve', 'reject'))
    bonus_record_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False, max_length=500
    )


class LoanTypeSerializer(serializers.ModelSerializer):
    """Serializer for LoanType model"""

    interest_method_display = serializers.CharField(
        source='get_interest_method_display', read_only=True)

    class Meta:
        model = LoanType
        fields = [
            'id', 'company', 'loan_name', 'loan_code', 'max_loan_amount',
            'allow_multiple',
            'max_loan_calculation_type', 'max_loan_percentage',
            'interest_rate', 'interest_method', 'interest_method_display',
            'max_repayment_period_months', 'repayment_type',
            'is_active', 'description', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def validate(self, data):
        """Cross-field validation"""
        calculation_type = data.get('max_loan_calculation_type')
        max_loan_amount = data.get('max_loan_amount')
        max_loan_percentage = data.get('max_loan_percentage')
        
        if calculation_type == 'FIXED':
            if not max_loan_amount:
                raise serializers.ValidationError("Max loan amount is required when using fixed calculation type.")
        elif calculation_type == 'PERCENTAGE':
            if not max_loan_percentage:
                raise serializers.ValidationError("Max loan percentage is required when using percentage calculation type.")
            if max_loan_percentage <= 0:
                raise serializers.ValidationError("Max loan percentage must be greater than 0.")
        
        return data
    
    def validate_loan_code(self, value):
        """Validate that loan_code is unique within company"""
        if self.instance:
            # Update case - exclude current instance
            if LoanType.objects.filter(
                company=self.initial_data.get('company', self.instance.company),
                loan_code=value
            ).exclude(id=self.instance.id).exists():
                raise serializers.ValidationError("Loan code already exists for this company.")
        else:
            # Create case
            if LoanType.objects.filter(
                company=self.initial_data.get('company'),
                loan_code=value
            ).exists():
                raise serializers.ValidationError("Loan code already exists for this company.")
        return value
    
    def validate_max_loan_amount(self, value):
        """Validate max loan amount"""
        if value is not None and value <= 0:
            raise serializers.ValidationError("Maximum loan amount must be greater than 0.")
        return value
    
    def validate_max_loan_percentage(self, value):
        """Validate max loan percentage"""
        if value is not None:
            if value <= 0:
                raise serializers.ValidationError("Maximum loan percentage must be greater than 0.")
            if value > 1000:
                raise serializers.ValidationError("Maximum loan percentage cannot exceed 1000%.")
        return value
    
    def validate_interest_rate(self, value):
        """Validate interest rate"""
        if value < 0 or value > 100:
            raise serializers.ValidationError("Interest rate must be between 0 and 100.")
        return value
    
    def validate_max_repayment_period_months(self, value):
        """Validate repayment period"""
        if value < 1:
            raise serializers.ValidationError("Repayment period must be at least 1 month.")
        return value

# ---------------------------------------------------------------------------
# Loan type: list, detail, create, update
# ---------------------------------------------------------------------------

LOAN_TYPE_FIELDS = [
    'id',
    'loan_name',
    'loan_code',
    'max_loan_calculation_type',
    'max_loan_calculation_type_display',
    'max_loan_amount',
    'max_loan_percentage',
    'interest_rate',
    'interest_method',
    'interest_method_display',
    'max_repayment_period_months',
    'repayment_type',
    'repayment_type_display',
    'allow_multiple',
    'is_active',
]


class LoanTypeListSerializer(serializers.ModelSerializer):
    max_loan_calculation_type_display = serializers.CharField(source='get_max_loan_calculation_type_display', read_only=True)
    interest_method_display = serializers.CharField(source='get_interest_method_display', read_only=True)
    repayment_type_display = serializers.CharField(source='get_repayment_type_display', read_only=True)

    class Meta:
        model = LoanType
        fields = LOAN_TYPE_FIELDS


class LoanTypeDetailSerializer(LoanTypeListSerializer):
    company_details = serializers.SerializerMethodField()

    class Meta:
        model = LoanType
        fields = LOAN_TYPE_FIELDS + ['company_details', 'description', 'created_at', 'updated_at']

    def get_company_details(self, obj):
        return company_details(obj)


class LoanTypeCreateSerializer(serializers.ModelSerializer):
    """Create a loan type with an automatically generated code."""

    class Meta:
        model = LoanType
        fields = [
            'id', 'company', 'loan_name', 'loan_code', 'max_loan_calculation_type', 'max_loan_amount',
            'max_loan_percentage', 'interest_rate', 'interest_method', 'max_repayment_period_months',
            'repayment_type', 'allow_multiple', 'is_active', 'description'
        ]
        read_only_fields = ['id', 'loan_code']
        validators = []  # Validate the generated code during creation.

    def validate_loan_name(self, value):
        return validate_non_blank_name(value, 'Loan name')

    def validate_max_loan_amount(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Maximum loan amount must be greater than 0.")
        return value

    def validate_max_loan_percentage(self, value):
        if value is not None:
            if value <= 0:
                raise serializers.ValidationError("Maximum loan percentage must be greater than 0.")
            if value > 1000:
                raise serializers.ValidationError("Maximum loan percentage cannot exceed 1000%.")
        return value

    def validate_interest_rate(self, value):
        if value < 0 or value > 100:
            raise serializers.ValidationError("Interest rate must be between 0 and 100.")
        return value

    def validate_max_repayment_period_months(self, value):
        if value < 1:
            raise serializers.ValidationError("Repayment period must be at least 1 month.")
        return value

    def validate(self, attrs):
        reject_supplied_code(self, 'loan_code', 'Loan')
        instance = self.instance
        calculation_type = attrs.get('max_loan_calculation_type', getattr(instance, 'max_loan_calculation_type', 'FIXED'))
        max_loan_amount = attrs.get('max_loan_amount', getattr(instance, 'max_loan_amount', None))
        max_loan_percentage = attrs.get('max_loan_percentage', getattr(instance, 'max_loan_percentage', None))
        if calculation_type == 'FIXED' and not max_loan_amount:
            raise serializers.ValidationError({
                'max_loan_amount': 'Max loan amount is required when using fixed calculation type.'
            })
        if calculation_type == 'PERCENTAGE' and not max_loan_percentage:
            raise serializers.ValidationError({
                'max_loan_percentage': 'Max loan percentage is required when using percentage calculation type.'
            })
        return attrs

    def create(self, validated_data):
        return create_with_generated_code(self, validated_data, 'loan_code', 'loan_name', 'LOAN')


class LoanTypeUpdateSerializer(LoanTypeCreateSerializer):
    """Update a loan type; its company and code are fixed once created."""

    class Meta(LoanTypeCreateSerializer.Meta):
        read_only_fields = ['id', 'company', 'loan_code']


# ---------------------------------------------------------------------------
# Loan calculator: request bodies
# ---------------------------------------------------------------------------

LOAN_CALCULATION_METHOD_CHOICES = [
    ('simple', 'Flat Rate (Simple Interest)'),
    ('compound', 'Reducing Balance (EMI)'),
]


def validate_installment_ceiling(value):
    # Imported here: utils_loan pulls in reportlab/openpyxl, which serializers should not load.
    from .utils.utils_loan import MAX_INSTALLMENTS
    if value > MAX_INSTALLMENTS:
        raise serializers.ValidationError(f"Total installments cannot exceed {MAX_INSTALLMENTS}.")
    return value


class LoanCalculationInputSerializer(serializers.Serializer):
    loan_amount = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal('0.01'))
    interest_rate = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal('0'), max_value=Decimal('100'))
    total_installments = serializers.IntegerField(min_value=1)
    calculation_method = serializers.ChoiceField(choices=LOAN_CALCULATION_METHOD_CHOICES, default='simple')

    def validate_total_installments(self, value):
        return validate_installment_ceiling(value)


class LoanScheduleInputSerializer(LoanCalculationInputSerializer):
    start_date = serializers.DateField(default=date.today)


class LoanEligibilityInputSerializer(serializers.Serializer):
    employee_id = serializers.CharField()
    loan_type_id = serializers.IntegerField(min_value=1)
    requested_amount = serializers.DecimalField(max_digits=15, decimal_places=2, min_value=Decimal('0.01'))
    total_installments = serializers.IntegerField(min_value=1, required=False, allow_null=True)

    def validate_total_installments(self, value):
        return validate_installment_ceiling(value) if value is not None else value


class LoanSettlementInputSerializer(serializers.Serializer):
    settlement_date = serializers.DateField(default=date.today)
    penalty_rate = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal('0'), default=Decimal('0'))


class SignatoryBridgeMixin:
    """Resolves a record's ERP signatory strip in a single round-trip window.

    ``signatory_details`` and ``signatory_history`` each used to make their own
    blocking call to ERP from inside ``to_representation``, so every detail page
    paid the cross-service latency twice, in series. Measured on a loan detail
    with ERP unhealthy: 42.1s of a 42.3s response, against 0.12s of database
    work. Resolving both together halves that, and the short read timeout plus
    the breaker in ``signatory_bridge.client`` bound what remains.

    Memoised per pk so the two fields share one fetch. Note the *List*
    serializers deliberately omit both fields — a list would be one ERP round
    trip per row, which no timeout can make acceptable.

    Subclasses set ``signatory_task_type`` to the ERP task key.
    """

    signatory_task_type = None

    def _signatory_payload(self, obj):
        from signatory_bridge.client import fetch_details_and_history

        cache = getattr(self, '_signatory_cache', None)
        if cache is None:
            cache = self._signatory_cache = {}
        if obj.pk not in cache:
            self._prefetch_list_signatories(cache)
        if obj.pk not in cache:
            cache[obj.pk] = fetch_details_and_history(
                self.signatory_task_type, obj.pk, self._signatory_employee_id(),
                self.context.get('all_false', False),
            )
        return cache[obj.pk]

    def _signatory_employee_id(self):
        request = self.context.get('request')
        return request.user.username if request and request.user.is_authenticated else None

    def _prefetch_list_signatories(self, cache):
        """
        In a list render, fetch every row's signatory strip with one bulk ERP call.

        The child serializer is shared by all rows, so this runs on the first row and
        fills the cache for the rest. If the bulk call fails, rows fall back to their
        own reads exactly as before.
        """
        from signatory_bridge.client import fetch_signatory_bulk

        if getattr(self, '_signatory_list_prefetched', False):
            return
        self._signatory_list_prefetched = True

        parent = getattr(self, 'parent', None)
        if not isinstance(parent, serializers.ListSerializer) or parent.instance is None:
            return
        pks = [row.pk for row in parent.instance if getattr(row, 'pk', None) is not None]
        if len(pks) < 2:
            return

        bulk = fetch_signatory_bulk(
            self.signatory_task_type, pks, self._signatory_employee_id(),
            self.context.get('all_false', False),
        )
        if bulk is None:
            return
        for pk in pks:
            parts = bulk.get(str(pk))
            if parts is not None:
                cache[pk] = (parts.get('details'), parts.get('history'))

    def get_signatory_details(self, obj):
        return self._signatory_payload(obj)[0]

    def get_signatory_history(self, obj):
        return self._signatory_payload(obj)[1]


class EmployeeLoanListSerializer(serializers.ModelSerializer):
    """Serializer for EmployeeLoan model"""
    # Human-readable label for the reportable purpose category; the raw
    # code stays writable so clients post the choice value.
    purpose_display = serializers.CharField(source='get_purpose_display', read_only=True)
    
    employee_details = serializers.SerializerMethodField()
    approved_by_name = serializers.CharField(source='approved_by.employee_first_name', read_only=True)
    company_id = serializers.CharField(source='employee.employee_company.id',read_only=True)
    loan_type_name = serializers.CharField(source='loan_type.loan_name', read_only=True)
    can_delete = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeLoan
        fields = [
            'id','employee_details','company_id','loan_type_name',
            'loan_amount', 'interest_rate', 'loan_date', 'repayment_start_date',
            'can_delete',
            'total_installments', 'installment_amount', 'total_paid',
            'remaining_balance', 'status','approved_by_name','approved_at',
            'reason', 'purpose', 'purpose_display',
            'remarks', 'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'remaining_balance', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'loan_type_name','installment_amount'
        ]

    def get_can_delete(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return employee_details(employee)
        return {}

    def to_representation(self, instance):
        """Override to show computed amount in responses"""
        data = super().to_representation(instance)

        if instance.interest_rate and instance.interest_rate > 0:
            data['interest_rate'] = instance.interest_rate
        else:
            data['interest_rate'] = instance.loan_type.interest_rate

        return data

def validate_loan_type_limits(serializer, data):
    """Enforce the loan type's amount and tenure ceilings.

    Called from ``validate()`` rather than from ``validate_<field>`` hooks
    deliberately. The field-level versions read ``self.initial_data['loan_type']``,
    which is absent from any partial update that changes the installments without
    resending the type — and absent by construction from
    :class:`EmployeeLoanUpdateSerializer`, where ``loan_type`` is read-only. Both
    checks therefore never fired on update, and a loan could be edited to any
    number of installments. Resolving the type from validated data *or the
    instance* closes both paths at once.

    The amount ceiling goes through ``get_max_loan_amount_for_employee`` rather
    than reading ``max_loan_amount`` directly: that column is null for
    PERCENTAGE-type loan types (where the ceiling is a multiple of the employee's
    salary), so comparing against it raised TypeError instead of validating.
    """
    loan_type = data.get('loan_type') or getattr(serializer.instance, 'loan_type', None)
    if loan_type is None:
        return

    total_installments = data.get('total_installments')
    if total_installments is None and serializer.instance is not None:
        total_installments = serializer.instance.total_installments
    if total_installments is not None and total_installments > loan_type.max_repayment_period_months:
        raise serializers.ValidationError({
            'total_installments': (
                f"Total installments cannot exceed "
                f"{loan_type.max_repayment_period_months} months for "
                f"{loan_type.loan_name}."
            )
        })

    loan_amount = data.get('loan_amount')
    if loan_amount is None and serializer.instance is not None:
        loan_amount = serializer.instance.loan_amount
    if loan_amount is None:
        return

    employee = data.get('employee') or getattr(serializer.instance, 'employee', None)
    if employee is None:
        return

    max_amount = loan_type.get_max_loan_amount_for_employee(employee)
    # A PERCENTAGE-type ceiling resolves to 0 when the employee has no active
    # salary structure. That is "unknown", not "nothing allowed" — blocking here
    # would make the loan un-raisable for a reason the form cannot explain.
    if max_amount and loan_amount > max_amount:
        raise serializers.ValidationError({
            'loan_amount': (
                f"Loan amount cannot exceed maximum limit of {max_amount} "
                f"for {loan_type.loan_name}."
            )
        })


class LoanInstallmentScheduleSerializer(serializers.ModelSerializer):
    """One row of a loan's amortization table.

    The principal/interest split is the whole point of the model — the ledger
    settles a receivable with the first and books income with the second — so
    both components are exposed alongside the total rather than only the amount
    due.
    """

    pay_period_name = serializers.CharField(
        source='paid_in_pay_period.period_name', read_only=True, default=None)

    class Meta:
        model = LoanInstallmentSchedule
        fields = [
            'id', 'installment_no', 'due_date',
            'principal_component', 'interest_component', 'total_amount',
            'is_paid', 'paid_amount', 'paid_in_pay_period', 'pay_period_name',
        ]
        read_only_fields = fields


class OwnerFixedOnEditMixin:
    """The employee a loan or advance belongs to is chosen when it is created. An edit,
    whoever makes it, never moves the request to somebody else."""

    def get_fields(self):
        fields = super().get_fields()
        if isinstance(self.instance, self.Meta.model):
            fields['employee'].read_only = True
        return fields


class EmployeeLoanSerializer(OwnerFixedOnEditMixin, SignatoryBridgeMixin, serializers.ModelSerializer):
    """Serializer for EmployeeLoan model"""
    signatory_task_type = 'employee_loan'

    # Human-readable label for the reportable purpose category; the raw
    # code stays writable so clients post the choice value.
    purpose_display = serializers.CharField(source='get_purpose_display', read_only=True)

    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    employee_details = serializers.SerializerMethodField()
    approved_by_name = serializers.CharField(source='approved_by.employee_first_name', read_only=True)
    company_id = serializers.CharField(source='employee.employee_company.id',read_only=True)
    loan_type_name = serializers.CharField(source='loan_type.loan_name', read_only=True)
    can_submit = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    updated_by_info = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeLoan
        fields = [
            'id', 'employee', 'employee_name','employee_details','company_id','loan_type', 'loan_type_name',
            'loan_amount', 'interest_rate', 'loan_date', 'repayment_start_date',
            'can_submit',
            'can_edit','can_delete','signatory_details','signatory_history',
            'total_installments', 'installment_amount', 'total_paid',
            'remaining_balance', 'status', 'approved_by', 'approved_by_name','approved_at',
            'reason', 'purpose', 'purpose_display',
            'remarks', 'created_at', 'updated_at','created_by_info','updated_by_info'
        ]
        # Status, approver and money recovered are set by the signatory callback, the
        # disbursement and payroll. Writable, they let a request approve itself.
        read_only_fields = [
            'id', 'remaining_balance', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'loan_type_name','installment_amount',
            'status', 'approved_by', 'total_paid',
        ]

    def get_updated_by_info(self,obj):
        return actor_info(obj, 'updated_by')

    def get_created_by_info(self,obj):
        return actor_info(obj, 'created_by')

    def get_can_submit(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_can_edit(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_can_delete(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return employee_details(employee)
        return {}
    
    def validate_interest_rate(self, value):
        """Validate interest rate"""
        if value < 0 or value > 100:
            raise serializers.ValidationError("Interest rate must be between 0 and 100.")
        return value

    def validate(self, data):
        """Cross-field validation"""
        # The reason is mandatory on every create, and an edit may not blank it. An edit
        # that leaves `reason` out of the payload is let through so partial updates from
        # elsewhere — and loans that predate the rule — are not rejected for it.
        if not self.instance or 'reason' in data:
            reason = (data.get('reason') or '').strip()
            if not reason:
                raise serializers.ValidationError({'reason': ['Reason is required.']})
            data['reason'] = reason

        loan_date = data.get('loan_date')
        repayment_start_date = data.get('repayment_start_date')

        if loan_date and repayment_start_date:
            if repayment_start_date < loan_date:
                raise serializers.ValidationError(
                    "Repayment start date cannot be before loan date."
                )

        validate_loan_type_limits(self, data)

        # Calculate installment amount if loan_amount and total_installments are provided
        loan_amount = data.get('loan_amount')
        total_installments = data.get('total_installments')
        interest_rate = Decimal(str(data.get('interest_rate', 0)))

        if loan_amount and total_installments:
            # Simple calculation: (loan_amount + interest) / installments
            total_with_interest = loan_amount * (1 + (interest_rate / 100))
            data['installment_amount'] = (total_with_interest / total_installments).quantize(
                Decimal('1'), rounding=ROUND_HALF_UP
            )

        if not self.instance:
            employee = data.get('employee')
            loan_type = data.get('loan_type')
            if EmployeeLoan.objects.filter(employee=employee, status='PENDING').exists():
                raise serializers.ValidationError('Pending Employee Loan already exists')
            if loan_type and not loan_type.allow_multiple:
                # LIVE_STATUSES — a disbursed loan must still block a second one, which the
                # literal ['APPROVED', 'ACTIVE'] stopped doing once DISBURSED existed.
                if EmployeeLoan.objects.filter(
                    employee=employee, loan_type=loan_type,
                    status__in=EmployeeLoan.LIVE_STATUSES
                ).exists():
                    raise serializers.ValidationError(
                        'Employee already has an active or approved loan of this type. '
                        'Cannot create a new loan until it is completed or cancelled.'
                    )

        return data

    def to_representation(self, instance):
        """Override to show computed amount in responses"""
        data = super().to_representation(instance)

        if instance.interest_rate and instance.interest_rate > 0:
            data['interest_rate'] = instance.interest_rate
        else:
            data['interest_rate'] = instance.loan_type.interest_rate

        return data

    # signatory_details / signatory_history come from SignatoryBridgeMixin,
    # which fetches both in one window instead of two serial ERP calls.


class EmployeeLoanUpdateSerializer(serializers.ModelSerializer):
    """Serializer for EmployeeLoan model"""
    # Human-readable label for the reportable purpose category; the raw
    # code stays writable so clients post the choice value.
    purpose_display = serializers.CharField(source='get_purpose_display', read_only=True)
    
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    loan_type_name = serializers.CharField(source='loan_type.loan_name', read_only=True)
    
    class Meta:
        model = EmployeeLoan
        fields = [
            'id', 'employee', 'employee_name', 'loan_type', 'loan_type_name',
            'loan_amount', 'interest_rate', 'loan_date', 'repayment_start_date',
            'total_installments', 'installment_amount', 'total_paid',
            'remaining_balance', 'status', 'approved_by', 'approved_at',
            'reason', 'purpose', 'purpose_display',
            'remarks', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id','employee','remaining_balance', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'loan_type','loan_type_name','total_paid','status'
        ]
    
    def validate_interest_rate(self, value):
        """Validate interest rate"""
        if value < 0 or value > 100:
            raise serializers.ValidationError("Interest rate must be between 0 and 100.")
        return value

    def validate(self, data):
        """Cross-field validation"""
        loan_date = data.get('loan_date')
        repayment_start_date = data.get('repayment_start_date')

        if loan_date and repayment_start_date:
            if repayment_start_date < loan_date:
                raise serializers.ValidationError(
                    "Repayment start date cannot be before loan date."
                )

        # `loan_type` is read-only on this serializer, so the ceilings can only be
        # resolved from the instance — which is exactly what the helper does.
        validate_loan_type_limits(self, data)

        # Calculate installment amount if loan_amount and total_installments are provided
        loan_amount = data.get('loan_amount')
        total_installments = data.get('total_installments')
        interest_rate = Decimal(str(data.get('interest_rate', 0)))

        if loan_amount and total_installments:
            # Simple calculation: (loan_amount + interest) / installments
            total_with_interest = loan_amount * (1 + (interest_rate / 100))
            data['installment_amount'] = (total_with_interest / total_installments).quantize(
                Decimal('1'), rounding=ROUND_HALF_UP
            )

        if not self.instance:
            employee = data.get('employee')
            if EmployeeLoan.objects.filter(employee=employee, status='PENDING').exists():
                raise serializers.ValidationError('Pending Employee Loan already exists')

        return data
    
    def to_representation(self, instance):
        """Override to show computed amount in responses"""
        data = super().to_representation(instance)
        
        if instance.interest_rate and instance.interest_rate > 0:
            data['interest_rate'] = instance.interest_rate
        else:
            data['interest_rate'] = instance.loan_type.interest_rate
            
        return data
    

class LoanRepaymentSerializer(serializers.ModelSerializer):
    """Serializer for LoanRepayment model"""
    
    employee_id = serializers.CharField(source='loan.employee.employee_id', read_only=True)
    # The repayments list is read by people who know staff by name, not by
    # payroll id — without this the page could only ever be searched by id, and
    # its name filter matched an undefined field.
    employee_full_name = serializers.CharField(
        source='loan.employee.employee_full_name', read_only=True)
    employee_department = serializers.CharField(
        source='loan.employee.employee_department.name', read_only=True, default=None)
    employee_designation = serializers.CharField(
        source='loan.employee.employee_designation.title', read_only=True, default=None)
    loan_type_name = serializers.CharField(source='loan.loan_type.loan_name', read_only=True)
    pay_period_name = serializers.SerializerMethodField()

    class Meta:
        model = LoanRepayment
        fields = [
            'id', 'loan', 'employee_id', 'employee_full_name', 'employee_department',
            'employee_designation', 'loan_type_name', 'pay_period','pay_period_name',
            'repayment_date', 'amount_paid', 'principal_amount', 'interest_amount',
            'source', 'remarks', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at', 'employee_id', 'employee_full_name',
            'employee_department', 'employee_designation', 'loan_type_name', 'source',
        ]
    
    def validate_amount_paid(self, value):
        """Validate amount paid"""
        if value <= 0:
            raise serializers.ValidationError("Amount paid must be greater than 0.")
        return value
    
    def validate_principal_amount(self, value):
        """Validate principal amount"""
        if value < 0:
            raise serializers.ValidationError("Principal amount cannot be negative.")
        return value
    
    def validate_interest_amount(self, value):
        """Validate interest amount"""
        if value < 0:
            raise serializers.ValidationError("Interest amount cannot be negative.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        amount_paid = data.get('amount_paid')
        principal_amount = data.get('principal_amount') or 0
        interest_amount = data.get('interest_amount') or 0

        # Validate against loan remaining balance
        loan = data.get('loan')
        if loan and amount_paid:
            if amount_paid > loan.remaining_balance:
                raise serializers.ValidationError(
                    f"Payment amount ({amount_paid}) cannot exceed remaining balance "
                    f"({loan.remaining_balance})."
                )

        # The split has to account for the whole payment. principal_amount and
        # interest_amount were read here and then never compared against anything, so a
        # repayment whose parts did not add up was accepted — and since the ledger reduces
        # the balance by amount_paid while the schedule is written from the split, the
        # difference simply disappeared from the loan's history.
        if amount_paid is not None:
            split = principal_amount + interest_amount
            if split != amount_paid:
                raise serializers.ValidationError(
                    f"Principal ({principal_amount}) plus interest ({interest_amount}) "
                    f"must equal the amount paid ({amount_paid}); they total {split}."
                )

        return data

    def get_pay_period_name(self,obj):
        try:
            if obj:
                return str(obj.pay_period.payroll_run.run_name)
            else:
                return ""
        except:
            return ""

class LoanSettlementListSerializer(serializers.ModelSerializer):
    """One settlement in a list. Carries what the row's buttons may do."""

    employee_id = serializers.CharField(source='loan.employee.employee_id', read_only=True)
    employee_full_name = serializers.CharField(
        source='loan.employee.employee_full_name', read_only=True)
    employee_department = serializers.CharField(
        source='loan.employee.employee_department.name', read_only=True, default=None)
    company_id = serializers.CharField(source='loan.employee.employee_company_id', read_only=True)
    loan_type_name = serializers.CharField(source='loan.loan_type.loan_name', read_only=True)
    loan_balance = serializers.DecimalField(
        source='loan.remaining_balance', max_digits=15, decimal_places=2, read_only=True)
    settlement_type_label = serializers.CharField(
        source='get_settlement_type_display', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_receive = serializers.SerializerMethodField()
    can_close_short = serializers.SerializerMethodField()

    class Meta:
        model = LoanSettlement
        fields = [
            'id', 'loan', 'employee_id', 'employee_full_name', 'employee_department',
            'company_id', 'loan_type_name', 'loan_balance', 'settlement_type',
            'settlement_type_label', 'amount', 'settlement_date', 'status', 'status_label',
            'amount_received', 'closed_short', 'created_at', 'submitted_at',
            'can_edit', 'can_cancel', 'can_receive', 'can_close_short',
        ]
        read_only_fields = fields

    def _own(self):
        return bool(self.context.get('own'))

    def get_can_edit(self, obj):
        return obj.status == LoanSettlement.STATUS_DRAFT

    def get_can_cancel(self, obj):
        return obj.status == LoanSettlement.STATUS_PENDING or (
            obj.status == LoanSettlement.STATUS_APPROVED and not self._own())

    def get_can_receive(self, obj):
        return obj.status in LoanSettlement.RECEIVABLE_STATUSES and not self._own()

    def get_can_close_short(self, obj):
        return obj.status == LoanSettlement.STATUS_PARTIALLY_RECEIVED and not self._own()


class LoanSettlementDetailSerializer(SignatoryBridgeMixin, LoanSettlementListSerializer):
    signatory_task_type = 'loan_settlement'

    employee_details = serializers.SerializerMethodField()
    loan_details = serializers.SerializerMethodField()
    reschedule_option_label = serializers.CharField(
        source='get_reschedule_option_display', read_only=True)
    interest_method_label = serializers.CharField(
        source='get_interest_method_display', read_only=True)
    preferred_payment_method_label = serializers.CharField(
        source='get_preferred_payment_method_display', read_only=True)
    quote = serializers.SerializerMethodField()
    receipts = serializers.SerializerMethodField()
    attachments = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    approved_by_info = serializers.SerializerMethodField()
    closed_by_info = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(LoanSettlementListSerializer.Meta):
        fields = LoanSettlementListSerializer.Meta.fields + [
            'employee_details', 'loan_details', 'reschedule_option', 'reschedule_option_label',
            'preferred_payment_method', 'preferred_payment_method_label',
            'interest_method', 'interest_method_label', 'waive_interest', 'waiver_reason',
            'reason', 'remarks', 'principal_received', 'interest_received', 'close_reason',
            'closed_at', 'approved_at', 'quote', 'receipts', 'attachments',
            'created_by_info', 'approved_by_info', 'closed_by_info',
            'signatory_details', 'signatory_history',
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return employee_details(obj.loan.employee)

    def get_loan_details(self, obj):
        loan = obj.loan
        return {
            'id': loan.pk, 'loan_type_name': loan.loan_type.loan_name, 'status': loan.status,
            'status_label': loan.get_status_display(), 'loan_date': str(loan.loan_date),
            'loan_amount': str(loan.loan_amount), 'total_paid': str(loan.total_paid),
            'remaining_balance': str(loan.remaining_balance),
            'installment_amount': str(loan.installment_amount),
        }

    def get_quote(self, obj):
        """What is owed today. None once closed: the receipts are the answer then."""
        if (obj.status not in LoanSettlement.OPEN_STATUSES
                or obj.loan.status not in EmployeeLoan.RECOVERABLE_STATUSES):
            return None
        from service_payroll.utils._utils_loan.settlement.quote import quote_for_settlement
        return quote_for_settlement(obj, timezone.localdate()).as_dict()

    def get_receipts(self, obj):
        from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
            as_link, refresh_statuses,
        )
        receipts = list(obj.receipts.select_related('received_by', 'voided_by'))
        references = {reference.source_id: reference for reference in
                      ERPVoucherReference.objects.filter(
                          source_type=ERPVoucherReference.SOURCE_EMP_LOAN_SETTLE,
                          source_id__in=[str(receipt.pk) for receipt in receipts])}
        if references and not self._own():
            # Finance posts these in ERP and nothing is sent back. Never raises.
            refresh_statuses(references.values(), company=obj.loan.employee.employee_company)
        latest = LoanSettlementReceipt.objects.filter(
            settlement__loan=obj.loan_id, status=LoanSettlementReceipt.STATUS_RECEIVED,
        ).values_list('pk', flat=True).first()
        rows = []
        for receipt in receipts:
            row = {
                'id': receipt.pk, 'amount': str(receipt.amount),
                'principal_amount': str(receipt.principal_amount),
                'interest_amount': str(receipt.interest_amount),
                'receipt_date': str(receipt.receipt_date),
                'payment_method': receipt.payment_method,
                'payment_method_label': receipt.get_payment_method_display(),
                'cheque_number': receipt.cheque_number, 'reference_no': receipt.reference_no,
                'status': receipt.status, 'status_label': receipt.get_status_display(),
                'void_reason': receipt.void_reason,
                'voided_at': receipt.voided_at.isoformat() if receipt.voided_at else None,
            }
            if not self._own():
                row.update({
                    'remarks': receipt.remarks,
                    'received_by': actor_info(receipt.received_by),
                    'voided_by': actor_info(receipt.voided_by),
                    'voucher': as_link(references.get(str(receipt.pk))),
                    'can_void': receipt.pk == latest and not receipt.is_legacy_backfill,
                })
            rows.append(row)
        return rows

    def get_attachments(self, obj):
        return [{
            'id': item.pk, 'original_filename': item.original_filename,
            'file_size': item.file_size, 'uploaded_at': item.uploaded_at.isoformat(),
            'uploaded_by': actor_info(item.uploaded_by),
        } for item in obj.attachments.select_related('uploaded_by')]

    def get_created_by_info(self, obj):
        return actor_info(obj.created_by)

    def get_approved_by_info(self, obj):
        return actor_info(obj.approved_by)

    def get_closed_by_info(self, obj):
        return actor_info(obj.closed_by)

    def get_signatory_details(self, obj):
        # A draft has no approvals; asking ERP would cost a call to be told so.
        return None if obj.status == LoanSettlement.STATUS_DRAFT else self._signatory_payload(obj)[0]

    def get_signatory_history(self, obj):
        return None if obj.status == LoanSettlement.STATUS_DRAFT else self._signatory_payload(obj)[1]


class EmployeeLoanDetailSerializer(EmployeeLoanSerializer):
    """Detailed serializer for EmployeeLoan with repayment history"""
    
    repayments = LoanRepaymentSerializer(many=True, read_only=True)
    total_repayments = serializers.SerializerMethodField()
    
    class Meta(EmployeeLoanSerializer.Meta):
        fields = EmployeeLoanSerializer.Meta.fields + ['repayments', 'total_repayments']
    
    def get_total_repayments(self, obj):
        """Get total number of repayments made"""
        return obj.repayments.count()


class LoanSummarySerializer(serializers.Serializer):
    """Serializer for loan summary data"""
    
    total_loans = serializers.IntegerField()
    active_loans = serializers.IntegerField()
    completed_loans = serializers.IntegerField()
    total_loan_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_outstanding = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_paid = serializers.DecimalField(max_digits=15, decimal_places=2)


class LoanCalculationSerializer(serializers.Serializer):
    """Serializer for loan calculation requests"""
    
    loan_amount = serializers.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    interest_rate = serializers.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(100)])
    total_installments = serializers.IntegerField(validators=[MinValueValidator(1)])
    calculation_method = serializers.ChoiceField(choices=[('simple', 'Simple'), ('compound', 'Compound')], default='simple')
    start_date = serializers.DateField(required=False)
    
    def validate(self, data):
        """Cross-field validation for calculation data"""
        if data['loan_amount'] <= 0:
            raise serializers.ValidationError("Loan amount must be greater than 0")
        
        if data['total_installments'] <= 0:
            raise serializers.ValidationError("Total installments must be greater than 0")
        
        return data


class LoanCalculationResponseSerializer(serializers.Serializer):
    """Serializer for loan calculation responses"""
    
    loan_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    interest_rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    total_installments = serializers.IntegerField()
    calculation_method = serializers.CharField()
    installment_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_interest = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_payable = serializers.DecimalField(max_digits=15, decimal_places=2)
    effective_rate = serializers.DecimalField(max_digits=5, decimal_places=2)


class AmortizationScheduleItemSerializer(serializers.Serializer):
    """Serializer for individual amortization schedule items"""
    
    installment_number = serializers.IntegerField()
    due_date = serializers.DateField()
    installment_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    principal_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    interest_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    balance_before = serializers.DecimalField(max_digits=15, decimal_places=2)
    balance_after = serializers.DecimalField(max_digits=15, decimal_places=2)


class AmortizationScheduleSerializer(serializers.Serializer):
    """Serializer for complete amortization schedule"""
    
    loan_details = LoanCalculationSerializer()
    summary = LoanCalculationResponseSerializer()
    schedule = AmortizationScheduleItemSerializer(many=True)


class LoanEligibilityRequestSerializer(serializers.Serializer):
    """Serializer for loan eligibility check requests"""
    
    employee_id = serializers.CharField(max_length=20)
    loan_type_id = serializers.IntegerField()
    requested_amount = serializers.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    def validate_requested_amount(self, value):
        """Validate requested amount"""
        if value <= 0:
            raise serializers.ValidationError("Requested amount must be greater than 0")
        return value


class EligibilityCheckSerializer(serializers.Serializer):
    """Serializer for individual eligibility checks"""
    
    check = serializers.CharField()
    passed = serializers.BooleanField()
    message = serializers.CharField()


class LoanEligibilityResponseSerializer(serializers.Serializer):
    """Serializer for loan eligibility check responses"""
    
    eligible = serializers.BooleanField()
    checks = EligibilityCheckSerializer(many=True)
    recommended_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    estimated_installment = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_monthly_obligations = serializers.DecimalField(max_digits=15, decimal_places=2)
    details = serializers.DictField()


class EarlySettlementRequestSerializer(serializers.Serializer):
    """Serializer for early settlement calculation requests"""
    
    settlement_date = serializers.DateField(required=False)
    penalty_rate = serializers.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    
    def validate_settlement_date(self, value):
        """Validate settlement date"""
        if value and value < date.today():
            raise serializers.ValidationError("Settlement date cannot be in the past")
        return value


class EarlySettlementResponseSerializer(serializers.Serializer):
    """Serializer for early settlement calculation responses"""
    
    remaining_principal = serializers.DecimalField(max_digits=15, decimal_places=2)
    accrued_interest = serializers.DecimalField(max_digits=15, decimal_places=2)
    penalty_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_settlement_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    settlement_date = serializers.DateField()
    days_since_last_payment = serializers.IntegerField()


class LoanAnalyticsSerializer(serializers.Serializer):
    """Serializer for loan analytics data"""
    
    total_loans = serializers.IntegerField()
    active_loans = serializers.IntegerField()
    completed_loans = serializers.IntegerField()
    pending_loans = serializers.IntegerField()
    approved_loans = serializers.IntegerField()
    rejected_loans = serializers.IntegerField()
    total_disbursed = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_outstanding = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_collected = serializers.DecimalField(max_digits=18, decimal_places=2)
    collection_rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    default_loans = serializers.IntegerField()
    default_rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    avg_loan_size = serializers.DecimalField(max_digits=15, decimal_places=2)
    portfolio_yield = serializers.DecimalField(max_digits=5, decimal_places=2)


class MonthlyTrendSerializer(serializers.Serializer):
    """Serializer for monthly trend data"""
    
    month = serializers.CharField()
    loan_count = serializers.IntegerField()
    total_amount = serializers.DecimalField(max_digits=18, decimal_places=2)


class RepaymentPerformanceSerializer(serializers.Serializer):
    """Serializer for repayment performance data"""
    
    total_repayments = serializers.IntegerField()
    total_amount_collected = serializers.DecimalField(max_digits=18, decimal_places=2)
    avg_repayment_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    monthly_trend = MonthlyTrendSerializer(many=True)


class LoanTypeAnalysisSerializer(serializers.Serializer):
    """Serializer for loan type analysis data"""
    
    loan_type_name = serializers.CharField()
    loan_type_code = serializers.CharField()
    total_loans = serializers.IntegerField()
    active_loans = serializers.IntegerField()
    completed_loans = serializers.IntegerField()
    total_disbursed = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_outstanding = serializers.DecimalField(max_digits=18, decimal_places=2)
    avg_loan_size = serializers.DecimalField(max_digits=15, decimal_places=2)
    completion_rate = serializers.DecimalField(max_digits=5, decimal_places=2)


class OverdueLoanSerializer(serializers.Serializer):
    """Serializer for overdue loan data"""
    
    loan_id = serializers.IntegerField()
    employee_id = serializers.CharField()
    employee_name = serializers.CharField()
    loan_type = serializers.CharField()
    loan_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2)
    expected_payment_date = serializers.DateField()
    days_overdue = serializers.IntegerField()
    installment_amount = serializers.DecimalField(max_digits=15, decimal_places=2)


class LoanReportFilterSerializer(serializers.Serializer):
    """Serializer for loan report filters"""
    
    company_id = serializers.IntegerField(required=False)
    status = serializers.ChoiceField(
        choices=[
            ('PENDING', 'Pending'),
            ('APPROVED', 'Approved'),
            ('ACTIVE', 'Active'),
            ('COMPLETED', 'Completed'),
            ('REJECTED', 'Rejected'),
            ('CANCELLED', 'Cancelled'),
        ],
        required=False
    )
    loan_type_id = serializers.IntegerField(required=False)
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)
    
    def validate(self, data):
        """Validate date range"""
        date_from = data.get('date_from')
        date_to = data.get('date_to')
        
        if date_from and date_to and date_from > date_to:
            raise serializers.ValidationError("date_from cannot be after date_to")
        
        return data


class DetailedLoanReportSerializer(serializers.Serializer):
    """Serializer for detailed loan report data"""
    
    loan_id = serializers.IntegerField()
    employee_id = serializers.CharField()
    employee_name = serializers.CharField()
    company = serializers.CharField()
    loan_type = serializers.CharField()
    loan_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    interest_rate = serializers.DecimalField(max_digits=5, decimal_places=2)
    loan_date = serializers.DateField()
    repayment_start_date = serializers.DateField()
    total_installments = serializers.IntegerField()
    installment_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    total_paid = serializers.DecimalField(max_digits=15, decimal_places=2)
    remaining_balance = serializers.DecimalField(max_digits=15, decimal_places=2)
    status = serializers.CharField()
    repayments_made = serializers.IntegerField()
    last_payment_date = serializers.DateField(allow_null=True)
    progress_percentage = serializers.DecimalField(max_digits=5, decimal_places=2)
    approved_by = serializers.CharField(allow_null=True)
    approved_at = serializers.DateTimeField(allow_null=True)


class LoanReportSummarySerializer(serializers.Serializer):
    """Serializer for loan report summary"""
    
    total_loans = serializers.IntegerField()
    total_amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_outstanding = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_collected = serializers.DecimalField(max_digits=18, decimal_places=2)
    collection_rate = serializers.DecimalField(max_digits=5, decimal_places=2)


class ScheduleReportItemSerializer(serializers.Serializer):
    """Serializer for schedule report items"""
    
    loan_id = serializers.IntegerField()
    employee_id = serializers.CharField()
    employee_name = serializers.CharField()
    loan_type = serializers.CharField()
    due_date = serializers.DateField()
    installment_number = serializers.IntegerField()
    installment_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    principal_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    interest_amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    balance_before = serializers.DecimalField(max_digits=15, decimal_places=2)
    balance_after = serializers.DecimalField(max_digits=15, decimal_places=2)


class MonthlySummarySerializer(serializers.Serializer):
    """Serializer for monthly summary data"""
    
    month = serializers.CharField()
    total_collections = serializers.DecimalField(max_digits=18, decimal_places=2)
    loan_count = serializers.IntegerField()
    total_principal = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_interest = serializers.DecimalField(max_digits=18, decimal_places=2)


class EmployeeLoanSummarySerializer(serializers.Serializer):
    """Serializer for employee loan summary"""
    
    employee_id = serializers.CharField()
    total_loans = serializers.IntegerField()
    total_borrowed = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_outstanding = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_paid = serializers.DecimalField(max_digits=18, decimal_places=2)
    active_loans = serializers.IntegerField()
    completed_loans = serializers.IntegerField()
    loans = EmployeeLoanSerializer(many=True)


class LoanStatusUpdateSerializer(serializers.Serializer):
    """Serializer for loan status updates"""
    
    status = serializers.ChoiceField(
        choices=[
            ('PENDING', 'Pending'),
            ('APPROVED', 'Approved'),
            ('ACTIVE', 'Active'),
            ('COMPLETED', 'Completed'),
            ('REJECTED', 'Rejected'),
            ('CANCELLED', 'Cancelled'),
        ]
    )
    remarks = serializers.CharField(required=False, allow_blank=True)
    
    def validate_status(self, value):
        """Validate status transition"""
        if hasattr(self, 'instance') and self.instance:
            current_status = self.instance.status
            
            # Define valid status transitions
            valid_transitions = {
                'PENDING': ['APPROVED', 'REJECTED'],
                'APPROVED': ['ACTIVE', 'CANCELLED'],
                'ACTIVE': ['COMPLETED', 'CANCELLED'],
                'COMPLETED': [],  # Cannot change from completed
                'REJECTED': [],   # Cannot change from rejected
                'CANCELLED': []   # Cannot change from cancelled
            }
            
            if value not in valid_transitions.get(current_status, []):
                raise serializers.ValidationError(
                    f"Cannot change status from {current_status} to {value}"
                )
        
        return value


class BulkLoanActionSerializer(serializers.Serializer):
    """Serializer for bulk loan actions"""
    
    loan_ids = serializers.ListField(
        child=serializers.IntegerField(),
        min_length=1,
        max_length=100
    )
    action = serializers.ChoiceField(
        choices=[
            ('approve', 'Approve'),
            ('reject', 'Reject'),
            ('activate', 'Activate'),
            ('cancel', 'Cancel')
        ]
    )
    remarks = serializers.CharField(required=False, allow_blank=True)
    
    def validate_loan_ids(self, value):
        """Validate that all loan IDs exist"""
        from .models import EmployeeLoan
        
        existing_ids = set(EmployeeLoan.objects.filter(id__in=value).values_list('id', flat=True))
        invalid_ids = set(value) - existing_ids
        
        if invalid_ids:
            raise serializers.ValidationError(f"Invalid loan IDs: {list(invalid_ids)}")
        
        return value
    
def advance_disbursed_total(advance):
    """What has been paid out on ``advance``, kept on the row by the disbursement utils."""
    return advance.disbursed_amount


def advance_display_balance(advance):
    """Remaining Balance as people read it: the approved amount less what has been recovered.

    The model's ``remaining_balance`` differs for a part-paid advance — it holds only what
    payroll may recover so far — so it is not shown as is.
    """
    if advance.status == 'CONVERTED':
        # Paid as part of an approved salary instead: there is nothing to recover.
        return '0.00'
    return f'{advance.advance_amount - advance.total_recovered:.2f}'


class SalaryAdvanceSerializer(OwnerFixedOnEditMixin, SignatoryBridgeMixin, serializers.ModelSerializer):
    """Serializer for SalaryAdvance model with validation"""
    signatory_task_type = 'salary_advance'

    # Human-readable label for the reportable purpose category; the raw
    # code stays writable so clients post the choice value.
    purpose_display = serializers.CharField(source='get_purpose_display', read_only=True)

    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    approved_by_name = serializers.CharField(source='approved_by.employee_first_name', read_only=True)
    recovery_period_name = serializers.CharField(source='recovery_start_period.period_name', read_only=True)
    employee_details = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_mark_as_paid = serializers.SerializerMethodField()
    disbursed_total = serializers.SerializerMethodField()
    outstanding_to_disburse = serializers.SerializerMethodField()
    conversion = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    updated_by_info = serializers.SerializerMethodField()
    emergency_source = serializers.SerializerMethodField()
    # ``[{loan, amount}]``: loan installments HR skips (0) or reduces for the recovery
    # period. Written only from Salary Advance Management (``allow_loan_adjustments`` in
    # the context); read back as the saved rows. See loan_adjustments.py.
    loan_adjustments = serializers.ListField(child=serializers.DictField(), write_only=True,
                                             required=False)
    # ``[{run, key, source}]``: arrears HR leaves out of this advance's limit check, stored
    # in ``skipped_outstandings``. Payroll is unaffected. See outstanding_skips.py.
    outstanding_skips = serializers.ListField(child=serializers.DictField(), write_only=True,
                                              required=False)

    class Meta:
        model = SalaryAdvance
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'advance_amount', 'advance_date', 'recovery_start_period', 'recovery_period_name',
            'recovery_installments', 'installment_amount', 'total_recovered',
            'remaining_balance', 'status', 'approved_by', 'approved_by_name',
            'approved_at', 'reason', 'purpose', 'purpose_display', 'remarks', 'created_at', 'updated_at',
            'employee_details','can_submit','can_edit','can_delete','can_mark_as_paid',
            'signatory_details','signatory_history','created_by_info','updated_by_info',
            'emergency_source', 'loan_adjustments', 'outstanding_skips',
            'disbursed_total', 'outstanding_to_disburse', 'conversion',
            'converted_amount', 'converted_at',
        ]
        # Status, approver, recovery and conversion are set by the signatory callback, the
        # disbursement and payroll. Writable, they let a request approve itself.
        read_only_fields = [
            'installment_amount', 'remaining_balance', 'approved_at', 'created_at', 'updated_at',
            'status', 'approved_by', 'total_recovered', 'converted_amount', 'converted_at',
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['remaining_balance'] = advance_display_balance(instance)
        data['loan_adjustments'] = [
            {
                'loan': row.loan_id,
                'loan_name': row.loan.loan_type.loan_name,
                'scheduled_amount': row.scheduled_amount,
                'amount': row.amount,
            }
            for row in instance.loan_adjustments.select_related('loan__loan_type').order_by('loan_id')
        ] if instance.pk else []
        data['outstanding_skips'] = instance.skipped_outstandings or []
        return data

    def create(self, validated_data):
        adjustments = validated_data.pop('loan_adjustments', None)
        instance = super().create(validated_data)
        self._save_loan_adjustments(instance, adjustments)
        return instance

    def update(self, instance, validated_data):
        adjustments = validated_data.pop('loan_adjustments', None)
        instance = super().update(instance, validated_data)
        self._save_loan_adjustments(instance, adjustments)
        return instance

    def _save_loan_adjustments(self, instance, adjustments):
        """Omitted leaves what is saved alone; a list (even empty) replaces it."""
        if adjustments is None:
            return
        from .utils.utils_salary_advance import loan_adjustments as module

        request = self.context.get('request')
        user_employee = None
        if request is not None and getattr(request, 'user', None) is not None:
            user_employee = EmployeeBasicInformation.objects.filter(
                employee_id=request.user.username).first()
        module.save(instance, adjustments, user_employee=user_employee)

    def get_emergency_source(self, obj):
        """The emergency record this advance was raised to resolve, if any."""
        try:
            source = obj.emergency_source
        except ObjectDoesNotExist:
            return None
        return {
            'id': source.pk,
            'amount': source.amount,
            'pay_period_name': source.pay_period.period_name,
            'status': source.status,
            'status_display': source.get_status_display(),
            'created_at': source.created_at,
        }

    def get_updated_by_info(self,obj):
        return actor_info(obj, 'updated_by')

    def get_created_by_info(self,obj):
        return actor_info(obj, 'created_by')

    def get_can_submit(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_can_edit(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_can_delete(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_can_mark_as_paid(self,obj):
        if obj.status not in ('APPROVED', 'PARTIALLY_DISBURSED'):
            return False
        # Its period's payroll is approved: it is converted to a salary payment, not
        # disbursed (see ``conversion``).
        from .utils.utils_salary_advance.utils_advance_conversion import approved_run_reason
        return approved_run_reason(obj) is None

    def get_disbursed_total(self, obj):
        return advance_disbursed_total(obj)

    def get_outstanding_to_disburse(self, obj):
        return obj.advance_amount - advance_disbursed_total(obj)

    def get_conversion(self, obj):
        """Whether the advance must be converted to a salary payment (its period's payroll
        is approved) and what that would pay. ``None`` unless it is still to be paid out."""
        from .utils.utils_salary_advance.utils_advance_conversion import (
            CONVERTIBLE_STATUSES, conversion_state,
        )
        if obj.status not in CONVERTIBLE_STATUSES:
            return None
        state = conversion_state(obj)
        return {**state, 'amount': str(state['amount']), 'outstanding': str(state['outstanding']),
                'undisbursed': str(state['undisbursed'])}

    def get_employee_full_name(self, obj):
        """Get employee's full name"""
        if obj.employee:
            return obj.employee.employee_full_name()

    def validate_advance_amount(self, value):
        """Validate advance amount is positive"""
        if value <= 0:
            raise serializers.ValidationError("Advance amount must be greater than zero.")
        return value

    def validate_recovery_installments(self, value):
        """A salary advance is repaid in full from one pay period's salary.

        Instalment advances created before this rule keep recovering as they were; only a
        write sets the count, and a write may only set it to one.
        """
        if value != 1:
            raise serializers.ValidationError(
                "Salary advances are repaid in full from a single pay period's salary."
            )
        return value

    def validate_advance_date(self, value):
        """Validate advance date is not in the future"""
        if value > timezone.localdate():
            raise serializers.ValidationError("Advance date cannot be in the future.")
        return value

    def validate_recovery_start_period(self, value):
        """Validate recovery start period"""
        if not value:
            raise serializers.ValidationError("Recovery start period is required.")

        # Check if the pay period is not closed/finalized
        if value.status in ['CLOSED', 'FINALIZED']:
            raise serializers.ValidationError("Cannot set recovery for a closed or finalized pay period.")

        from .models import PayrollRun

        # The employee's payroll for this period is already approved (not yet
        # paid): salary is computed, so the route is an early payout, not an
        # advance. Checked first so the error names the right alternative.
        employee_id = self.initial_data.get('employee') if hasattr(self, 'initial_data') else None
        if not employee_id and self.instance is not None:
            employee_id = self.instance.employee.employee_id
        if employee_id and PayrollRun.objects.filter(
            pay_period=value,
            status='APPROVED',
            payroll_records__employee__employee_id=employee_id,
            payroll_records__is_paid=False,
        ).exists():
            raise serializers.ValidationError(
                f"The payroll for {value.period_name} is already approved. "
                "A salary advance cannot be raised against it — request an early payout instead."
            )

        # Recovery can only start after the employee's *own* latest approved/paid
        # payroll. Runs are cut per location, so another site's paid run for the
        # same period says nothing about this employee's salary for it.
        from .utils.utils_salary_advance.utils_advance_recovery_period import (
            company_recovery_cutoff, is_valid_recovery_start,
        )
        employee = (EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
                    if employee_id else None)
        if employee is not None:
            if not is_valid_recovery_start(value, employee):
                raise serializers.ValidationError(
                    f"Recovery cannot start in {value.period_name} for this employee: their "
                    "payroll for it is already processed, or the period has ended without a "
                    "pending payroll run that would recover it. Choose a later period."
                )
        else:
            cutoff = company_recovery_cutoff(value.company_id)
            if cutoff and value.start_date <= cutoff:
                raise serializers.ValidationError(
                    "Recovery start period must be after the latest approved payroll run's pay period."
                )

        return value
    
    def validate(self, data):
        self._validate_same_period(data)

        # Every write leaves a single-period advance, including an edit of a draft that
        # was raised with instalments before the rule existed.
        data['recovery_installments'] = 1
        self._validate_loan_adjustments(data)
        self._validate_outstanding_skips(data)
        self._validate_headroom(data)
        return data

    def _validate_same_period(self, data):
        """One not-yet-disbursed request per employee per pay period.

        Several concurrent advances are allowed - payroll recovers them oldest-first - but
        only one per period that has not been paid out. See utils_advance_same_period.
        """
        from .utils.utils_salary_advance.utils_advance_same_period import same_period_conflict

        instance = self.instance
        period = data.get('recovery_start_period')
        if instance is not None and (period is None or period == instance.recovery_start_period):
            return  # an edit that keeps its period cannot create a second claim on it
        employee = data.get('employee') or getattr(instance, 'employee', None)
        record = self.context.get('emergency_record')
        message = same_period_conflict(
            employee, period, exclude_advance_pk=getattr(instance, 'pk', None),
            exclude_record_pk=getattr(record, 'pk', None))
        if message:
            raise serializers.ValidationError({'recovery_start_period': message})

    def _validate_loan_adjustments(self, data):
        """HR only, and only the employee's loans still being repaid. Becomes
        ``{loan_pk: amount}`` in ``data``."""
        if 'loan_adjustments' not in data:
            return
        if not self.context.get('allow_loan_adjustments'):
            raise serializers.ValidationError(
                {'loan_adjustments': 'Loan adjustments can only be set by HR.'})
        from .utils.utils_salary_advance import loan_adjustments as module

        instance = self.instance
        if instance is not None and instance.status not in module.EDITABLE_STATUSES:
            raise serializers.ValidationError(
                {'loan_adjustments': 'Loan adjustments cannot change once an advance is approved.'})
        employee = data.get('employee') or getattr(instance, 'employee', None)
        data['loan_adjustments'] = module.validate(employee, module.parse(data['loan_adjustments']))

    def _validate_outstanding_skips(self, data):
        """HR only, and only while the advance is editable. Moves the list to the model
        field ``skipped_outstandings``."""
        if 'outstanding_skips' not in data:
            return
        if not self.context.get('allow_loan_adjustments'):
            raise serializers.ValidationError(
                {'outstanding_skips': 'Outstanding deductions can only be skipped by HR.'})
        from .utils.utils_salary_advance import loan_adjustments, outstanding_skips as module

        instance = self.instance
        if instance is not None and instance.status not in loan_adjustments.EDITABLE_STATUSES:
            raise serializers.ValidationError(
                {'outstanding_skips': 'Outstanding skips cannot change once an advance is approved.'})
        employee = data.get('employee') or getattr(instance, 'employee', None)
        period = data.get('recovery_start_period') or getattr(instance, 'recovery_start_period', None)
        data['skipped_outstandings'] = module.to_saved(
            module.validate(employee, period, module.parse(data.pop('outstanding_skips'))))

    def _validate_headroom(self, data):
        """Basic-salary and projected-net-pay caps. See utils_advance_headroom."""
        from .utils.utils_salary_advance.outstanding_skips import from_saved
        from .utils.utils_salary_advance.utils_advance_headroom import AdvanceHeadroom

        instance = self.instance
        employee = data.get('employee') or getattr(instance, 'employee', None)
        period = data.get('recovery_start_period') or getattr(instance, 'recovery_start_period', None)
        amount = data.get('advance_amount', getattr(instance, 'advance_amount', None))
        if employee is None or period is None or amount is None:
            return  # required-field errors are reported by the fields themselves
        if self.context.get('emergency_over_cap'):
            # An emergency record whose amount was confirmed above the predicted maximum:
            # payroll recovers it and carries forward what does not fit (see
            # utils_emergency_advance_payout.rules).
            return

        evaluation = AdvanceHeadroom(
            employee, period, exclude_pk=getattr(instance, 'pk', None),
            # Omitted: as saved on the advance being edited (none for a new one).
            loan_adjustments=data.get('loan_adjustments'),
            outstanding_skips=(from_saved(data['skipped_outstandings'])
                               if 'skipped_outstandings' in data else None),
        ).evaluate()
        if evaluation['headroom'] is None:
            raise serializers.ValidationError({
                'recovery_start_period': evaluation.get('reason')
                or f'An advance cannot be raised against {period.period_name}.',
            })
        refusal = AdvanceHeadroom.refusal_message(evaluation, amount)
        if refusal:
            raise serializers.ValidationError({'advance_amount': refusal})

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return employee_details(employee)
        return {}

    def to_internal_value(self, data):
        if self.instance is not None:
            # An edit keeps its owner. Falling through would put the signed-in user, HR
            # included, in place of the employee.
            return super().to_internal_value(data)
        request = self.context.get('request')
        # The serializer's own data first: an advance raised from an emergency record is
        # built server-side, and the request body there names no employee.
        employee_ref = data.get('employee') or request.data.get('employee')
        if not employee_ref:
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_ref)
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)

    # signatory_details / signatory_history come from SignatoryBridgeMixin. They
    # carry the live per-employee can_approve/can_reject/can_override_* flags and
    # current layer state straight from the ERP signatory engine (the source of
    # truth — see signatory_bridge). Unlike get_approvals() above (the local
    # mirror, kept for the existing UI), they reflect ERP's actual
    # decision-making state.


class SalaryAdvanceListSerializer(serializers.ModelSerializer):
    """Simplified serializer for list views"""

    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField(read_only=True)
    recovery_period_name = serializers.CharField(source='recovery_start_period.period_name', read_only=True)
    can_delete = serializers.SerializerMethodField()
    disbursed_total = serializers.SerializerMethodField()
    outstanding_to_disburse = serializers.SerializerMethodField()
    conversion = serializers.SerializerMethodField()

    class Meta:
        model = SalaryAdvance
        fields = [
            'id', 'employee_id', 'employee_name', 'advance_amount','installment_amount',
            'advance_date', 'recovery_period_name', 'recovery_installments',
            'total_recovered', 'remaining_balance', 'status',
            'can_delete','created_at', 'disbursed_total', 'outstanding_to_disburse',
            'conversion',
        ]

    def get_can_delete(self,obj):
        if obj.status == 'DRAFT':
            return True
        return False

    def get_disbursed_total(self, obj):
        return advance_disbursed_total(obj)

    def get_outstanding_to_disburse(self, obj):
        return obj.advance_amount - advance_disbursed_total(obj)

    def get_conversion(self, obj):
        """Whether the advance must be converted to a salary payment (its period's payroll
        is approved) and what that would pay. ``None`` unless it is still to be paid out."""
        from .utils.utils_salary_advance.utils_advance_conversion import (
            CONVERTIBLE_STATUSES, conversion_state,
        )
        if obj.status not in CONVERTIBLE_STATUSES:
            return None
        state = conversion_state(obj)
        return {**state, 'amount': str(state['amount']), 'outstanding': str(state['outstanding']),
                'undisbursed': str(state['undisbursed'])}

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['remaining_balance'] = advance_display_balance(instance)
        return data

    def get_employee_name(self, obj):
        """Get employee's full name"""
        if obj.employee:
            return obj.employee.employee_full_name()

    def to_internal_value(self, data):
        request = self.context.get('request')
        # The serializer's own data first: an advance raised from an emergency record is
        # built server-side, and the request body there names no employee.
        employee_ref = data.get('employee') or request.data.get('employee')
        if not employee_ref:
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_ref)
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)

class SalaryAdvanceRecoverySerializer(serializers.ModelSerializer):
    """Serializer for salary advance recovery operations"""

    recovery_amount = serializers.DecimalField(max_digits=15, decimal_places=2, write_only=True)

    class Meta:
        model = SalaryAdvance
        fields = ['id', 'total_recovered', 'remaining_balance', 'status', 'recovery_amount', 'remarks']
        read_only_fields = ['id', 'remaining_balance', 'status']

    def validate_recovery_amount(self, value):
        """Validate recovery amount"""
        if value <= 0:
            raise serializers.ValidationError("Recovery amount must be greater than zero.")

        if self.instance:
            if value > self.instance.remaining_balance:
                raise serializers.ValidationError(
                    f"Recovery amount ({value}) cannot exceed remaining balance ({self.instance.remaining_balance})."
                )

        return value

    def update(self, instance, validated_data):
        """Custom update to handle recovery"""
        recovery_amount = validated_data.pop('recovery_amount', 0)

        if recovery_amount > 0:
            instance.total_recovered += recovery_amount
            instance.remaining_balance = instance.recoverable_base() - instance.total_recovered

            # Update status if fully recovered
            if instance.remaining_balance <= 0 and instance.status != 'PARTIALLY_DISBURSED':
                instance.status = 'RECOVERED'

        # Update other fields
        for key, value in validated_data.items():
            setattr(instance, key, value)

        instance.save()
        return instance


class PayrollRunSerializer(serializers.ModelSerializer):
    """Serializer for PayrollRun model"""

    company_name = serializers.CharField(source='company.name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    approved_by_name = serializers.SerializerMethodField()
    locations = serializers.SerializerMethodField()
    apply_rebate_for_employees = serializers.SerializerMethodField()
    skip_loan_for_employees = serializers.SerializerMethodField()
    can_recalculate = serializers.SerializerMethodField()
    can_view_payroll_records = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_calculate = serializers.SerializerMethodField()
    can_finalize = serializers.SerializerMethodField()
    can_mark_as_paid = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    updated_by_info = serializers.SerializerMethodField()
    total_employees = serializers.SerializerMethodField()
    total_paid = serializers.SerializerMethodField()
    total_unpaid = serializers.SerializerMethodField()
    insights = serializers.SerializerMethodField()
    

    class Meta:
        model = PayrollRun
        fields = [
            'id', 'company', 'company_name', 'locations','location','employees',
            'pay_period', 'fiscal_start_year','fiscal_end_year','pay_period_name', 'run_name', 'total_employees', 
            'total_gross_pay', 'total_earned_gross', 'total_deductions', 'total_net_pay', 'status', 
            'calculation_started_at', 'calculation_completed_at', 'approved_at', 
            'include_overtime','include_bonuses','include_loans','include_advances',
            'override_rebate_requirement','apply_rebate_for_employees','skip_loan_for_employee','skip_loan_for_employees',
            'finalized_at', 'approved_by', 'approved_by_name', 'notes',
            'can_edit','can_delete','can_recalculate',
            'can_calculate','can_finalize','can_mark_as_paid',
            'can_view_payroll_records',
            'signatory_details','signatory_history',
            'created_at', 'updated_at','created_by_info',
            'updated_by_info',
            'total_paid','total_unpaid','insights'

        ]
        read_only_fields = [
            'id'
        ]

    def get_total_paid(self,obj):
        # Counts stay "paid in full"; the amount is everything actually paid out, part
        # payments included. For a run paid only in full the two readings are identical.
        from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
            paid_to_date_expr,
        )

        records = PayrollRecord.objects.filter(payroll_run=obj)
        return {
            'total_paid_count': records.filter(is_paid=True).count(),
            'total_paid_amount': records.aggregate(
                total=Sum(paid_to_date_expr())
            )['total'] or 0,
            'partially_paid_count': records.filter(
                is_paid=False, amount_paid__gt=0).count(),
        }

    def get_insights(self, obj):
        # Charts on the run page. A draft has no records to chart.
        if obj.status == 'DRAFT':
            return None
        from service_payroll.utils.utils_payroll.run_insights import run_insights
        return run_insights(obj)

    def get_total_unpaid(self,obj):
        from service_payroll.models import PayrollRecordHold

        unpaid_records = PayrollRecord.objects.filter(
            payroll_run=obj,
            is_paid=False
        )
        totals = unpaid_records.aggregate(
            net=Sum('net_salary'), paid=Sum('amount_paid'))
        held_ids = PayrollRecordHold.objects.filter(
            payroll_run=obj, status=PayrollRecordHold.STATUS_ACTIVE,
        ).values_list('employee_id', flat=True)
        held = unpaid_records.filter(employee_id__in=held_ids).aggregate(
            count=Count('pk'), net=Sum('net_salary'), paid=Sum('amount_paid'))
        return {
            'total_unpaid_count': unpaid_records.count(),
            # What is still owed: net salary less any part already paid.
            'total_unpaid_amount': (totals['net'] or 0) - (totals['paid'] or 0),
            'held_count': held['count'] or 0,
            'held_amount': (held['net'] or 0) - (held['paid'] or 0),
        }

    def get_total_employees(self,obj):
        return obj.employees.count()

    def get_can_view_payroll_records(self,obj):
        if obj.status !='DRAFT':
            return True
        return False

    def get_locations(self, obj):
        if obj.location:
            return [
                {
                    "id": location.id,
                    "name": location.name,
                    "short_name": location.short_name,
                }
                for location in obj.location.all()
            ]
        return []

    def get_updated_by_info(self,obj):
        return actor_info(obj, 'updated_by')

    def get_created_by_info(self,obj):
        return actor_info(obj, 'created_by')

    def get_can_recalculate(self,obj):
        if obj.status in ['CALCULATED']:
            return True
        return False

    def get_can_delete(self,obj):
        if obj.status in ['DRAFT']:
            return True
        return False

    def get_can_edit(self,obj):
        if obj.status in ['DRAFT', 'CALCULATED']:
            return True
        return False

    def get_can_calculate(self,obj):
        if obj.status in ['DRAFT']:
            return True
        return False

    def get_can_finalize(self,obj):
        if obj.status == 'CALCULATED':
            return True
        return False

    def get_can_mark_as_paid(self,obj):
        if obj.status == 'APPROVED':
            return True
        return False
    
    def get_skip_loan_for_employees(self,obj):
        if obj and obj.skip_loan_for_employees:
            return [
                {"employee_id": emp.employee_id, "name": emp.employee_full_name()}  
                for emp in obj.skip_loan_for_employees.all()
            ]

    def get_apply_rebate_for_employees(self,obj):
        if obj and obj.apply_rebate_for_employees:
            return [
                {"employee_id": emp.employee_id, "name": emp.employee_full_name()}  
                for emp in obj.apply_rebate_for_employees.all()
            ]


    def get_approved_by_name(self, obj):
        if obj.approved_by:
            return f"{obj.approved_by.employee_first_name} {obj.approved_by.employee_last_name}"
        return None

    def validate(self, data):
        company = data.get('company')
        pay_period = data.get('pay_period')
        locations = data.get('location', [])

        # Validate pay period status
        if pay_period and pay_period.status not in ['OPEN', 'PROCESSING']:
            raise serializers.ValidationError(
                "Cannot create payroll run for closed or finalized pay period."
            )

        # Validate that locations belong to the company
        if company and locations:
            invalid_locations = []
            for location in locations:
                if location.company != company:
                    invalid_locations.append(location.name)
            
            if invalid_locations:
                raise serializers.ValidationError(
                    f"Locations {', '.join(invalid_locations)} do not belong to the selected company."
                )

        return data

    def get_signatory_details(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        request = self.context.get('request')
        all_false = self.context.get('all_false',False)
        employee_id = request.user.username if request and request.user.is_authenticated else None
        try:
            return ERPSignatoryClient().get_signatory_details('payroll_run', obj.pk, employee_id, all_false)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-details failed for payroll_run %s: %s", obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-details for payroll_run %s", obj.pk)
            return None

    def get_signatory_history(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        try:
            return ERPSignatoryClient().get_signatory_history('payroll_run', obj.pk)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-history failed for payroll_run %s: %s", obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-history for payroll_run %s", obj.pk)
            return None


class PayrollLineItemSerializer(serializers.ModelSerializer):
    """Serializer for PayrollLineItem model"""

    allowance_type_name = serializers.CharField(source='allowance_type.allowance_name', read_only=True)
    deduction_type_name = serializers.CharField(source='deduction_type.deduction_name', read_only=True)

    class Meta:
        model = PayrollLineItem
        fields = [
            'id', 'payroll_record', 'line_item_type', 'description', 'amount',
            'allowance_type', 'allowance_type_name', 'deduction_type','explanation','formula',
            'deduction_type_name', 'overtime_record', 'bonus_record',
            'loan', 'advance', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, data):
        line_item_type = data.get('line_item_type')

        # Validate related objects based on line item type
        if line_item_type == 'ALLOWANCE' and not data.get('allowance_type'):
            raise serializers.ValidationError(
                "allowance_type is required for ALLOWANCE line items."
            )

        if line_item_type == 'DEDUCTION' and not data.get('deduction_type'):
            raise serializers.ValidationError(
                "deduction_type is required for DEDUCTION line items."
            )

        if line_item_type == 'OVERTIME' and not data.get('overtime_record'):
            raise serializers.ValidationError(
                "overtime_record is required for OVERTIME line items."
            )

        if line_item_type == 'BONUS' and not data.get('bonus_record'):
            raise serializers.ValidationError(
                "bonus_record is required for BONUS line items."
            )

        if line_item_type == 'LOAN' and not data.get('loan'):
            raise serializers.ValidationError(
                "loan is required for LOAN line items."
            )

        if line_item_type == 'ADVANCE' and not data.get('advance'):
            raise serializers.ValidationError(
                "advance is required for ADVANCE line items."
            )

        return data

class OutstandingDeductionsSerializer(serializers.ModelSerializer):

    employee_name = serializers.SerializerMethodField()
    # Snapshotted on the record when it was calculated, like the payroll location below -
    # not where the employee works today.
    employee_working_location = serializers.SerializerMethodField()
    payroll_run = serializers.SerializerMethodField()

    class Meta:
        model = OutstandingDeductions
        fields = [
            'employee_name','employee_working_location',
            'payroll_run','payroll_record','total_outstanding',
            'outstanding','payment_history'
        ]
        read_only_fields = [
            'id','created_at','updated_at'
        ]

    def get_employee_name(self, obj):
        return f"{obj.employee.employee_full_name()}"
    
    def get_employee_working_location(self, obj):
        from service_payroll.utils.utils_payroll.payroll_location import record_working_location_label
        if obj.payroll_record_id:
            return record_working_location_label(obj.payroll_record)
        location = obj.employee.employee_working_location
        return str(location) if location else ''
    
    def get_payroll_run(self,obj):
        if obj.payroll_run:
            return obj.payroll_run.pay_period.period_name
        else:
            return None

    
class PayrollRecordSerializer(serializers.ModelSerializer):
    """Serializer for PayrollRecord model"""

    employee_name = serializers.SerializerMethodField()
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    # Snapshotted on the record when it was calculated, like the payroll location below -
    # not where the employee works today.
    employee_working_location = serializers.SerializerMethodField()
    # The location the employee was paid against (salary, else working) when this record was
    # calculated. Every location filter and grouping on the record sheet reads these, never
    # the working location. Read from the record's snapshot, not the employee: changing the
    # employee's salary location must not rewrite runs already calculated.
    employee_payroll_location = serializers.SerializerMethodField()
    employee_payroll_location_id = serializers.SerializerMethodField()
    employee_location_short = serializers.SerializerMethodField()
    employee_designation = serializers.SerializerMethodField()
    employee_department = serializers.SerializerMethodField()
    employee_joining_date = serializers.SerializerMethodField()
    line_items = serializers.SerializerMethodField()
    outstanding_items = serializers.SerializerMethodField()
    overtime_hours = serializers.SerializerMethodField()
    leave = serializers.SerializerMethodField()
    benefits = serializers.SerializerMethodField()
    total_income = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()
    total_holidays = serializers.SerializerMethodField()
    deduction_order = serializers.SerializerMethodField()
    # The Carried columns of the sheet: what this record collected from earlier payrolls'
    # arrears, per deduction family (TAX, MESS, LOAN, ADVANCE, ...).
    carried_by_family = serializers.SerializerMethodField()
    # What was owed coming in, per family - the input the sheet's live recalculation needs
    # to replay the deduction waterfall the server runs on save.
    arrears_owed_by_family = serializers.SerializerMethodField()
    deduction_policy_version = serializers.IntegerField(
        source='payroll_run.deduction_policy_version', read_only=True)
    # Partial disbursement: what is still owed, and how far payment has got.
    outstanding_amount = serializers.DecimalField(
        source='outstanding', max_digits=15, decimal_places=2, read_only=True)
    payment_status = serializers.CharField(read_only=True)

    class Meta:
        model = PayrollRecord
        fields = [
            'id', 'payroll_run', 'employee', 'employee_name', 'employee_id_display',
            'employee_working_location','employee_payroll_location','employee_payroll_location_id','employee_location_short','employee_department','employee_designation','employee_joining_date','total_days_in_the_month',
            'allowances','overtime','overtime_hours','bonuses','base_salary','days_worked','days_present','days_absent',
            'days_late','days_half_day','days_on_leave','days_unrecorded','weekly_holidays','special_holidays','total_holidays','unpaid_days',
            'leave','total_allowances','benefits','gross_salary','earned_base_salary','earned_gross','attendance_deductions','total_income',
            'salary_basis','per_day_rate','attendance_pay_rates','unpaid_attendance',
            'advance_deductions','loan_deductions','tax_deductions','regular_deductions','outstanding_deductions',
            'total','net_salary','outstanding_deductions_for_current_month','arrears_owed_at_period_start','remarks','total_deductions','total_working_days','remaining_amount_after_company_tax_policy',
            'outstanding_items','original_regular_deductions','original_loan_deductions','original_advance_deductions','original_attendance_deductions',
            'original_tax_deductions','original_outstanding_deductions_for_current_month',
            'is_paid','payment_date', 'amount_paid', 'outstanding_amount', 'payment_status',
            'line_items', 'deduction_order', 'carried_by_family', 'arrears_owed_by_family',
            'deduction_policy_version', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            # `arrears_owed_at_period_start` is derived, and `update` below blind-setattrs
            # whatever reaches validated_data. A client echoing the row back — which the
            # record sheet does on every save — would otherwise overwrite the snapshot with
            # whatever it last rendered.
            'id', 'created_at', 'updated_at', 'deduction_order',
            'arrears_owed_at_period_start',
            # Written only by disbursement, for the same reason.
            'amount_paid',
            # Priced by the calculation (earned pay), never taken from a client.
            'salary_basis', 'per_day_rate', 'attendance_pay_rates', 'unpaid_attendance',
        ]
    def get_employee_payroll_location(self, obj):
        from service_payroll.utils.utils_payroll.payroll_location import record_location_name
        return record_location_name(obj)

    def get_employee_payroll_location_id(self, obj):
        return obj.payroll_location_id

    def get_employee_location_short(self, obj):
        """The short name of the location this record was *paid* against.

        Payroll resolves an employee's location as ``employee_salary_location`` falling
        back to ``employee_working_location`` — that is the rule every eligibility filter
        uses to decide which run an employee belongs to — and freezes the result onto the
        record when it is calculated. Reporting the working location here instead would put
        someone in a column that contradicts the run they are in.
        """
        from service_payroll.utils.utils_payroll.payroll_location import record_location_short_name
        return record_location_short_name(obj)

    # Department and designation as of the calculation, for the same reason as the location.
    def get_employee_department(self,obj):
        from service_payroll.utils.utils_payroll.payroll_location import record_department_name
        return record_department_name(obj)

    def get_employee_designation(self,obj):
        from service_payroll.utils.utils_payroll.payroll_location import record_designation_title
        return record_designation_title(obj)
        
    def get_employee_joining_date(self,obj):
        if obj:
            return obj.employee.employee_joining_date
    
    def get_total_holidays(self,obj):
        return obj.weekly_holidays + obj.special_holidays

    def get_total_income(self,obj):
        if obj:
            total_attendance_deduction = Decimal('0.00')
            attendance_deductions = obj.attendance_deductions
            for _,v in attendance_deductions.items():
                total_attendance_deduction += Decimal(v)
            return obj.gross_salary - total_attendance_deduction
        
    def get_total(self,obj):
        """Deductions taken *after* total income — deliberately excluding attendance.

        This is not the same number as ``total_deductions``, and it must not be. The record
        sheet nets attendance deductions off the gross to reach ``total_income`` (see
        ``get_total_income``), so counting them again here would deduct them twice. The model's
        ``calculate_total_deductions`` does include attendance, because it works from the gross.

        Anything reconciling the two — the sheet's summary especially — has to keep the
        distinction: ``total_income - total == net_salary``, while
        ``gross_salary - total_deductions == net_salary``.
        """
        #due to circular import issue, need to import here
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollRunExportUtils
        return PayrollRunExportUtils.generate_total(obj.advance_deductions) + PayrollRunExportUtils.generate_total(obj.loan_deductions) + PayrollRunExportUtils.generate_total(obj.tax_deductions) + PayrollRunExportUtils.generate_total(obj.regular_deductions) + PayrollRunExportUtils.generate_total(obj.outstanding_deductions)

    def get_deduction_order(self, obj):
        """The order this record's deductions were actually applied in.

        Postgres stores the deduction JSON as ``jsonb``, which does not preserve key order, so
        the sheet and the reports cannot recover the sequence from the values alone. This
        rebuilds it from the line items, which do preserve it. See
        ``service_payroll.utils.utils_payroll.deductions.ordering``.
        """
        from service_payroll.utils.utils_payroll.deductions import ordering

        cached = self.context.get('deduction_order')
        if cached is not None:
            return cached
        return ordering.record_deduction_order(obj)
    
    def _family_classifier(self, obj):
        from service_payroll.utils.utils_payroll.calculation import families

        cache = self.context.setdefault('_family_classifiers', {}) if isinstance(self.context, dict) else {}
        company_id = obj.payroll_run.company_id
        if company_id not in cache:
            cache[company_id] = families.Classifier(company=obj.payroll_run.company)
        return cache[company_id]

    def get_carried_by_family(self, obj):
        from service_payroll.utils.utils_payroll.calculation import families

        return families.carried_by_family(obj, list(obj.line_items.all()),
                                          self._family_classifier(obj))

    def get_arrears_owed_by_family(self, obj):
        """``{family: {key: amount}}`` owed at the start of the period."""
        classifier = self._family_classifier(obj)
        owed = {}
        for key, amount in (obj.arrears_owed_at_period_start or {}).items():
            family = classifier.for_arrears_key(key)
            owed.setdefault(family, {})[key] = amount
        return owed

    def get_leave(self,obj):
        """The leave breakdown as it was frozen onto the record.

        Never recomputed here. The breakdown has to sum to the record's own
        ``days_on_leave`` - that is the identity the record sheet validates a row against -
        and only ``_calculate_working_data`` knows which dates produced that count. A
        fallback that recomputed from today's leave requests would answer for a different
        set of days than the record was calculated from, and put the sheet back into the
        mismatch this replaced. Records predating the field are repaired by
        ``repair_payroll_day_reconciliation``.
        """
        if not obj:
            return {}
        return obj.leave_breakdown or {}
    
    def get_benefits(self,obj):
        return obj.total_allowances
        
    def get_line_items(self, obj):
        # `id` breaks the tie: every line item of a record is written by one bulk_create, so
        # they share a created_at to the microsecond and ordering by it alone returned them
        # in a different order on each request. `id` is the order the engine emitted them.
        # A caller that prefetched them (the records sheet) ordered them the same way;
        # `.order_by()` here would bypass that cache and query again.
        if 'line_items' in getattr(obj, '_prefetched_objects_cache', {}):
            items = obj.line_items.all()
        else:
            items = obj.line_items.all().order_by('created_at', 'id')  # ascending
        return PayrollLineItemSerializer(items, many=True).data
    
    def get_overtime_hours(self,obj):
        if obj.overtime_hours and obj.overtime_hours > 0:
            return obj.overtime_hours
        else:
            return 0
        
    def get_outstanding_items(self,obj):
        # Scope to this payroll record. Filtering by employee alone attached
        # every outstanding row the employee has ever had - including ones
        # raised in later pay periods - to every one of their past records.
        if 'outstandingdeductions_set' in getattr(obj, '_prefetched_objects_cache', {}):
            records = obj.outstandingdeductions_set.all()
        else:
            records = OutstandingDeductions.objects.filter(payroll_record=obj)
        serializer = OutstandingDeductionsSerializer(records,many=True)
        return serializer.data

    def get_employee_name(self, obj):
        return f"{obj.employee.employee_full_name()}"
    
    def get_employee_working_location(self, obj):
        from service_payroll.utils.utils_payroll.payroll_location import record_working_location_label
        return record_working_location_label(obj)

    def validate(self, data):
        payroll_run = data.get('payroll_run', getattr(self.instance, 'payroll_run', None))
        employee = data.get('employee', getattr(self.instance, 'employee', None))

        # Validate unique constraint
        if self.instance is None and payroll_run and employee:
            if PayrollRecord.objects.filter(payroll_run=payroll_run, employee=employee).exists():
                raise serializers.ValidationError(
                    "A payroll record already exists for this employee in this payroll run."
                )

        # Validate payroll run status
        if payroll_run and payroll_run.status in ['APPROVED','PAID', 'CANCELLED']:
            raise serializers.ValidationError(
                "Cannot modify payroll records for approved, paid, or cancelled payroll runs."
            )

        return data

    def update(self, instance, validated_data):
        """Custom update to handle calculated fields"""
        # Typed amounts to the whole taka, as on the sheet's own save path. Imported here
        # for the same circular-import reason as `get_total`.
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
        validated_data = PayrollUtils._round_record_input(validated_data)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        instance.save()
        return instance

class PayrollRecordDetailSerializer(PayrollRecordSerializer):
    """Detailed serializer for PayrollRecord with all related data"""

    payroll_run_details = PayrollRunSerializer(source='payroll_run', read_only=True)
    employee_details = serializers.SerializerMethodField()

    class Meta(PayrollRecordSerializer.Meta):
        fields = PayrollRecordSerializer.Meta.fields + ['payroll_run_details', 'employee_details']

    def get_employee_details(self, obj):
        return {
            'employee_id': obj.employee.employee_id,
            'full_name': f"{obj.employee.employee_first_name} {obj.employee.employee_last_name}",
            'company': obj.employee.employee_company.name if obj.employee.employee_company else None,
            'department': obj.department.name if obj.department else None,
            'designation': obj.designation.title if obj.designation else None,
        }


class PayrollPaymentCollectionListSerializer(serializers.ModelSerializer):
    """Compact row for the employee's list of payment collection requests."""

    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField(read_only=True)
    payroll_run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    pay_period_name = serializers.CharField(source='payroll_run.pay_period.period_name', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_export = serializers.SerializerMethodField()

    class Meta:
        model = PayrollPaymentCollection
        fields = [
            'id', 'employee_id', 'employee_name', 'payroll_run', 'payroll_run_name',
            'pay_period_name', 'amount', 'status', 'reason',
            'auto_closed_from', 'auto_closed_at', 'closed_by_emergency_record',
            'can_edit', 'can_delete', 'can_submit', 'can_export',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['auto_closed_from', 'auto_closed_at', 'closed_by_emergency_record']

    def get_employee_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_can_edit(self, obj):
        return obj.status == 'DRAFT'

    def get_can_delete(self, obj):
        return obj.status == 'DRAFT'

    def get_can_submit(self, obj):
        return obj.status == 'DRAFT'

    def get_can_export(self, obj):
        return True


class PayrollPaymentCollectionDetailSerializer(SignatoryBridgeMixin, serializers.ModelSerializer):
    """Full view of a payment collection request.

    Carries the complete payroll breakdown (allowances, deductions, taxes, net
    wage and outstanding balances) straight from the employee's PayrollRecord for
    the run, plus the live ERP signatory strip.
    """
    signatory_task_type = 'payroll_payment_collection'

    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField(read_only=True)
    employee_details = serializers.SerializerMethodField()
    payroll_run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    pay_period_name = serializers.CharField(source='payroll_run.pay_period.period_name', read_only=True)
    payroll_run_status = serializers.CharField(source='payroll_run.status', read_only=True)

    payroll_breakdown = serializers.SerializerMethodField()

    approved_by_name = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_export = serializers.SerializerMethodField()
    can_mark_as_paid = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    updated_by_info = serializers.SerializerMethodField()

    class Meta:
        model = PayrollPaymentCollection
        fields = [
            'id', 'employee', 'employee_id', 'employee_name', 'employee_details',
            'payroll_run', 'payroll_run_name', 'pay_period_name', 'payroll_run_status',
            'amount', 'reason', 'remarks', 'status',
            'auto_closed_from', 'auto_closed_at', 'closed_by_emergency_record',
            'payroll_breakdown',
            'approved_at', 'approved_by', 'approved_by_name',
            'can_edit', 'can_delete', 'can_submit', 'can_export', 'can_mark_as_paid',
            'signatory_details', 'signatory_history',
            'created_by_info', 'updated_by_info', 'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_employee_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_employee_details(self, obj):
        return employee_details(obj.employee) if obj.employee else {}

    def get_approved_by_name(self, obj):
        return obj.approved_by.employee_full_name() if obj.approved_by else None

    def get_can_edit(self, obj):
        return obj.status == 'DRAFT'

    def get_can_delete(self, obj):
        return obj.status == 'DRAFT'

    def get_can_submit(self, obj):
        return obj.status == 'DRAFT'

    def get_can_export(self, obj):
        # The application document may only be downloaded once the request is
        # fully approved through the ERP signatory chain.
        return True

    def get_can_mark_as_paid(self, obj):
        if obj.status == 'APPROVED':
            return True
        return False

    def get_created_by_info(self, obj):
        return actor_info(obj, 'created_by')

    def get_updated_by_info(self, obj):
        return actor_info(obj, 'updated_by')

    def get_payroll_breakdown(self, obj):
        return payroll_collection_breakdown(obj)


#: The benefit blobs on the record, in the order the pay slip reads them. These
#: are exactly the four fields ``PayrollRecord.calculate_total_allowances`` adds
#: up, so the rows always reconcile to ``total_allowances``.
_BENEFIT_GROUPS = (
    ('allowances', 'Allowance'),
    ('overtime', 'Overtime'),
    ('bonuses', 'Bonus'),
    ('remaining_amount_after_company_tax_policy', 'Company Tax Policy'),
)

#: Everything deducted *after* attendance, in the order the slip lists them.
#:
#: This is a reading order, not the collection order. The engine deducts in
#: :data:`..deductions.ordering.DEDUCTION_FAMILY_ORDER` — attendance, regular,
#: tax, loan, advance, arrears — and each row carries the ``sequence`` it was
#: actually collected at so the two never get confused.
_OTHER_DEDUCTION_GROUPS = (
    ('tax_deductions', 'Tax'),
    ('regular_deductions', 'Deduction'),
    ('loan_deductions', 'Loan'),
    ('advance_deductions', 'Advance'),
    ('outstanding_deductions', 'Arrears'),
)

_OUTSTANDING_NOTE = (
    'This period\'s salary could not cover these amounts, so they were not '
    'deducted above. The next payroll run collects them.'
)


def _decimal(value):
    try:
        return Decimal(str(value))
    except (ValueError, TypeError, ArithmeticError):
        return Decimal('0.00')


def _sum_amounts(mapping):
    return sum((_decimal(v) for v in (mapping or {}).values()), Decimal('0.00'))


def _total_of(rows):
    return sum((row['amount'] for row in rows), Decimal('0.00'))


def _amount_rows(mapping, ordered_keys=None, strip_prefix=None, group=None):
    """``{key: amount}`` as an ordered list of labelled rows.

    ``ordered_keys`` restores the sequence the engine actually deducted in — the
    JSON blobs come back from ``jsonb`` in an order that means nothing (see
    ``deductions/ordering.py``). ``strip_prefix`` removes the bookkeeping prefix
    a family stamps onto its keys (``Paid ``, ``Outstanding ``) so the client
    shows the deduction's own name.
    """
    from service_payroll.utils.utils_payroll.deductions import ordering

    mapping = mapping or {}
    keys = list(mapping.keys())
    if ordered_keys:
        keys = ordering.order_within_family(keys, ordered_keys)

    rows = []
    for key in keys:
        label = str(key)
        if strip_prefix and label.startswith(strip_prefix):
            label = label[len(strip_prefix):]
        row = {'key': str(key), 'label': label, 'amount': _decimal(mapping[key])}
        if group is not None:
            row['group'] = group
        rows.append(row)
    return rows


def _mark_shortfall(rows, shortfall):
    """Tag each deduction row with the part of it the salary could not cover.

    The waterfall writes a shortfall under ``Outstanding <description>``, where
    the description is the deduction's own name — the label, not the possibly
    prefixed storage key. A row with ``fully_deducted`` false is the one the
    salary ran out on.
    """
    from service_payroll.utils.utils_payroll.deductions import ordering

    for row in rows:
        unpaid = shortfall.get(
            ordering.CARRIED_FORWARD_PREFIX + row['label'], Decimal('0.00'))
        row['carried_forward'] = unpaid
        row['fully_deducted'] = unpaid <= Decimal('0.00')
    return rows


def _benefit_rows(record):
    rows = []
    for field, group in _BENEFIT_GROUPS:
        rows.extend(_amount_rows(getattr(record, field, None), group=group))
    return rows


def _other_deduction_rows(record, order, shortfall):
    """The post-attendance deductions, flat and in slip order.

    Each row keeps ``collection_sequence`` — its family's position in the
    engine's waterfall — so a client that wants to explain *why* a deduction went
    short can still order by the sequence the salary was actually spent in.
    """
    from service_payroll.utils.utils_payroll.deductions import ordering

    collection_order = {family: index + 1 for index, family
                        in enumerate(ordering.DEDUCTION_FAMILY_ORDER)}

    rows = []
    for family, group in _OTHER_DEDUCTION_GROUPS:
        # The arrears family stores what it *paid* as "Paid <description>".
        strip = 'Paid ' if family == ordering.OUTSTANDING_FAMILY else None
        family_rows = _amount_rows(getattr(record, family, None),
                                   ordered_keys=order.get(family),
                                   strip_prefix=strip, group=group)
        for row in family_rows:
            row['family'] = family
            row['collection_sequence'] = collection_order[family]
        rows.extend(_mark_shortfall(family_rows, shortfall))
    return rows


def payroll_collection_breakdown(collection):
    """The employee's pay slip for a payment collection request.

    Returns an ordered ``sections`` ladder meant to be rendered top to bottom —
    each section is one line of the arithmetic that turns a salary into a net
    wage, and every subtotal is the input to the section below it::

        1 Gross Salary          the contractual base
        2 Benefits              allowances, overtime, bonuses      → Total Allowance
        3 Gross Pay             = Gross Salary + Total Allowance
        4 Attendance Deduction  absence, late, half-day            → Total Attendance Deduction
        5 Total Income          = Gross Pay - Total Attendance Deduction
        6 Other Deductions      tax, deductions, loans, advances,
                                arrears from earlier payrolls      → Total Deduction
        7 Net Wage              = Total Income - Total Deduction
        8 Outstanding           what the salary could not cover, carried forward

    Section 8 is deliberately outside the ladder: it is *not* deducted here, it
    is what the next run collects. ``totals`` repeats each subtotal for callers
    that want one figure without walking the sections.

    Shared by :class:`PayrollPaymentCollectionDetailSerializer` and the
    application-document context builder so the printed letter and the API can
    never disagree about a figure. Returns ``None`` when the run has no record
    for the employee.
    """
    record = collection.payroll_record()
    if not record:
        return None
    return payroll_record_breakdown(record)


def payroll_record_breakdown(record, projected=False):
    """The ``sections`` ladder of :func:`payroll_collection_breakdown`, for any record.

    Also what the net pay projection renders its throwaway record with, so a forecast and
    a calculated payslip are laid out by the same code. ``projected`` drops the payment
    block, which a record that was never committed has nothing to say about.
    """
    from service_payroll.utils.utils_payroll.deductions import ordering

    order = ordering.record_deduction_order(record)
    shortfall = {
        str(key): _decimal(value)
        for key, value in (record.outstanding_deductions_for_current_month or {}).items()
    }

    gross_salary = _decimal(record.base_salary)
    # EARNED records pay rate x paid days. Their unpaid days are reported for information
    # and are not part of the ladder: Gross Pay is Earned Salary + Total Allowance.
    earned_basis = getattr(record, 'is_earned_basis', False)
    earned_salary = _decimal(record.earned_base_salary) if earned_basis else gross_salary
    unpaid = _amount_rows(record.unpaid_attendance) if earned_basis else []
    total_unpaid = _total_of(unpaid)

    benefits = _benefit_rows(record)
    total_allowance = _decimal(record.total_allowances)

    gross_pay = _decimal(record.gross_salary)

    attendance = _mark_shortfall(
        _amount_rows(record.attendance_deductions,
                     ordered_keys=order.get(ordering.ATTENDANCE_FAMILY),
                     group='Attendance'),
        shortfall)
    total_attendance = _total_of(attendance)

    total_income = gross_pay - total_attendance

    other = _other_deduction_rows(record, order, shortfall)
    total_other = _total_of(other)

    net_wage = total_income - total_other

    # Everything this period hands to the next one: its own shortfall plus whatever it was
    # owed coming in and could not clear. `shortfall` above stays on the raw field on
    # purpose - it marks *this month's* deduction rows as short, and an unpaid arrear from
    # an earlier period would wrongly flag a row that was in fact deducted in full.
    from service_payroll.utils.utils_payroll.calculation import outstanding as outstanding_recovery

    outstanding = _amount_rows(outstanding_recovery.carried_to_next_period(record),
                               strip_prefix=ordering.CARRIED_FORWARD_PREFIX)
    total_outstanding = _total_of(outstanding)

    # What was already owed when the period opened. Reported even when none of it could be
    # collected — which is the case it exists for, because nothing else on the payslip
    # mentions a debt the salary could not reach.
    arrears_owed = _amount_rows(record.arrears_owed_at_period_start,
                                strip_prefix=ordering.CARRIED_FORWARD_PREFIX)
    total_arrears_owed = _total_of(arrears_owed)

    sections = [
        {'sequence': 1, 'key': 'gross_salary', 'label': 'Gross Salary',
         'kind': 'amount', 'amount': gross_salary,
         'description': 'The employee\'s contractual base salary for the period.'},

        *([
            {'sequence': 1.1, 'key': 'earned_salary', 'label': 'Earned Salary',
             'kind': 'amount', 'amount': earned_salary,
             'formula': 'Daily Rate x Paid Days',
             'description': 'The salary the attendance earned: present, late, paid leave and '
                            'holidays at the daily rate, never more than the Gross Salary.'},
            {'sequence': 1.2, 'key': 'unpaid_attendance', 'label': 'Unpaid Days',
             'kind': 'lines', 'items': unpaid, 'informational': True,
             'total_label': 'Not Paid (for information)', 'total': total_unpaid,
             'description': 'Days not paid - absence and the like. Shown for information '
                            'only: they were never earned, so nothing is deducted.'},
        ] if earned_basis else []),

        {'sequence': 2, 'key': 'benefits', 'label': 'Benefits',
         'kind': 'lines', 'items': benefits,
         'total_label': 'Total Allowance', 'total': total_allowance,
         'description': 'Allowances, overtime and bonuses added to the base salary.'},

        {'sequence': 3, 'key': 'gross_pay', 'label': 'Gross Pay',
         'kind': 'amount', 'amount': gross_pay,
         'formula': ('Earned Salary + Total Allowance' if earned_basis
                     else 'Gross Salary + Total Allowance'),
         'description': 'Total earnings before anything is deducted.'},

        {'sequence': 4, 'key': 'attendance_deduction', 'label': 'Attendance Deduction',
         'kind': 'lines', 'items': attendance,
         'total_label': 'Total Attendance Deduction', 'total': total_attendance,
         'description': 'Absence, late and half-day deductions. These come off '
                        'the pay first.'},

        {'sequence': 5, 'key': 'total_income', 'label': 'Total Income',
         'kind': 'amount', 'amount': total_income,
         'formula': 'Gross Pay - Total Attendance Deduction',
         'description': 'What the employee earned once unworked time is removed.'},

        {'sequence': 6, 'key': 'arrears_owed', 'label': 'Outstanding Brought Forward',
         'kind': 'lines', 'items': arrears_owed,
         'total_label': 'Total Owed', 'total': total_arrears_owed,
         'description': 'Shortfalls from earlier periods that were still owed when this '
                        'one began. Whatever the salary could cover appears under Other '
                        'Deductions below; the rest stays owed.'},

        {'sequence': 7, 'key': 'other_deductions', 'label': 'Other Deductions',
         'kind': 'lines', 'items': other,
         'total_label': 'Total Deduction', 'total': total_other,
         'description': 'Tax, recurring deductions, loan instalments, advance '
                        'recovery, and arrears carried in from earlier payrolls.'},

        {'sequence': 8, 'key': 'net_wage', 'label': 'Net Wage',
         'kind': 'amount', 'amount': net_wage,
         'formula': 'Total Income - Total Deduction',
         'description': 'What the employee is actually paid for this period.'},

        # "Outstanding for This Month" said the opposite of what this is: the shortfall is
        # not owed during the month it arises, it is owed in the month after. What is owed
        # coming *in* is `arrears_owed_at_period_start`.
        {'sequence': 9, 'key': 'outstanding_this_month', 'label': 'Carried to Next Period',
         'kind': 'lines', 'items': outstanding,
         'total_label': 'Total Carried Forward', 'total': total_outstanding,
         'description': _OUTSTANDING_NOTE},
    ]

    return {
        'payroll_record_id': None if projected else record.id,
        'sections': sections,

        'totals': {
            'gross_salary': gross_salary,
            'salary_basis': record.salary_basis,
            'earned_salary': earned_salary,
            'total_unpaid_attendance': total_unpaid,
            'total_allowance': total_allowance,
            'gross_pay': gross_pay,
            'total_attendance_deduction': total_attendance,
            'total_income': total_income,
            'total_deduction': total_other,
            'net_wage': net_wage,
            'total_outstanding_this_month': total_outstanding,
            # What the record itself stores. Equal to `net_wage` on a record the
            # engine calculated; exposed separately so a hand-edited record that
            # no longer adds up is visible rather than silently reconciled.
            'recorded_total_deductions': _decimal(record.total_deductions),
            'recorded_net_salary': _decimal(record.net_salary),
        },

        'payment': None if projected else {
            'is_paid': record.is_paid,
            'payment_date': record.payment_date,
            'amount_paid': _decimal(record.amount_paid),
            'outstanding': _decimal(record.outstanding),
            'payment_status': record.payment_status,
        },
    }


def _employee_payroll_record_for_run(employee, payroll_run):
    return PayrollRecord.objects.filter(payroll_run=payroll_run, employee=employee).first()


class PayrollPaymentCollectionCreateSerializer(serializers.ModelSerializer):
    """Create a request in DRAFT. `amount`/`employee`/`status` are server-set."""

    class Meta:
        model = PayrollPaymentCollection
        fields = ['id', 'payroll_run', 'reason', 'remarks']

    def validate_payroll_run(self, value):
        if value.status != 'APPROVED':
            raise serializers.ValidationError(
                "Payment can only be collected against an approved payroll run."
            )
        return value

    def validate(self, data):
        request = self.context['request']
        # HR / admin flows inject the target employee via context; the
        # self-service flow falls back to the current user.
        employee = self.context.get('employee')
        if employee is None:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                raise serializers.ValidationError({'employee': 'No employee found for the current user.'})

        on_behalf = self.context.get('employee') is not None
        payroll_run = data['payroll_run']
        record = _employee_payroll_record_for_run(employee, payroll_run)
        if not record:
            raise serializers.ValidationError(
                "This employee does not have a payroll record in this payroll run."
                if on_behalf else
                "You do not have a payroll record in this payroll run."
            )
        if record.is_paid:
            raise serializers.ValidationError(
                "This payroll has already been paid; nothing to collect."
            )
        from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils
        if record.employee_id in PayrollHoldUtils.active_hold_employee_ids(payroll_run):
            raise serializers.ValidationError(
                "This salary is on hold, so it cannot be collected until HR releases it."
            )
        if PayrollPaymentCollection.objects.filter(
            payroll_run=payroll_run, employee=employee,
        ).exclude(status='REJECTED').exists():
            raise serializers.ValidationError(
                "A payment collection request already exists for this payroll run."
            )

        data['employee'] = employee
        # What is still owed — the whole net salary unless part of it was already paid.
        data['amount'] = record.outstanding
        data['status'] = 'DRAFT'
        return data


class PayrollPaymentCollectionUpdateSerializer(serializers.ModelSerializer):
    """Edit a DRAFT request. Only the free-text fields are editable; `amount` is
    always re-snapshotted from the payroll record on save."""

    class Meta:
        model = PayrollPaymentCollection
        fields = ['id', 'reason', 'remarks']

    def validate(self, data):
        if self.instance.status != 'DRAFT':
            raise serializers.ValidationError("Only draft requests can be updated.")
        record = self.instance.payroll_record()
        if record:
            data['amount'] = record.net_salary
        return data


class PayrollRunListSerializer(serializers.ModelSerializer):
    """Simple serializer for listing payroll runs"""

    company_name = serializers.CharField(source='company.name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    location_names = serializers.SerializerMethodField(read_only=True)
    location_count = serializers.SerializerMethodField(read_only=True)
    can_delete = serializers.SerializerMethodField()
    total_employees = serializers.SerializerMethodField()
    disbursement = serializers.SerializerMethodField()

    class Meta:
        model = PayrollRun
        fields = [
            'id','company_name', 'location_names',
            'location_count','fiscal_start_year','fiscal_end_year','pay_period_name', 'run_name',
            'status', 'status_display', 'total_employees', 'total_net_pay',
            'can_delete',
            'created_at',
            'disbursement',
        ]

    def get_disbursement(self, obj):
        """How far an approved or paid run's money has gone out, when the caller computed
        it (``context['progress']``, see ``PayrollUtils.fetch_all``); otherwise ``None``."""
        progress = (self.context or {}).get('progress', {}).get(obj.pk)
        if not progress:
            return None
        return {key: (str(value) if isinstance(value, Decimal) else value)
                for key, value in progress.items()}

    def get_total_employees(self,obj):
        return obj.employees.count()

    def get_can_delete(self,obj):
        if obj.status in ['DRAFT']:
            return True
        return False

    def get_location_names(self, obj):
        """Get comma-separated location names"""
        locations = obj.location.all()
        if locations.count() > 2:
            return f"{locations.first().name} +{locations.count()-1} more"
        return ", ".join([loc.name for loc in locations])

    def get_location_count(self, obj):
        """Get count of locations"""
        return obj.location.count()


class PayrollCalculationSerializer(serializers.Serializer):
    """Serializer for payroll calculation requests"""

    company_id = serializers.IntegerField()
    pay_period_id = serializers.IntegerField()
    employee_ids = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        help_text="Optional list of employee IDs to calculate. If not provided, all active employees will be calculated."
    )
    include_overtime = serializers.BooleanField(default=True)
    include_bonuses = serializers.BooleanField(default=True)
    include_loans = serializers.BooleanField(default=True)
    include_advances = serializers.BooleanField(default=True)

    def validate_company_id(self, value):
        try:
            Company.objects.get(pk=value)
        except Company.DoesNotExist:
            raise serializers.ValidationError("Invalid company ID.")
        return value

    def validate_pay_period_id(self, value):
        try:
            PayPeriod.objects.get(pk=value)
        except PayPeriod.DoesNotExist:
            raise serializers.ValidationError("Invalid pay period ID.")
        return value


class PayrollSummarySerializer(serializers.Serializer):
    """Serializer for payroll summary data.

    Fed by ``utils_payroll.summary.summarise``. The deduction figures are reported one
    family per field, in the order the waterfall applies them, so a summary reconciles
    against the record sheet's deduction columns rather than against one opaque total.
    """

    total_employees = serializers.IntegerField()
    total_gross_pay = serializers.DecimalField(max_digits=18, decimal_places=2)
    # Gross less the unearned attendance deductions - see ``PayrollRecord.earned_gross``.
    total_earned_gross = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_net_pay = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_allowances = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_overtime = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_bonuses = serializers.DecimalField(max_digits=18, decimal_places=2)

    # Deduction families, in DEDUCTION_FAMILY_ORDER.
    total_attendance_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_regular_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_tax_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_loan_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_advance_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_outstanding_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)


class PayrollApprovalSerializer(serializers.Serializer):
    """Serializer for payroll approval requests"""

    approved_by = serializers.CharField()
    approval_notes = serializers.CharField(required=False, allow_blank=True)

    # def validate_approved_by(self, value):
    #     try:
    #         EmployeeBasicInformation.objects.get(employee_id=value)
    #     except EmployeeBasicInformation.DoesNotExist:
    #         raise serializers.ValidationError("Invalid employee ID for approver.")
    #     return value


class PayrollStatusUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating payroll run status"""

    class Meta:
        model = PayrollRun
        fields = ['status', 'notes']

    def validate_status(self, value):
        if self.instance:
            current_status = self.instance.status

            # Define valid status transitions
            valid_transitions = {
                'DRAFT': ['PROCESSING', 'CANCELLED'],
                'PROCESSING': ['CALCULATED', 'CANCELLED'],
                'CALCULATED': ['APPROVED', 'DRAFT', 'CANCELLED'],
                'APPROVED': ['FINALIZED', 'CALCULATED', 'CANCELLED'],
                'FINALIZED': ['PAID', 'CANCELLED'],
                'PAID': [],  # Cannot change from paid
                'CANCELLED': ['DRAFT']  # Can restart from cancelled
            }

            if value not in valid_transitions.get(current_status, []):
                raise serializers.ValidationError(
                    f"Cannot change status from {current_status} to {value}"
                )

        return value


class BulkPayrollActionSerializer(serializers.Serializer):
    """Serializer for bulk payroll actions"""

    payroll_run_ids = serializers.ListField(child=serializers.IntegerField())
    action = serializers.ChoiceField(choices=[
        ('APPROVE', 'Approve'),
        ('FINALIZE', 'Finalize'),
        ('CANCEL', 'Cancel'),
        ('RECALCULATE', 'Recalculate')
    ])
    notes = serializers.CharField(required=False, allow_blank=True)
    approved_by = serializers.CharField(required=False)

    def validate_approved_by(self, value):
        if value:
            try:
                EmployeeBasicInformation.objects.get(employee_id=value)
            except EmployeeBasicInformation.DoesNotExist:
                raise serializers.ValidationError("Invalid employee ID for approver.")
        return value

    def validate(self, data):
        action = data.get('action')
        approved_by = data.get('approved_by')

        if action == 'APPROVE' and not approved_by:
            raise serializers.ValidationError(
                "approved_by is required for APPROVE action."
            )

        return data


class PayrollSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_count = serializers.SerializerMethodField()
    
    class Meta:
        model = PayrollSignatoryLayer
        fields = ['id', 'company', 'company_name', 'signatory_layer', 
                 'signatory', 'signatory_details', 'signatory_count', 
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_signatory_details(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None
            }
            for emp in obj.signatory.all()
        ]
    
    def get_signatory_count(self, obj):
        return obj.signatory.count()

class PayrollSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    payroll_run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    pay_period_name = serializers.CharField(source='payroll_run.pay_period.period_name', read_only=True)
    company_name = serializers.CharField(source='payroll_run.company.name', read_only=True)
    signatory_layer_number = serializers.IntegerField(source='signatory.signatory_layer', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    action_by = serializers.SerializerMethodField()
    
    class Meta:
        model = PayrollSignatoryApprovalLayer
        fields = ['id', 'payroll_run', 'payroll_run_name', 'pay_period_name', 
                 'company_name', 'signatory', 'signatory_layer_number', 
                 'signatory_details', 'status', 'status_display', 'comments','action_by',
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_signatory_details(self, obj):
        signatories = [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None
            }
            for emp in obj.signatory.signatory.all()
        ]
        return reversed(signatories)
    
    def get_action_by(self,obj):
        if obj.action_by:
            return f"{obj.action_by.employee_id} - {obj.action_by.employee_full_name()}"

class EmployeeTaxListSerializer(serializers.ModelSerializer):

    employee_name = serializers.SerializerMethodField()
    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = EmployeeTax
        fields = [
            'id', 'company', 'company_name', 'employee', 'employee_name', 
            'amount','created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_employee_name(self, obj):
        return obj.employee.employee_full_name()

class EmployeeTaxCreateUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = EmployeeTax
        fields = [
            'id', 'company', 'employee', 'amount'
        ]
        read_only_fields = ['id']

    def validate_amount(self, value):
        if value < 0:
            raise serializers.ValidationError("Tax amount cannot be negative.")
        return value

    def validate(self, data):
        company = data.get('company')
        employee = data.get('employee')

        if employee and company and employee.employee_company != company:
            raise serializers.ValidationError(
                "The selected employee does not belong to the specified company."
            )
        if EmployeeTax.objects.filter(company=company, employee=employee).exists():
            raise serializers.ValidationError(
                "A tax record for this employee already exists."
            )
        
        return data

#: Present on every settings payload; never part of the settings themselves.
_SETTINGS_WRAPPER_FIELDS = ['id', 'company', 'company_name', 'configured']
_SETTINGS_TIMESTAMPS = ['created_at', 'updated_at']


def _settings_fields(*names):
    """Wrapper fields, then this model's own settings, then the timestamps."""
    return _SETTINGS_WRAPPER_FIELDS + list(names) + _SETTINGS_TIMESTAMPS


class BaseModuleSettingsSerializer(serializers.ModelSerializer):
    """
    Shared shape for the one-row-per-company module settings models.

    ``configured`` lets the page distinguish "the company chose these values"
    from "nothing is saved and these are the model defaults" — the read
    endpoint returns the defaults either way, because every other reader of
    these settings already falls back to exactly them when the row is absent.

    The base contributes only the wrapper fields; each subclass names its own
    settings through :func:`_settings_fields`. It used to hardcode
    ``enforce_default_template`` here, which was fine while the only two models
    were field-for-field identical and wrong the moment a third one wasn't.
    """

    company_name = serializers.CharField(source='company.name', read_only=True)
    configured = serializers.SerializerMethodField()

    class Meta:
        fields = _SETTINGS_WRAPPER_FIELDS + _SETTINGS_TIMESTAMPS
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_configured(self, obj):
        return obj.pk is not None


class LoanSettingsSerializer(BaseModuleSettingsSerializer):
    # `enable_interest` is loan-only — the advance module has no interest.
    class Meta(BaseModuleSettingsSerializer.Meta):
        model = LoanSettings
        fields = _settings_fields(
            'enforce_default_template', 'enable_interest', 'settlement_interest_method')


class SalaryAdvanceSettingsSerializer(BaseModuleSettingsSerializer):
    class Meta(BaseModuleSettingsSerializer.Meta):
        model = SalaryAdvanceSettings
        fields = _settings_fields('enforce_default_template')


class PayrollPaymentCollectionSettingsSerializer(BaseModuleSettingsSerializer):
    class Meta(BaseModuleSettingsSerializer.Meta):
        model = PayrollPaymentCollectionSettings
        fields = _settings_fields('enforce_default_template')


class PayrollDisbursementSettingsSerializer(BaseModuleSettingsSerializer):
    """
    The defaults the disbursement modal opens on. See
    :class:`~service_payroll.models.PayrollDisbursementSettings`.
    """

    default_advice_template_name = serializers.CharField(
        source='default_advice_template.name', read_only=True, default='')

    class Meta(BaseModuleSettingsSerializer.Meta):
        model = PayrollDisbursementSettings
        fields = _settings_fields(
            'default_payment_method', 'default_erp_bank_account_id',
            'default_cash_account_id', 'allow_method_override',
            'bank_advice_follows_approval',
            'bank_advice_ref_pattern', 'bank_advice_serial',
            'default_advice_template', 'default_advice_template_name',
        )

    def validate_default_advice_template(self, value):
        """A pinned layout has to belong to the company that pinned it.

        The field is a plain FK, so nothing else stops one company's settings
        pointing at another's template — which would print its letters under a
        layout its own settings page cannot even list.
        """
        if value is None:
            return value
        company = (self.initial_data.get('company')
                   or getattr(self.instance, 'company_id', None))
        if company and str(value.company_id) != str(company):
            raise serializers.ValidationError(
                'That bank advice template belongs to another company.')
        return value

    def validate_bank_advice_ref_pattern(self, value):
        """
        Refuse a pattern that will explode at generation time.

        A reference pattern is entered once and used months later, by which point the
        person who typed ``{compnay_short}`` is not in the room. Formatting it here against
        the real placeholder set turns a runtime KeyError deep inside advice generation
        into a field error under the input box.
        """
        from .utils.bank_advice_templates.generation import REF_PROBE

        pattern = (value or '').strip()
        if not pattern:
            return ''
        # The probe lives beside `render_reference`, so a placeholder added there
        # cannot be rejected by the validator that is supposed to guard it.
        probe = REF_PROBE
        try:
            pattern.format(**probe)
        except KeyError as exc:
            raise serializers.ValidationError(
                f"Unknown placeholder {exc} — available: "
                f"{', '.join('{%s}' % k for k in probe)}.")
        except (IndexError, ValueError) as exc:
            raise serializers.ValidationError(f'Malformed pattern: {exc}')
        return pattern


class AttendancePayrollRuleSerializer(serializers.ModelSerializer):
    """
    One configured "a day of <status> is worth this much" rule.

    Validation lives on the model's ``clean()``, which ``save()`` calls, so the same
    rules apply to a rule written by the API, by a migration or from the shell. This
    serializer adds only what a form needs and the model cannot know: display labels
    for the selectors, and a plain-English summary so a reviewer can read a rule list
    without reconstructing the arithmetic in their head.
    """

    company_name = serializers.CharField(source='company.name', read_only=True)
    location_name = serializers.CharField(source='location.name', read_only=True, default=None)
    department_name = serializers.CharField(source='department.name', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    mode_display = serializers.CharField(source='get_mode_display', read_only=True)
    scope_label = serializers.SerializerMethodField()
    summary = serializers.SerializerMethodField()

    class Meta:
        model = AttendancePayrollRule
        fields = [
            'id', 'company', 'company_name',
            'location', 'location_name', 'department', 'department_name',
            'scope_label',
            'status', 'status_display', 'mode', 'mode_display',
            'pay_percentage',
            'occurrence_threshold', 'penalty_days', 'penalty_percentage',
            'effective_from', 'effective_to', 'is_active',
            'summary', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        # DRF builds a UniqueTogetherValidator from each of the model's four partial
        # unique constraints, and those validators read every field named in the
        # constraint's `condition` out of the incoming data. On a PATCH that omits one
        # - which is every PATCH, since the point of a partial update is to send one
        # field - the validator raises KeyError and the request 500s. `validate()`
        # below does the same check against the database, works on partial input, and
        # returns a message that says what to do; the constraints themselves remain the
        # backstop at the database level.
        validators = []

    def get_scope_label(self, obj):
        """How narrowly the rule is scoped, in the words the settings page shows.

        A department name is not an identifier - departments are per location, so one
        company here has seventeen rows called "Civil Engineering". A rule scoped to
        one of them therefore names the department's own location, or the label says
        nothing about which department it means.

        That is separate from the rule's `location`, which is matched against the
        *employee's* salary/working location. The two can legitimately differ, so a
        rule carrying both is shown as both rather than being treated as redundant.
        """
        if obj.department_id and obj.location_id:
            return f'{obj.location.name} / {self._department_label(obj.department)}'
        if obj.department_id:
            return self._department_label(obj.department)
        if obj.location_id:
            return f'{obj.location.name} (all departments)'
        return 'Company-wide'

    @staticmethod
    def _department_label(department):
        if department.location_id:
            return f'{department.name} ({department.location.name})'
        return department.name

    def get_summary(self, obj):
        if obj.mode == AttendancePayrollRule.MODE_THRESHOLD:
            return (f'Every {obj.occurrence_threshold} day(s) of '
                    f'{obj.get_status_display().lower()} deducts '
                    f'{obj.penalty_percentage}% of {obj.penalty_days} day(s) of wage.')
        if obj.pay_percentage >= 100:
            return f'{obj.get_status_display()} is paid in full.'
        return (f'Each day of {obj.get_status_display().lower()} is paid at '
                f'{obj.pay_percentage}% of the daily wage '
                f'({100 - obj.pay_percentage}% deducted).')

    def validate(self, attrs):
        """Reject a rule the resolver could never pick, before it reaches the database.

        The model's four partial unique constraints already make a duplicate scope
        impossible, but an IntegrityError surfaces to the user as a 500 with a
        constraint name in it. This turns the common case into the message that says
        what to do about it.
        """
        instance = self.instance
        company = attrs.get('company', getattr(instance, 'company', None))
        status = attrs.get('status', getattr(instance, 'status', None))
        location = attrs.get('location', getattr(instance, 'location', None))
        department = attrs.get('department', getattr(instance, 'department', None))
        effective_from = attrs.get('effective_from', getattr(instance, 'effective_from', None))

        if company and status and effective_from:
            clash = AttendancePayrollRule.objects.filter(
                company=company, status=status, location=location,
                department=department, effective_from=effective_from,
            )
            if instance is not None:
                clash = clash.exclude(pk=instance.pk)
            if clash.exists():
                raise serializers.ValidationError(
                    "A rule for this status already exists in this scope from this date. "
                    "Edit that rule, or give this one a different effective date.")

        return attrs


class EmergencyAdvancePayoutListSerializer(serializers.ModelSerializer):
    excess_advance_status = serializers.SerializerMethodField()
    """Row on the Emergency Advance & Early Payouts list."""

    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField()
    company_id = serializers.IntegerField(source='employee.employee_company_id', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    pay_period_start = serializers.DateField(source='pay_period.start_date', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    resolution_route_display = serializers.CharField(source='get_resolution_route_display', read_only=True,
                                                     default=None)
    resolution_source_display = serializers.CharField(source='get_resolution_source_display', read_only=True,
                                                      default=None)
    amount_basis_display = serializers.CharField(source='get_amount_basis_display', read_only=True, default=None)
    salary_advance_id = serializers.IntegerField(read_only=True)
    salary_advance_status = serializers.CharField(source='salary_advance.status', read_only=True, default=None)
    payroll = serializers.SerializerMethodField()
    next_action = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    disbursement_date = serializers.SerializerMethodField()

    class Meta:
        model = EmergencyAdvancePayout
        fields = [
            'id', 'employee_id', 'employee_name', 'company_id', 'pay_period', 'pay_period_name',
            'pay_period_start', 'status', 'status_display', 'resolution_route', 'resolution_route_display',
            'resolution_source', 'resolution_source_display', 'amount', 'suggested_amount',
            'amount_basis', 'amount_basis_display', 'reason', 'remarks', 'salary_advance_id',
            'salary_advance_status', 'payroll', 'next_action', 'resolved_at', 'can_edit', 'can_delete',
            'created_at', 'updated_at', 'over_cap_acknowledged', 'excess_advance_id',
            'excess_advance_status', 'disbursement_date',
        ]

    def get_employee_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_disbursement_date(self, obj):
        """When the money went out: the posted payroll payment's date, else the latest posted
        disbursement on the record's salary advance. None until something has been paid."""
        payment = obj.payroll_payment
        if payment is not None and payment.status == PayrollRecordPayment.STATUS_POSTED:
            return payment.payment_date
        if not obj.salary_advance_id:
            return None
        if hasattr(obj, 'advance_disbursement_date'):
            return obj.advance_disbursement_date
        return (AdvanceDisbursement.objects
                .filter(advance_id=obj.salary_advance_id, status=AdvanceDisbursement.STATUS_POSTED)
                .order_by('-disbursement_date', '-pk')
                .values_list('disbursement_date', flat=True)
                .first())

    def get_excess_advance_status(self, obj):
        return obj.excess_advance.status if obj.excess_advance_id else None

    def get_payroll(self, obj):
        """The employee's payroll for the period, from the list query's annotations."""
        if not hasattr(obj, 'live_payroll_status'):
            return None
        return {
            'run_id': obj.live_payroll_run_id,
            'run_name': obj.live_payroll_run_name,
            'status': obj.live_payroll_status or 'NO_RUN',
            'is_paid': bool(obj.live_payroll_is_paid),
        }

    def get_next_action(self, obj):
        from service_payroll.utils.utils_emergency_advance_payout.emergency_advance_payout import (
            quick_next_action,
        )
        from service_payroll.utils.utils_emergency_advance_payout.state import NEXT_ACTION_CHOICES
        key = quick_next_action(obj)
        return {'key': key, 'label': dict(NEXT_ACTION_CHOICES)[key]}

    def _editable(self, obj):
        advance = obj.salary_advance
        return obj.status == EmergencyAdvancePayout.STATUS_UNRESOLVED and (
            advance is None or advance.status in ('REJECTED', 'CANCELLED'))

    def get_can_edit(self, obj):
        return self._editable(obj)

    def get_can_delete(self, obj):
        return self._editable(obj)


class EmergencyAdvancePayoutDetailSerializer(EmergencyAdvancePayoutListSerializer):
    """The record page: the row, plus where it stands (``resolution``) and how it got there."""

    employee_details = serializers.SerializerMethodField()
    resolution = serializers.SerializerMethodField()
    payroll_payment = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    updated_by_info = serializers.SerializerMethodField()
    resolved_by_info = serializers.SerializerMethodField()
    route_started_by_info = serializers.SerializerMethodField()
    early_payout_requests = serializers.SerializerMethodField()

    class Meta(EmergencyAdvancePayoutListSerializer.Meta):
        fields = EmergencyAdvancePayoutListSerializer.Meta.fields + [
            'employee_details', 'resolution', 'payroll_payment', 'events', 'route_started_at',
            'created_by_info', 'updated_by_info', 'resolved_by_info', 'route_started_by_info',
            'early_payout_requests',
        ]

    def get_early_payout_requests(self, obj):
        """Early payout requests for the same salary that this record's payment closed, or
        whose own payment resolved this record - the one payment both sides point at."""
        from django.db.models import Q

        query = Q(closed_by_emergency_record=obj)
        if (obj.status == obj.STATUS_RESOLVED
                and obj.resolution_source == obj.SOURCE_EARLY_PAYOUT_REQUEST
                and obj.payroll_record_id):
            query |= Q(payroll_run_id=obj.payroll_record.payroll_run_id, employee_id=obj.employee_id,
                       status='PAID', auto_closed_from__isnull=True)
        return [
            {'id': row.pk, 'status': row.status, 'status_display': row.get_status_display(),
             'amount': str(row.amount), 'closed_by_this_record': row.closed_by_emergency_record_id == obj.pk}
            for row in PayrollPaymentCollection.objects.filter(query).order_by('pk')
        ]

    def get_employee_details(self, obj):
        return employee_details(obj.employee)

    def get_resolution(self, obj):
        from service_payroll.utils.utils_emergency_advance_payout.state import resolution_state
        cache = getattr(self, '_resolution_cache', None)
        if cache is None:
            cache = self._resolution_cache = {}
        if obj.pk not in cache:
            cache[obj.pk] = resolution_state(obj)
        return cache[obj.pk]

    def get_next_action(self, obj):
        return self.get_resolution(obj)['next_action']

    def get_payroll(self, obj):
        return self.get_resolution(obj)['payroll']

    def get_payroll_payment(self, obj):
        payment = obj.payroll_payment
        if payment is None:
            return None
        return {
            'id': payment.pk,
            'amount': payment.amount,
            'payment_date': payment.payment_date,
            'payment_method': payment.payment_method,
            'status': payment.status,
            'is_final': payment.is_final,
            'payroll_run_id': payment.payroll_run_id,
            'payroll_run_name': payment.payroll_run.run_name,
        }

    def get_events(self, obj):
        return [
            {
                'id': event.pk,
                'event': event.event,
                'event_display': event.get_event_display(),
                'message': event.message,
                'actor': event.actor.employee_full_name() if event.actor else None,
                'actor_id': event.actor.employee_id if event.actor else None,
                'payload': event.payload,
                'created_at': event.created_at,
            }
            for event in obj.events.select_related('actor').order_by('-created_at', '-pk')
        ]

    def get_created_by_info(self, obj):
        return actor_info(obj, 'created_by')

    def get_updated_by_info(self, obj):
        return actor_info(obj, 'updated_by')

    def get_resolved_by_info(self, obj):
        return actor_info(obj, 'resolved_by')

    def get_route_started_by_info(self, obj):
        return actor_info(obj, 'route_started_by')


class PayrollSyncIssueSerializer(serializers.ModelSerializer):
    payroll_run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    payroll_run_status = serializers.CharField(source='payroll_run.status', read_only=True)
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField()
    change_type_display = serializers.CharField(source='get_change_type_display', read_only=True)
    changed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = PayrollSyncIssue
        fields = [
            'id', 'payroll_run', 'payroll_run_name', 'payroll_run_status', 'employee_id',
            'employee_name', 'pay_period', 'source', 'source_label', 'object_id',
            'change_type', 'change_type_display', 'summary', 'changed_by_name',
            'first_detected_at', 'last_detected_at', 'dismissal', 'dismissed_until',
        ]

    def get_employee_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_changed_by_name(self, obj):
        return obj.changed_by.employee_full_name() if obj.changed_by_id and obj.changed_by else None
