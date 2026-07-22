from rest_framework import serializers
from business_company.serializers import CompanySerializer
from .models import *
from business_company.models import Company
from datetime import date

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
        
        return data

class PayrollSettingsListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing payroll settings"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_short_name = serializers.CharField(source='company.short_name', read_only=True)
    
    class Meta:
        model = PayrollSettings
        fields = [
            'id',
            'company',
            'company_name',
            'company_short_name',
            'payroll_frequency',
            'currency',
            'overtime_calculation_enabled',
            'pay_period_start_day',
            'pay_period_end_day',
            'standard_working_hours_per_day',
            'default_payment_date',
            'auto_calculate_statutory_deductions',
            'allow_negative_pay',
            'allow_late_penalty',
            'round_to_nearest_cent',
            'tax_calculation_enabled',
            'overtime_multiplier',
            'fiscal_start',
            'fiscal_end',
            'exemption_type',
            'exemption_amount',
            'late_days_amount',
            'late_days_threshold',
            'late_penalty_percentage',
            'company_tax_percentage',
            'rebate_percentage',
            'use_fixed_30_days',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'created_at', 'updated_at']

class PayPeriodSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_short_name = serializers.CharField(source='company.short_name', read_only=True)
    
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
            'updated_at'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'created_at', 'updated_at']
    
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
            'updated_at'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'days_count', 'created_at', 'updated_at']
    
    def get_days_count(self, obj):
        """Calculate number of days in the pay period"""
        if obj.start_date and obj.end_date:
            return (obj.end_date - obj.start_date).days + 1
        return 0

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
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_short_name = serializers.CharField(source='company.short_name', read_only=True)
    salary_range = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryGrade
        fields = [
            'id',
            'company',
            'company_name',
            'company_short_name',
            'grade_name',
            'grade_code',
            'min_salary',
            'max_salary',
            'salary_range',
            'description',
            'is_active',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'salary_range', 'created_at', 'updated_at']
    
    def get_salary_range(self, obj):
        """Calculate salary range as a formatted string"""
        if obj.min_salary and obj.max_salary:
            return f"{obj.min_salary:,.2f} - {obj.max_salary:,.2f}"
        return "N/A"
    
    def validate_grade_code(self, value):
        """Validate grade code uniqueness within company"""
        company = self.initial_data.get('company') or (self.instance.company.id if self.instance else None)
        
        if company:
            # Check for existing grade with same code in same company
            existing_query = SalaryGrade.objects.filter(company_id=company, grade_code=value)
            
            # Exclude current instance when updating
            if self.instance:
                existing_query = existing_query.exclude(id=self.instance.id)
            
            if existing_query.exists():
                raise serializers.ValidationError(
                    f"A salary grade with code '{value}' already exists for this company."
                )
        
        return value
    
    def validate_grade_name(self, value):
        """Validate grade name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Grade name cannot be empty.")
        return value.strip()
    
    def validate_min_salary(self, value):
        """Validate minimum salary"""
        if value < 0:
            raise serializers.ValidationError("Minimum salary cannot be negative.")
        return value
    
    def validate_max_salary(self, value):
        """Validate maximum salary"""
        if value < 0:
            raise serializers.ValidationError("Maximum salary cannot be negative.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        # Get field values (from data or existing instance)
        min_salary = data.get('min_salary', getattr(self.instance, 'min_salary', None))
        max_salary = data.get('max_salary', getattr(self.instance, 'max_salary', None))
        
        # Validate salary range
        if min_salary is not None and max_salary is not None:
            if max_salary < min_salary:
                raise serializers.ValidationError({
                    'max_salary': 'Maximum salary cannot be less than minimum salary.'
                })
        
        return data
    
    def create(self, validated_data):
        """Create salary grade with validation"""
        try:
            return super().create(validated_data)
        except ValidationError as e:
            raise serializers.ValidationError(str(e))
    
    def update(self, instance, validated_data):
        """Update salary grade with validation"""
        try:
            return super().update(instance, validated_data)
        except ValidationError as e:
            raise serializers.ValidationError(str(e))

class SalaryGradeListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing salary grades"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    company_short_name = serializers.CharField(source='company.short_name', read_only=True)
    salary_range = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryGrade
        fields = [
            'id',
            'company',
            'company_name',
            'company_short_name',
            'grade_name',
            'grade_code',
            'min_salary',
            'max_salary',
            'salary_range',
            'is_active',
            'status_display',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'company_name', 'company_short_name', 'salary_range', 'status_display', 'created_at', 'updated_at']
    
    def get_salary_range(self, obj):
        """Calculate salary range as a formatted string"""
        if obj.min_salary and obj.max_salary:
            return f"{obj.min_salary:,.2f} - {obj.max_salary:,.2f}"
        return "N/A"
    
    def get_status_display(self, obj):
        """Get status display text"""
        return "Active" if obj.is_active else "Inactive"

class SalaryGradeStatusUpdateSerializer(serializers.ModelSerializer):
    """Specialized serializer for status updates"""
    
    class Meta:
        model = SalaryGrade
        fields = ['is_active']
    
    def validate_is_active(self, value):
        """Validate status change"""
        # Add any specific validation rules for status changes
        return value

class AllowanceTypeSerializer(serializers.ModelSerializer):
    """Serializer for AllowanceType model"""
    
    company_details = CompanySerializer(source='company', read_only=True)
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)
    
    class Meta:
        model = AllowanceType
        fields = [
            'id',
            'company',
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
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_details', 'calculation_type_display']
    
    def validate_allowance_code(self, value):
        """Validate that allowance_code is unique within the company"""
        company = self.initial_data.get('company')
        if company:
            # Check for existing allowance_code in the same company
            existing = AllowanceType.objects.filter(
                company=company, 
                allowance_code=value
            ).exclude(id=getattr(self.instance, 'id', None))
            
            if existing.exists():
                raise serializers.ValidationError(
                    f"An allowance type with code '{value}' already exists for this company."
                )
        return value
    
    def validate_default_amount(self, value):
        """Validate that default_amount is not negative"""
        if value < 0:
            raise serializers.ValidationError("Default amount cannot be negative.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        # Ensure percentage calculation type has reasonable default amount
        if data.get('calculation_type') == 'PERCENTAGE' and data.get('default_amount', 0) > 100:
            raise serializers.ValidationError({
                'default_amount': 'For percentage calculation type, default amount should not exceed 100%.'
            })
        
        return data
class DeductionTypeSerializer(serializers.ModelSerializer):
    """Serializer for DeductionType model"""
    
    company_details = CompanySerializer(source='company', read_only=True)
    calculation_type_display = serializers.CharField(source='get_calculation_type_display', read_only=True)
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    
    class Meta:
        model = DeductionType
        fields = [
            'id',
            'company',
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
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_details', 'calculation_type_display', 'category_display']
    
    def validate_deduction_code(self, value):
        """Validate that deduction_code is unique within the company"""
        company = self.initial_data.get('company')
        if company:
            # Check for existing deduction_code in the same company
            existing = DeductionType.objects.filter(
                company=company, 
                deduction_code=value
            ).exclude(id=getattr(self.instance, 'id', None))
            
            if existing.exists():
                raise serializers.ValidationError(
                    f"A deduction type with code '{value}' already exists for this company."
                )
        return value
    
    def validate_default_amount(self, value):
        """Validate that default_amount is not negative"""
        if value < 0:
            raise serializers.ValidationError("Default amount cannot be negative.")
        return value
    
    def validate_max_deduction_amount(self, value):
        """Validate that max_deduction_amount is not negative if provided"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Maximum deduction amount cannot be negative.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        # Ensure percentage calculation type has reasonable default amount
        if data.get('calculation_type') == 'PERCENTAGE' and data.get('default_amount', 0) > 100:
            raise serializers.ValidationError({
                'default_amount': 'For percentage calculation type, default amount should not exceed 100%.'
            })
        
        # Ensure max_deduction_amount is greater than or equal to default_amount
        default_amount = data.get('default_amount', 0)
        max_deduction_amount = data.get('max_deduction_amount')
        
        if max_deduction_amount is not None and max_deduction_amount < default_amount:
            raise serializers.ValidationError({
                'max_deduction_amount': 'Maximum deduction amount cannot be less than default amount.'
            })
        
        return data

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


class SalaryStructureDetailSerializer(SalaryStructureSerializer):
    """Detailed serializer for SalaryStructure with allowances and deductions"""
    
    allowances = serializers.SerializerMethodField()
    deductions = serializers.SerializerMethodField()
    
    class Meta(SalaryStructureSerializer.Meta):
        fields = SalaryStructureSerializer.Meta.fields + ['allowances', 'deductions']
    
    def get_allowances(self, obj):
        """Get all allowances for this structure"""
        allowances = obj.allowances.all()
        return AllowanceTypeBasicSerializer(allowances, many=True).data
    
    def get_deductions(self, obj):
        """Get all deductions for this structure"""
        deductions = obj.deductions.all()
        return DeductionTypeBasicSerializer(deductions, many=True).data

# Additional serializers for related models (for dropdown/selection purposes)
class SalaryGradeListSerializer(serializers.ModelSerializer):
    """Simple serializer for salary grade selection"""
    class Meta:
        model = SalaryGrade
        fields = ['id', 'grade_name', 'grade_code', 'min_salary', 'max_salary']


class AllowanceTypeListSerializer(serializers.ModelSerializer):
    """Simple serializer for allowance type selection"""
    class Meta:
        model = AllowanceType
        fields = ['id', 'allowance_name', 'allowance_code', 'calculation_type', 'default_amount']


class DeductionTypeListSerializer(serializers.ModelSerializer):
    """Simple serializer for deduction type selection"""
    class Meta:
        model = DeductionType
        fields = ['id', 'deduction_name', 'deduction_code', 'calculation_type', 'default_amount']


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

# class SalaryStructureAllowanceDeductionSerializer(serializers.ModelSerializer):
#     """Serializer for managing allowances and deductions in salary structure"""
    
#     allowance_details = AllowanceTypeBasicSerializer(source='allowances', many=True, read_only=True)
#     deduction_details = DeductionTypeBasicSerializer(source='deductions', many=True, read_only=True)
    
#     class Meta:
#         model = SalaryStructure
#         fields = ['id', 'allowances', 'deductions', 'allowance_details', 'deduction_details']
    
#     def update(self, instance, validated_data):
#         """Custom update to handle many-to-many relationships"""
#         allowances = validated_data.pop('allowances', None)
#         deductions = validated_data.pop('deductions', None)
        
#         # Update other fields
#         for attr, value in validated_data.items():
#             setattr(instance, attr, value)
#         instance.save()
        
#         # Update many-to-many relationships
#         if allowances is not None:
#             instance.allowances.set(allowances)
        
#         if deductions is not None:
#             instance.deductions.set(deductions)
        
#         return instance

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


class EmployeeAllowanceSerializer(serializers.ModelSerializer):
    """Serializer for employee allowances"""
    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    allowance_name = serializers.CharField(source='allowance_type.allowance_name', read_only=True)
    allowance_code = serializers.CharField(source='allowance_type.allowance_code', read_only=True)
    is_taxable = serializers.BooleanField(source='allowance_type.is_taxable', read_only=True)
    
    class Meta:
        model = EmployeeAllowance
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'allowance_type', 'allowance_name', 'allowance_code', 'is_taxable',
            'amount', 'effective_from', 'effective_to', 'is_active', 'remarks',
            'created_at', 'updated_at'
        ]

    def to_internal_value(self, data):
        """Convert empty strings to None for nullable date fields"""
        # Handle effective_to empty string
        if 'effective_to' in data and data['effective_to'] == '':
            data = data.copy()  # Don't modify original data
            data['effective_to'] = None
            
        # Handle amount empty string  
        if 'amount' in data and data['amount'] == '':
            data = data.copy()
            data['amount'] = None
            
        return super().to_internal_value(data)
    
    def get_employee_full_name(self, obj):
        parts = [
            obj.employee.employee_first_name,
            obj.employee.employee_middle_name,
            obj.employee.employee_last_name
        ]
        return ' '.join(filter(None, parts))
    
    def validate(self, data):
        """Validate the allowance assignment"""
        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')
        amount = data.get('amount')
        
        if effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                "Effective to date cannot be before effective from date."
            )

        if amount and amount < 0:
            raise serializers.ValidationError(
                "Amount cannot be less than 0"
            )
        
        return data
    
    def to_representation(self, instance):
        """Override to show computed amount in responses"""
        data = super().to_representation(instance)
        
        # Show the effective amount (override or default)
        if instance.amount and instance.amount > 0:
            data['amount'] = instance.amount
        else:
            data['amount'] = instance.allowance_type.default_amount
            
        return data


class EmployeeAllowanceDetailSerializer(EmployeeAllowanceSerializer):
    """Detailed serializer with nested objects"""
    employee = EmployeeBasicInfoSerializer(read_only=True)
    allowance_type = AllowanceTypeBasicSerializer(read_only=True)


class EmployeeDeductionSerializer(serializers.ModelSerializer):
    """Serializer for employee deductions"""
    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    deduction_name = serializers.CharField(source='deduction_type.deduction_name', read_only=True)
    deduction_code = serializers.CharField(source='deduction_type.deduction_code', read_only=True)
    deduction_category = serializers.CharField(source='deduction_type.category', read_only=True)
    
    class Meta:
        model = EmployeeDeduction
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'deduction_type', 'deduction_name', 'deduction_code', 'deduction_category',
            'amount', 'max_deduction_amount', 'effective_from', 'effective_to', 'is_active', 'remarks',
            'created_at', 'updated_at'
        ]

    def to_internal_value(self, data):
        """Convert empty strings to None for nullable date fields"""
        # Handle effective_to empty string
        if 'effective_to' in data and data['effective_to'] == '':
            data = data.copy()  # Don't modify original data
            data['effective_to'] = None
            
        # Handle amount empty string  
        if 'amount' in data and data['amount'] == '':
            data = data.copy()
            data['amount'] = None
            
        return super().to_internal_value(data)
    
    def get_employee_full_name(self, obj):
        parts = [
            obj.employee.employee_first_name,
            obj.employee.employee_middle_name,
            obj.employee.employee_last_name
        ]
        return ' '.join(filter(None, parts))
    
    def validate(self, data):
        """Validate the deduction assignment"""
        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')
        amount = data.get('amount')
        max_deduction_amount = data.get('max_deduction_amount')
        deduction_type = data.get('deduction_type')
        
        if effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                "Effective to date cannot be before effective from date."
            )
        
        if amount and amount < 0:
            raise serializers.ValidationError(
                "Amount cannot be less than 0"
            )
        
        # Determine effective amounts for validation
        effective_amount = amount if amount and amount > 0 else (deduction_type.default_amount if deduction_type else 0)
        effective_max_amount = max_deduction_amount if max_deduction_amount is not None else (deduction_type.max_deduction_amount if deduction_type else None)
        
        if effective_max_amount and effective_amount > effective_max_amount:
            raise serializers.ValidationError(
                "Deduction amount cannot exceed maximum deduction amount"
            )
        
        return data
    
    def to_representation(self, instance):
        """Override to show computed amounts in responses"""
        data = super().to_representation(instance)
        
        # Show effective amounts (override or default)
        data['amount'] = instance.get_amount()
        data['max_deduction_amount'] = instance.get_max_deduction_amount()
        
        return data


class EmployeeDeductionDetailSerializer(EmployeeDeductionSerializer):
    """Detailed serializer with nested objects"""
    employee = EmployeeBasicInfoSerializer(read_only=True)
    deduction_type = DeductionTypeBasicSerializer(read_only=True)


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


class SalaryStructureListSerializer(serializers.ModelSerializer):
    """Simple salary structure serializer for lists"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    min_salary = serializers.DecimalField(source='salary_grade.min_salary', read_only=True, max_digits=15, decimal_places=2)
    max_salary = serializers.DecimalField(source='salary_grade.max_salary', read_only=True, max_digits=15, decimal_places=2)
    
    class Meta:
        model = SalaryStructure
        fields = [
            'id', 'structure_name', 'company', 'company_name', 
            'base_salary', 'min_salary', 'max_salary', 'is_active'
        ]


class AllowanceTypeListSerializer(serializers.ModelSerializer):
    """Simple allowance type serializer for lists"""
    class Meta:
        model = AllowanceType
        fields = [
            'id', 'allowance_name', 'allowance_code', 'calculation_type',
            'default_amount', 'is_taxable', 'is_active'
        ]


class DeductionTypeListSerializer(serializers.ModelSerializer):
    """Simple deduction type serializer for lists"""
    class Meta:
        model = DeductionType
        fields = [
            'id', 'deduction_name', 'deduction_code', 'category',
            'calculation_type', 'default_amount', 'is_active'
        ]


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
        read_only_fields = ('id', 'created_at', 'updated_at', 'company_name')
    
    def validate(self, data):
        """Custom validation for OvertimeType"""
        company = data.get('company')
        overtime_code = data.get('overtime_code')
        
        # Check for duplicate overtime_code within the same company
        if company and overtime_code:
            queryset = OvertimeType.objects.filter(
                company=company, 
                overtime_code=overtime_code
            )
            
            # Exclude current instance during update
            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)
            
            if queryset.exists():
                raise serializers.ValidationError({
                    'overtime_code': f'Overtime type with code "{overtime_code}" already exists for this company.'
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
    
    class Meta:
        model = OvertimeRecord
        fields = [
            'id', 'employee', 'employee_name', 'employee_id_display',
            'overtime_type', 'overtime_type_name', 'pay_period', 'pay_period_name',
            'overtime_date', 'hours_worked', 'hourly_rate', 'total_amount',
            'calculated_total', 'status', 'approved_by', 'approved_by_name',
            'approved_at', 'remarks', 'created_at', 'updated_at'
        ]
        read_only_fields = (
            'id', 'total_amount', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'employee_id_display', 'overtime_type_name',
            'pay_period_name', 'approved_by_name', 'calculated_total'
        )
    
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
        
        return super().update(instance, validated_data)


class OvertimeRecordListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing overtime records"""
    
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField()
    overtime_type_name = serializers.CharField(source='overtime_type.overtime_name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    
    class Meta:
        model = OvertimeRecord
        fields = [
            'id', 'employee_id_display', 'employee_name', 'overtime_type_name',
            'pay_period_name', 'overtime_date', 'hours_worked', 'total_amount',
            'status', 'created_at'
        ]
    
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

class BonusTypeSerializer(serializers.ModelSerializer):
    """Serializer for BonusType model with calculation type validation"""
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = BonusType
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_name']

    def validate(self, data):
        """
        Custom validation based on calculation type
        """
        calculation_type = data.get('calculation_type')
        default_amount = data.get('default_amount')
        
        if calculation_type == 'FIXED':
            # For FIXED type, default_amount is required and must be greater than 0
            if default_amount is None:
                raise serializers.ValidationError({
                    'default_amount': 'Default amount is required for FIXED calculation type.'
                })
            if default_amount <= 0:
                raise serializers.ValidationError({
                    'default_amount': 'Default amount must be greater than 0 for FIXED calculation type.'
                })
                
        elif calculation_type == 'PERCENTAGE':
            # For PERCENTAGE type, if default_amount is provided, it should be between 0-100
            if default_amount is not None:
                if default_amount < 0 or default_amount > 100:
                    raise serializers.ValidationError({
                        'default_amount': 'For PERCENTAGE calculation type, default amount should be between 0 and 100 (representing percentage).'
                    })
            # Note: default_amount can be None for PERCENTAGE type
            
        elif calculation_type == 'PERFORMANCE':
            # For PERFORMANCE type, default_amount is optional
            # If provided, it should be >= 0 (could be a base amount)
            if default_amount is not None and default_amount < 0:
                raise serializers.ValidationError({
                    'default_amount': 'Default amount cannot be negative for PERFORMANCE calculation type.'
                })
        
        return data

    def validate_bonus_code(self, value):
        """
        Validate bonus code uniqueness within company
        """
        company = self.initial_data.get('company')
        if self.instance:  # Update case
            # Check if bonus_code already exists for this company (excluding current instance)
            if BonusType.objects.filter(
                company=company, 
                bonus_code=value
            ).exclude(id=self.instance.id).exists():
                raise serializers.ValidationError(
                    'Bonus code already exists for this company.'
                )
        else:  # Create case
            # Check if bonus_code already exists for this company
            if BonusType.objects.filter(company=company, bonus_code=value).exists():
                raise serializers.ValidationError(
                    'Bonus code already exists for this company.'
                )
        return value

    def validate_bonus_name(self, value):
        """
        Validate bonus name
        """
        if len(value.strip()) < 3:
            raise serializers.ValidationError(
                'Bonus name must be at least 3 characters long.'
            )
        return value.strip()

    # def to_representation(self, instance):
    #     """
    #     Customize the representation of the data
    #     """
    #     data = super().to_representation(instance)
        
    #     # Add helpful information based on calculation type
    #     if instance.calculation_type == 'PERCENTAGE' and instance.default_amount:
    #         data['default_amount_display'] = f"{instance.default_amount}"
    #     elif instance.calculation_type == 'FIXED' and instance.default_amount:
    #         data['default_amount_display'] = f"{instance.default_amount:,.2f}"
    #     else:
    #         data['default_amount_display'] = "Variable"
            
    #     return data

class BonusRecordSerializer(serializers.ModelSerializer):
    """Serializer for BonusRecord model"""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField()
    bonus_type_name = serializers.CharField(source='bonus_type.bonus_name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    approved_by_name = serializers.SerializerMethodField()
    
    class Meta:
        model = BonusRecord
        fields = [
            'id', 'employee', 'employee_id', 'employee_name', 'bonus_type', 
            'bonus_type_name', 'pay_period', 'pay_period_name', 'bonus_amount', 
            'bonus_date', 'status', 'approved_by', 'approved_by_name', 
            'approved_at', 'remarks', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at', 'employee_id', 'employee_name',
            'bonus_type_name', 'pay_period_name', 'approved_by_name'
        ]
    
    def get_employee_name(self, obj):
        """Get full employee name"""
        employee = obj.employee
        names = [employee.employee_first_name, employee.employee_middle_name, employee.employee_last_name]
        return ' '.join([name for name in names if name])
    
    def get_approved_by_name(self, obj):
        """Get approver's full name"""
        if obj.approved_by:
            approver = obj.approved_by
            names = [approver.employee_first_name, approver.employee_middle_name, approver.employee_last_name]
            return ' '.join([name for name in names if name])
        return None
    
    def validate_bonus_amount(self, value):
        """Validate that bonus_amount is positive"""
        if value <= 0:
            raise serializers.ValidationError("Bonus amount must be greater than zero.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        # Validate that employee and bonus_type belong to the same company
        employee = data.get('employee')
        bonus_type = data.get('bonus_type')
        
        if employee and bonus_type:
            if employee.employee_company != bonus_type.company:
                raise serializers.ValidationError(
                    "Employee and bonus type must belong to the same company."
                )
        
        # Validate that pay_period belongs to the same company if provided
        pay_period = data.get('pay_period')
        if pay_period and bonus_type:
            if pay_period.company != bonus_type.company:
                raise serializers.ValidationError(
                    "Pay period must belong to the same company as the bonus type."
                )
        
        
        # Validate status transitions
        if self.instance:
            old_status = self.instance.status
            new_status = data.get('status', old_status)
            
            # Define valid status transitions
            valid_transitions = {
                'PENDING': ['APPROVED', 'REJECTED'],
                'APPROVED': ['PAID'],
                'REJECTED': [],  # Cannot change from rejected
                'PAID': []  # Cannot change from paid
            }
            
            if old_status != new_status:
                if new_status not in valid_transitions.get(old_status, []):
                    raise serializers.ValidationError(
                        f"Cannot change status from {old_status} to {new_status}"
                    )
        
        return data

class BonusRecordListSerializer(serializers.ModelSerializer):
    
    """Simplified serializer for listing bonus records"""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField()
    bonus_type_name = serializers.CharField(source='bonus_type.bonus_name', read_only=True)
    company_name = serializers.CharField(source='bonus_type.company.name', read_only=True)
    pay_period_name = serializers.SerializerMethodField()

    
    class Meta:
        model = BonusRecord
        fields = [
            'id', 'employee_id', 'employee_name', 'bonus_type_name', 'pay_period','pay_period_name',
            'company_name', 'bonus_amount', 'bonus_date', 'status', 'created_at'
        ]
    
    def get_employee_name(self, obj):
        """Get full employee name"""
        employee = obj.employee
        return employee.employee_full_name()
    
    def get_pay_period_name(self,obj):
        return obj.pay_period.period_name

class BonusRecordApprovalSerializer(serializers.ModelSerializer):
    """Serializer for bonus record approval operations"""
    
    class Meta:
        model = BonusRecord
        fields = ['status', 'remarks']
    
    def validate_status(self, value):
        """Validate status for approval operations"""
        if value not in ['APPROVED', 'REJECTED']:
            raise serializers.ValidationError("Status must be either 'APPROVED' or 'REJECTED' for approval operations.")
        return value

class LoanTypeSerializer(serializers.ModelSerializer):
    """Serializer for LoanType model"""
    
    class Meta:
        model = LoanType
        fields = [
            'id', 'company', 'loan_name', 'loan_code', 'max_loan_amount',
            'max_loan_calculation_type', 'max_loan_percentage',
            'interest_rate', 'max_repayment_period_months', 'repayment_type',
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

class EmployeeLoanSerializer(serializers.ModelSerializer):
    """Serializer for EmployeeLoan model"""
    
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    company_id = serializers.CharField(source='employee.employee_company.id',read_only=True)
    loan_type_name = serializers.CharField(source='loan_type.loan_name', read_only=True)
    approvals = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeLoan
        fields = [
            'id', 'employee', 'employee_name', 'company_id','loan_type', 'loan_type_name',
            'loan_amount', 'interest_rate', 'loan_date', 'repayment_start_date',
            'total_installments', 'installment_amount', 'total_paid',
            'remaining_balance', 'status', 'approved_by', 'approved_at',
            'remarks', 'created_at', 'updated_at',
            'approvals'
        ]
        read_only_fields = [
            'id', 'remaining_balance', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'loan_type_name','installment_amount'
        ]
    
    def validate_loan_amount(self, value):
        """Validate loan amount against loan type maximum"""
        loan_type_id = self.initial_data.get('loan_type')
        if loan_type_id:
            try:
                loan_type = LoanType.objects.get(id=loan_type_id)
                if value > loan_type.max_loan_amount:
                    raise serializers.ValidationError(
                        f"Loan amount cannot exceed maximum limit of {loan_type.max_loan_amount} "
                        f"for {loan_type.loan_name}."
                    )
            except LoanType.DoesNotExist:
                raise serializers.ValidationError("Invalid loan type.")
        return value
    
    def validate_interest_rate(self, value):
        """Validate interest rate"""
        if value < 0 or value > 100:
            raise serializers.ValidationError("Interest rate must be between 0 and 100.")
        return value
    
    def validate_total_installments(self, value):
        """Validate total installments against loan type maximum"""
        loan_type_id = self.initial_data.get('loan_type')
        if loan_type_id:
            try:
                loan_type = LoanType.objects.get(id=loan_type_id)
                if value > loan_type.max_repayment_period_months:
                    raise serializers.ValidationError(
                        f"Total installments cannot exceed {loan_type.max_repayment_period_months} "
                        f"months for {loan_type.loan_name}."
                    )
            except LoanType.DoesNotExist:
                raise serializers.ValidationError("Invalid loan type.")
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
        
        # Calculate installment amount if loan_amount and total_installments are provided
        loan_amount = data.get('loan_amount')
        total_installments = data.get('total_installments')
        interest_rate = Decimal(str(data.get('interest_rate', 0)))
        
        if loan_amount and total_installments:
            # Simple calculation: (loan_amount + interest) / installments
            total_with_interest = loan_amount * (1 + (interest_rate / 100))
            data['installment_amount'] = total_with_interest / total_installments

        if not self.instance:
            employee = data.get('employee')
            if EmployeeLoan.objects.filter(employee=employee, status='PENDING').exists():
                raise serializers.ValidationError('Pending Employee Loan already exists')
            if EmployeeLoan.objects.filter(employee=employee, status__in=['APPROVED', 'ACTIVE']).exists():
                raise serializers.ValidationError(
                    'Employee already has an active or approved loan. Cannot create a new loan until it is completed or cancelled.'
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

    def get_approvals(self, obj):
        approval_layers = []

        all_approval_layers = obj.loan_approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers


class EmployeeLoanUpdateSerializer(serializers.ModelSerializer):
    """Serializer for EmployeeLoan model"""
    
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    loan_type_name = serializers.CharField(source='loan_type.loan_name', read_only=True)
    approvals = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeLoan
        fields = [
            'id', 'employee', 'employee_name', 'loan_type', 'loan_type_name',
            'loan_amount', 'interest_rate', 'loan_date', 'repayment_start_date',
            'total_installments', 'installment_amount', 'total_paid',
            'remaining_balance', 'status', 'approved_by', 'approved_at',
            'remarks', 'created_at', 'updated_at',
            'approvals'
        ]
        read_only_fields = [
            'id','employee','remaining_balance', 'approved_at', 'created_at', 'updated_at',
            'employee_name', 'loan_type','loan_type_name','total_paid','status'
        ]
    
    def validate_loan_amount(self, value):
        """Validate loan amount against loan type maximum"""
        loan_type_id = self.initial_data.get('loan_type')
        if loan_type_id:
            try:
                loan_type = LoanType.objects.get(id=loan_type_id)
                if value > loan_type.max_loan_amount:
                    raise serializers.ValidationError(
                        f"Loan amount cannot exceed maximum limit of {loan_type.max_loan_amount} "
                        f"for {loan_type.loan_name}."
                    )
            except LoanType.DoesNotExist:
                raise serializers.ValidationError("Invalid loan type.")
        return value
    
    def validate_interest_rate(self, value):
        """Validate interest rate"""
        if value < 0 or value > 100:
            raise serializers.ValidationError("Interest rate must be between 0 and 100.")
        return value
    
    def validate_total_installments(self, value):
        """Validate total installments against loan type maximum"""
        loan_type_id = self.initial_data.get('loan_type')
        if loan_type_id:
            try:
                loan_type = LoanType.objects.get(id=loan_type_id)
                if value > loan_type.max_repayment_period_months:
                    raise serializers.ValidationError(
                        f"Total installments cannot exceed {loan_type.max_repayment_period_months} "
                        f"months for {loan_type.loan_name}."
                    )
            except LoanType.DoesNotExist:
                raise serializers.ValidationError("Invalid loan type.")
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
        
        # Calculate installment amount if loan_amount and total_installments are provided
        loan_amount = data.get('loan_amount')
        total_installments = data.get('total_installments')
        interest_rate = Decimal(str(data.get('interest_rate', 0)))
        
        if loan_amount and total_installments:
            # Simple calculation: (loan_amount + interest) / installments
            total_with_interest = loan_amount * (1 + (interest_rate / 100))
            data['installment_amount'] = total_with_interest / total_installments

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

    def get_approvals(self, obj):
        approval_layers = []
        
        all_approval_layers = obj.loan_approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers
    

class LoanRepaymentSerializer(serializers.ModelSerializer):
    """Serializer for LoanRepayment model"""
    
    employee_id = serializers.CharField(source='loan.employee.employee_id', read_only=True)
    loan_type_name = serializers.CharField(source='loan.loan_type.loan_name', read_only=True)
    pay_period_name = serializers.SerializerMethodField()
    
    class Meta:
        model = LoanRepayment
        fields = [
            'id', 'loan', 'employee_id', 'loan_type_name', 'pay_period','pay_period_name',
            'repayment_date', 'amount_paid', 'principal_amount', 'interest_amount',
            'remarks', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'employee_id', 'loan_type_name']
    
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
        principal_amount = data.get('principal_amount', 0)
        interest_amount = data.get('interest_amount', 0)
        
        # Validate against loan remaining balance
        loan = data.get('loan')
        if loan and amount_paid:
            if amount_paid > loan.remaining_balance:
                raise serializers.ValidationError(
                    f"Payment amount ({amount_paid}) cannot exceed remaining balance "
                    f"({loan.remaining_balance})."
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
    
class SalaryAdvanceSettingsSerializer(serializers.ModelSerializer):

    class Meta:
        model = SalaryAdvanceSettings
        fields = '__all__'

    def validate(self, data):
        company = data.get('company')

        qs = SalaryAdvanceSettings.objects.filter(company=company)
        if self.instance:
            qs = qs.exclude(id=self.instance.id)

        if qs.exists():
            raise ValidationError("Salary Advance settings for this company already exist.")

        return data
    
class SalaryAdvanceUpdateSerializer(serializers.ModelSerializer):

    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    approved_by_name = serializers.CharField(source='approved_by.employee_first_name', read_only=True)
    recovery_period_name = serializers.CharField(source='recovery_start_period.period_name', read_only=True)
    approvals = serializers.SerializerMethodField()
    employee_details = serializers.SerializerMethodField()

    class Meta:
        model = SalaryAdvance
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'advance_amount', 'advance_date', 'recovery_start_period', 'recovery_period_name',
            'recovery_installments', 'installment_amount', 'total_recovered',
            'remaining_balance', 'status', 'approved_by', 'approved_by_name',
            'approved_at', 'reason', 'remarks', 'created_at', 'updated_at',
            'approvals','employee_details'
        ]
        read_only_fields = ['employee', 'remaining_balance', 'approved_at', 'created_at', 'updated_at']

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
        """Validate recovery installments is positive"""
        if value <= 0:
            raise serializers.ValidationError("Recovery installments must be greater than zero.")
        return value

    def validate_advance_date(self, value):
        """Validate advance date is not in the future"""
        if value > timezone.now().date():
            raise serializers.ValidationError("Advance date cannot be in the future.")
        return value

    def validate_recovery_start_period(self, value):
        """Validate recovery start period"""
        if not value:
            raise serializers.ValidationError("Recovery start period is required.")

        # Check if the pay period is not closed/finalized
        if value.status in ['CLOSED', 'FINALIZED']:
            raise serializers.ValidationError("Cannot set recovery for a closed or finalized pay period.")

        return value
    
    def validate(self, data):
        if not self.instance:
            employee = data.get('employee')
            if SalaryAdvance.objects.filter(employee=employee, status='PENDING').exists():
                raise serializers.ValidationError('Pending Advance already exists')
        return data

    # def validate(self, data):
    #     """Cross-field validation"""
    #     advance_date = data.get('advance_date')
    #     recovery_start_period = data.get('recovery_start_period')

    #     if advance_date and recovery_start_period:
    #         # Recovery should start from a period after advance date
    #         if recovery_start_period.start_date <= advance_date:
    #             raise serializers.ValidationError({
    #                 'recovery_start_period': 'Recovery period should start after the advance date.'
    #             })

    #     return data

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return {
                'employee_id':employee.employee_id,
                'employee_full_name':employee.employee_full_name(),
                'company_name':employee.employee_company.name,
                'designation':employee.employee_designation.title,
                'department':employee.employee_department.name
            }

    def to_internal_value(self, data):
        request = self.context.get('request')
        if not request.data.get('employee'):
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.data.get('employee'))
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)


    def get_approvals(self, obj):
        approval_layers = []
        
        all_approval_layers = obj.approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers
    
class EmployeeSalaryAdvanceSerializer(serializers.ModelSerializer):

    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    approved_by_name = serializers.CharField(source='approved_by.employee_first_name', read_only=True)
    recovery_period_name = serializers.CharField(source='recovery_start_period.period_name', read_only=True)
    approvals = serializers.SerializerMethodField()
    actions = serializers.SerializerMethodField()
    employee_details = serializers.SerializerMethodField()
    advance_breakdown = serializers.SerializerMethodField()

    class Meta:
        model = SalaryAdvance
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'advance_amount', 'advance_date', 'recovery_start_period', 'recovery_period_name',
            'recovery_installments', 'installment_amount', 'total_recovered',
            'remaining_balance', 'status', 'approved_by', 'approved_by_name',
            'approved_at', 'reason', 'remarks', 'created_at', 'updated_at',
            'actions','approvals','employee_details',
            'advance_breakdown'
        ]
        read_only_fields = ['installment_amount', 'remaining_balance', 'approved_at', 'created_at', 'updated_at']

    def get_actions(self,obj):
        result = {
            'can_edit':False,
            'can_delete':False,
            'can_mark_as_paid':False
        }
        if obj.status == 'PENDING':
            result['can_edit'] = True
            result['can_delete'] = True
        if obj.status == 'APPROVED':
            result['can_mark_as_paid'] = True
        return result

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
        """Validate recovery installments is positive"""
        if value <= 0:
            raise serializers.ValidationError("Recovery installments must be greater than zero.")
        return value

    def validate_advance_date(self, value):
        """Validate advance date is not in the future"""
        if value > timezone.now().date():
            raise serializers.ValidationError("Advance date cannot be in the future.")
        return value

    def validate_recovery_start_period(self, value):
        """Validate recovery start period"""
        if not value:
            raise serializers.ValidationError("Recovery start period is required.")

        # Check if the pay period is not closed/finalized
        if value.status in ['CLOSED', 'FINALIZED']:
            raise serializers.ValidationError("Cannot set recovery for a closed or finalized pay period.")

        return value
    
    def validate(self, data):
        if not self.instance:
            employee = data.get('employee')
            if SalaryAdvance.objects.filter(employee=employee, status='PENDING').exists():
                raise serializers.ValidationError('Pending Advance already exists')
            if SalaryAdvance.objects.filter(employee=employee, status__in=['APPROVED', 'PAID']).exists():
                raise serializers.ValidationError(
                    'Employee already has an approved or paid advance. Cannot create a new advance until it is fully recovered or cancelled.'
                )
        return data

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return {
                'employee_id':employee.employee_id,
                'employee_full_name':employee.employee_full_name(),
                'company_name':employee.employee_company.name,
                'designation':employee.employee_designation.title,
                'department':employee.employee_department.name
            }

    def to_internal_value(self, data):
        request = self.context.get('request')
        if not request.data.get('employee'):
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.data.get('employee'))
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)


    def get_approvals(self, obj):
        approval_layers = []
        
        all_approval_layers = obj.approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers

    def get_advance_breakdown(self, obj):
        today = timezone.now().date()
        company = obj.employee.employee_company

        current_pay_period = PayPeriod.objects.filter(
            company=company, start_date__lte=today, end_date__gte=today
        ).first()
        if not current_pay_period:
            current_pay_period = PayPeriod.objects.filter(
                company=company, start_date__gt=today
            ).order_by('start_date').first()

        paid_in_past_periods = Decimal('0.00')
        paid_in_current_period = Decimal('0.00')
        installments_paid = 0

        for recovery in obj.recoveries.all():
            installments_paid += 1
            if current_pay_period and recovery.pay_period_id == current_pay_period.id:
                paid_in_current_period += recovery.amount_recovered
            else:
                paid_in_past_periods += recovery.amount_recovered

        installments_remaining = max(obj.recovery_installments - installments_paid, 0)

        if (obj.status in ['APPROVED', 'PAID'] and obj.remaining_balance > 0
                and paid_in_current_period <= 0 and installments_remaining > 0):
            due_in_current_period = min(obj.installment_amount, obj.remaining_balance)
            installments_remaining -= 1
        else:
            due_in_current_period = Decimal('0.00')

        remaining_after_current = obj.remaining_balance - due_in_current_period
        if remaining_after_current < 0:
            remaining_after_current = Decimal('0.00')

        future_periods_breakdown = []
        remaining = remaining_after_current
        if remaining > 0 and installments_remaining > 0 and current_pay_period:
            future_periods = PayPeriod.objects.filter(
                company=company, start_date__gt=current_pay_period.start_date
            ).order_by('start_date')[:installments_remaining]

            for index, period in enumerate(future_periods, start=1):
                is_last_installment = index == installments_remaining
                amount_due = remaining if is_last_installment else min(obj.installment_amount, remaining)
                future_periods_breakdown.append({
                    'id': period.id,
                    'name': period.period_name,
                    'amount_due': amount_due,
                })
                remaining -= amount_due

        return {
            'paid_in_past_periods': paid_in_past_periods,
            'current_period': {
                'id': current_pay_period.id if current_pay_period else None,
                'name': current_pay_period.period_name if current_pay_period else None,
                'already_paid': paid_in_current_period,
                'due_amount': due_in_current_period,
            },
            'remaining_in_future_periods': {
                'total': remaining_after_current,
                'unscheduled': remaining,
                'periods': future_periods_breakdown,
            },
        }
    
class SalaryAdvanceSerializer(serializers.ModelSerializer):
    """Serializer for SalaryAdvance model with validation"""

    employee_name = serializers.CharField(source='employee.employee_first_name', read_only=True)
    employee_full_name = serializers.SerializerMethodField(read_only=True)
    approved_by_name = serializers.CharField(source='approved_by.employee_first_name', read_only=True)
    recovery_period_name = serializers.CharField(source='recovery_start_period.period_name', read_only=True)
    approvals = serializers.SerializerMethodField()
    actions = serializers.SerializerMethodField()
    approval_actions = serializers.SerializerMethodField()
    employee_details = serializers.SerializerMethodField()
    advance_breakdown = serializers.SerializerMethodField()

    class Meta:
        model = SalaryAdvance
        fields = [
            'id', 'employee', 'employee_name', 'employee_full_name',
            'advance_amount', 'advance_date', 'recovery_start_period', 'recovery_period_name',
            'recovery_installments', 'installment_amount', 'total_recovered',
            'remaining_balance', 'status', 'approved_by', 'approved_by_name',
            'approved_at', 'reason', 'remarks', 'created_at', 'updated_at',
            'actions','approval_actions','approvals','employee_details',
            'advance_breakdown'
        ]
        read_only_fields = ['installment_amount', 'remaining_balance', 'approved_at', 'created_at', 'updated_at']

    def get_actions(self,obj):
        result = {
            'can_edit':False,
            'can_delete':False,
            'can_mark_as_paid':False
        }
        if obj.status == 'PENDING':
            result['can_edit'] = True
            result['can_delete'] = True
        if obj.status == 'APPROVED':
            result['can_mark_as_paid'] = True
        return result
    
    def get_approval_actions(self,obj):
        from service_payroll.models import SalaryAdvanceSignatoryApprovalLayer
        request = self.context.get('request')
        employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
        result = {
            'can_approve':False,
            'can_reject':False,
            'can_override_approve':False,
            'can_override_reject':False
        }
        if SalaryAdvanceSignatoryApprovalLayer.can_approve_or_reject(employee, obj):
            result['can_approve'] = True
            result['can_reject'] = True
        if SalaryAdvanceSignatoryLayer.is_employee_in_highest_layer(employee, employee.employee_company):
            result['can_override_approve'] = True
            result['can_override_reject'] = True
            if obj.status == 'APPROVED':
                result['can_override_approve'] = False
            if obj.status == 'REJECTEd':
                result['can_override_reject'] = False
        return result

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
        """Validate recovery installments is positive"""
        if value <= 0:
            raise serializers.ValidationError("Recovery installments must be greater than zero.")
        return value

    def validate_advance_date(self, value):
        """Validate advance date is not in the future"""
        if value > timezone.now().date():
            raise serializers.ValidationError("Advance date cannot be in the future.")
        return value

    def validate_recovery_start_period(self, value):
        """Validate recovery start period"""
        if not value:
            raise serializers.ValidationError("Recovery start period is required.")

        # Check if the pay period is not closed/finalized
        if value.status in ['CLOSED', 'FINALIZED']:
            raise serializers.ValidationError("Cannot set recovery for a closed or finalized pay period.")

        return value
    
    def validate(self, data):
        if not self.instance:
            employee = data.get('employee')
            if SalaryAdvance.objects.filter(employee=employee, status='PENDING').exists():
                raise serializers.ValidationError('Pending Advance already exists')
            if SalaryAdvance.objects.filter(employee=employee, status__in=['APPROVED', 'PAID']).exists():
                raise serializers.ValidationError(
                    'Employee already has an approved or paid advance. Cannot create a new advance until it is fully recovered or cancelled.'
                )
        return data

    # def validate(self, data):
    #     """Cross-field validation"""
    #     advance_date = data.get('advance_date')
    #     recovery_start_period = data.get('recovery_start_period')

    #     if advance_date and recovery_start_period:
    #         # Recovery should start from a period after advance date
    #         if recovery_start_period.start_date <= advance_date:
    #             raise serializers.ValidationError({
    #                 'recovery_start_period': 'Recovery period should start after the advance date.'
    #             })

    #     return data

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return {
                'employee_id':employee.employee_id,
                'employee_full_name':employee.employee_full_name(),
                'company_name':employee.employee_company.name,
                'designation':employee.employee_designation.title,
                'department':employee.employee_department.name
            }

    def to_internal_value(self, data):
        request = self.context.get('request')
        if not request.data.get('employee'):
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.data.get('employee'))
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)


    def get_approvals(self, obj):
        approval_layers = []
        
        all_approval_layers = obj.approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers

    def get_advance_breakdown(self, obj):
        today = timezone.now().date()
        company = obj.employee.employee_company

        current_pay_period = PayPeriod.objects.filter(
            company=company, start_date__lte=today, end_date__gte=today
        ).first()
        if not current_pay_period:
            current_pay_period = PayPeriod.objects.filter(
                company=company, start_date__gt=today
            ).order_by('start_date').first()

        paid_in_past_periods = Decimal('0.00')
        paid_in_current_period = Decimal('0.00')
        installments_paid = 0

        for recovery in obj.recoveries.all():
            installments_paid += 1
            if current_pay_period and recovery.pay_period_id == current_pay_period.id:
                paid_in_current_period += recovery.amount_recovered
            else:
                paid_in_past_periods += recovery.amount_recovered

        installments_remaining = max(obj.recovery_installments - installments_paid, 0)

        if (obj.status in ['APPROVED', 'PAID'] and obj.remaining_balance > 0
                and paid_in_current_period <= 0 and installments_remaining > 0):
            due_in_current_period = min(obj.installment_amount, obj.remaining_balance)
            installments_remaining -= 1
        else:
            due_in_current_period = Decimal('0.00')

        remaining_after_current = obj.remaining_balance - due_in_current_period
        if remaining_after_current < 0:
            remaining_after_current = Decimal('0.00')

        future_periods_breakdown = []
        remaining = remaining_after_current
        if remaining > 0 and installments_remaining > 0 and current_pay_period:
            future_periods = PayPeriod.objects.filter(
                company=company, start_date__gt=current_pay_period.start_date
            ).order_by('start_date')[:installments_remaining]

            for index, period in enumerate(future_periods, start=1):
                is_last_installment = index == installments_remaining
                amount_due = remaining if is_last_installment else min(obj.installment_amount, remaining)
                future_periods_breakdown.append({
                    'id': period.id,
                    'name': period.period_name,
                    'amount_due': amount_due,
                })
                remaining -= amount_due

        return {
            'paid_in_past_periods': paid_in_past_periods,
            'current_period': {
                'id': current_pay_period.id if current_pay_period else None,
                'name': current_pay_period.period_name if current_pay_period else None,
                'already_paid': paid_in_current_period,
                'due_amount': due_in_current_period,
            },
            'remaining_in_future_periods': {
                'total': remaining_after_current,
                'unscheduled': remaining,
                'periods': future_periods_breakdown,
            },
        }

class SalaryAdvanceListSerializer(serializers.ModelSerializer):
    """Simplified serializer for list views"""

    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.SerializerMethodField(read_only=True)
    recovery_period_name = serializers.CharField(source='recovery_start_period.period_name', read_only=True)

    class Meta:
        model = SalaryAdvance
        fields = [
            'id', 'employee_id', 'employee_name', 'advance_amount',
            'advance_date', 'recovery_period_name', 'recovery_installments',
            'total_recovered', 'remaining_balance', 'status', 'created_at',
        ]

    def get_employee_name(self, obj):
        """Get employee's full name"""
        if obj.employee:
            return obj.employee.employee_full_name()

    def to_internal_value(self, data):
        request = self.context.get('request')
        if not request.data.get('employee'):
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.data.get('employee'))
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)

class SalaryAdvanceApprovalSerializer(serializers.ModelSerializer):
    """Serializer for salary advance approval operations"""

    class Meta:
        model = SalaryAdvance
        fields = ['id', 'status', 'approved_by', 'approved_at', 'remarks']
        read_only_fields = ['id', 'approved_at']

    def validate_status(self, value):
        """Validate status transitions"""
        if self.instance:
            current_status = self.instance.status

            # Define valid status transitions
            valid_transitions = {
                'PENDING': ['APPROVED', 'REJECTED', 'CANCELLED'],
                'APPROVED': ['PAID', 'CANCELLED'],
                'PAID': ['RECOVERED'],
                'REJECTED': [],
                'RECOVERED': [],
                'CANCELLED': []
            }

            if value not in valid_transitions.get(current_status, []):
                raise serializers.ValidationError(
                    f"Cannot change status from {current_status} to {value}."
                )

        return value

    def validate(self, data):
        """Cross-field validation for approval"""
        status = data.get('status')
        approved_by = data.get('approved_by')

        if status == 'APPROVED' and not approved_by:
            raise serializers.ValidationError({
                'approved_by': 'Approver is required when approving an advance.'
            })

        return data

    def update(self, instance, validated_data):
        """Custom update to handle approval timestamp"""
        if validated_data.get('status') == 'APPROVED' and instance.status != 'APPROVED':
            validated_data['approved_at'] = timezone.now()

        return super().update(instance, validated_data)
    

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
            instance.remaining_balance = instance.advance_amount - instance.total_recovered

            # Update status if fully recovered
            if instance.remaining_balance <= 0:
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
    location_names = serializers.SerializerMethodField(read_only=True)
    apply_rebate_for_employees = serializers.SerializerMethodField()
    skip_loan_for_employees = serializers.SerializerMethodField()

    class Meta:
        model = PayrollRun
        fields = [
            'id', 'company', 'company_name', 'location', 'location_names',
            'pay_period', 'fiscal_start_year','fiscal_end_year','pay_period_name', 'run_name', 'total_employees', 
            'total_gross_pay', 'total_deductions', 'total_net_pay', 'status', 
            'calculation_started_at', 'calculation_completed_at', 'approved_at', 
            'include_overtime','include_bonuses','include_loans','include_advances',
            'override_rebate_requirement','apply_rebate_for_employees','skip_loan_for_employee','skip_loan_for_employees',
            'finalized_at', 'approved_by', 'approved_by_name', 'notes', 
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id'
        ]
    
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

    def get_location_names(self, obj):
        """Get comma-separated location names"""
        return ", ".join([loc.name for loc in obj.location.all()])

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
    employee_working_location = serializers.CharField(source='employee.employee_working_location', read_only=True)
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
        return f"{obj.employee.employee_working_location}"
    
    def get_payroll_run(self,obj):
        if obj.payroll_run:
            return obj.payroll_run.pay_period.period_name
        else:
            return None

    
class PayrollRecordSerializer(serializers.ModelSerializer):
    """Serializer for PayrollRecord model"""

    employee_name = serializers.SerializerMethodField()
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_working_location = serializers.CharField(source='employee.employee_working_location', read_only=True)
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

    class Meta:
        model = PayrollRecord
        fields = [
            'id', 'payroll_run', 'employee', 'employee_name', 'employee_id_display',
            'employee_working_location','employee_department','employee_designation','employee_joining_date','total_days_in_the_month',
            'allowances','overtime','overtime_hours','bonuses','base_salary','days_worked','days_present','days_absent',
            'days_late','days_half_day','days_on_leave','weekly_holidays','special_holidays','total_holidays',
            'leave','total_allowances','benefits','gross_salary','attendance_deductions','total_income',
            'advance_deductions','loan_deductions','tax_deductions','regular_deductions','outstanding_deductions',
            'total','net_salary','outstanding_deductions_for_current_month','remarks','total_deductions','total_working_days','remaining_amount_after_company_tax_policy',
            'outstanding_items','original_regular_deductions','original_loan_deductions','original_advance_deductions','original_attendance_deductions',
            'original_tax_deductions','original_outstanding_deductions_for_current_month',
            'is_paid','payment_date', 'line_items', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'created_at', 'updated_at'
        ]
    def get_employee_department(self,obj):
        if obj:
            return obj.employee.employee_department.name if obj.employee.employee_department else ''

    def get_employee_designation(self,obj):
        if obj:
            return obj.employee.employee_designation.title if obj.employee.employee_designation else ''
        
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
        #due to circular import issue, need to import here
        from service_payroll.utils.utils_payroll import PayrollRunExportUtils
        return PayrollRunExportUtils.generate_total(obj.advance_deductions) + PayrollRunExportUtils.generate_total(obj.loan_deductions) + PayrollRunExportUtils.generate_total(obj.tax_deductions) + PayrollRunExportUtils.generate_total(obj.regular_deductions) + PayrollRunExportUtils.generate_total(obj.outstanding_deductions)
    
    def get_leave(self,obj):
        from service_leave_management.models import CompanyLeavePolicy,LeaveRequest
        leave = {}
        if obj:
            all_leave_categories = CompanyLeavePolicy.objects.filter(company=obj.employee.employee_company)
            for _ in all_leave_categories:
                if _.leave_type not in leave:
                    leave[_.leave_type] = 0
            employee_leaves = LeaveRequest.objects.filter(employee=obj.employee,leave_start_date__gte=obj.payroll_run.pay_period.start_date,leave_end_date__lte=obj.payroll_run.pay_period.end_date,
                                                        status='Approved')
            for _ in employee_leaves:
                leave[_.leave_policy.leave_type] += _.leave_days
        return leave
    
    def get_benefits(self,obj):
        return obj.total_allowances
        
    def get_line_items(self, obj):
        items = obj.line_items.all().order_by('created_at')  # ascending
        return PayrollLineItemSerializer(items, many=True).data
    
    def get_overtime_hours(self,obj):
        if obj.overtime_hours and obj.overtime_hours > 0:
            return obj.overtime_hours
        else:
            return 0
        
    def get_outstanding_items(self,obj):
        employee = obj.employee
        payroll_run = obj.payroll_run

        records = OutstandingDeductions.objects.filter(employee=employee)
        serializer = OutstandingDeductionsSerializer(records,many=True)
        return serializer.data

    def get_employee_name(self, obj):
        return f"{obj.employee.employee_full_name()}"
    
    def get_employee_working_location(self, obj):
        return f"{obj.employee.employee_working_location}"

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
            'department': obj.employee.employee_department.name if obj.employee.employee_department else None,
            'designation': obj.employee.employee_designation.title if obj.employee.employee_designation else None,
        }


class PaymentMethodSerializer(serializers.ModelSerializer):
    """Serializer for PaymentMethod model"""

    employee_name = serializers.SerializerMethodField()
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    method_type_display = serializers.CharField(source='get_method_type_display', read_only=True)

    class Meta:
        model = PaymentMethod
        fields = [
            'id', 'employee', 'employee_name', 'employee_id_display',
            'method_type', 'method_type_display', 'credentials',
            'is_primary', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_employee_name(self, obj):
        return f"{obj.employee.employee_first_name} {obj.employee.employee_last_name}"

    def validate(self, data):
        employee = data.get('employee', getattr(self.instance, 'employee', None))
        is_primary = data.get('is_primary', False)
        method_type = data.get('method_type')
        credentials = data.get('credentials', {})

        # Validate primary payment method uniqueness
        if is_primary and employee:
            existing_primary = PaymentMethod.objects.filter(
                employee=employee, is_primary=True
            ).exclude(pk=getattr(self.instance, 'pk', None))

            if existing_primary.exists():
                raise serializers.ValidationError(
                    "Employee already has a primary payment method. Please set it to non-primary first."
                )

        # Validate credentials based on method type
        required_fields = {
            'BANK': ['bank_name', 'branch_name', 'account_number', 'routing_number', 'swift_code'],
            'MOBILE': ['mobile_number', 'mobile_money_provider'],
            'CHEQUE': ['cheque_number', 'bank_name'],
            'E_WALLET': ['wallet_id', 'provider_name'],
        }

        if method_type in required_fields:
            missing_fields = [field for field in required_fields[method_type] if not credentials.get(field)]
            if missing_fields:
                raise serializers.ValidationError(
                    f"For {method_type} payment method, the following fields are required: {', '.join(missing_fields)}"
                )

        return data


class PayrollRunListSerializer(serializers.ModelSerializer):
    """Simple serializer for listing payroll runs"""

    company_name = serializers.CharField(source='company.name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    location_names = serializers.SerializerMethodField(read_only=True)
    location_count = serializers.SerializerMethodField(read_only=True)
    apply_rebate_for_employees = serializers.SerializerMethodField()
    skip_loan_for_employees = serializers.SerializerMethodField()

    class Meta:
        model = PayrollRun
        fields = [
            'id', 'company', 'company_name', 'location', 'location_names', 
            'location_count', 'pay_period', 'fiscal_start_year','fiscal_end_year','pay_period_name', 'run_name', 
            'status', 'status_display', 'total_employees', 'total_net_pay', 
            'override_rebate_requirement','apply_rebate_for_employees','skip_loan_for_employee','skip_loan_for_employees',
            'include_overtime','include_bonuses','include_loans','include_advances',
            'created_at'
        ]
    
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
    """Serializer for payroll summary data"""

    total_employees = serializers.IntegerField()
    total_gross_pay = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_net_pay = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_allowances = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_overtime = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_bonuses = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_loan_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_advance_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_tax_deductions = serializers.DecimalField(max_digits=18, decimal_places=2)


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
        
class SalaryAdvanceSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_count = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryAdvanceSignatoryLayer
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
    
    def validate(self, attrs):
        """Validate before save - check layer uniqueness"""
        company = attrs.get('company')
        signatory_layer = attrs.get('signatory_layer')
        
        instance = self.instance
        
        if SalaryAdvanceSignatoryLayer.objects.filter(
            company=company,
            signatory_layer=signatory_layer
        ).exclude(pk=instance.pk if instance else None).exists():
            raise serializers.ValidationError({
                'signatory_layer': f"A signatory layer with number {signatory_layer} already exists for this company."
            })
        
        existing_layers = SalaryAdvanceSignatoryLayer.objects.filter(
            company=company
        ).exclude(pk=instance.pk if instance else None).order_by('signatory_layer')

        if existing_layers.exists():
            existing_layer_numbers = list(existing_layers.values_list('signatory_layer', flat=True))
            
            # If this is not the first layer, check sequential order
            if signatory_layer != 1:
                expected_layer = max(existing_layer_numbers) + 1
                if signatory_layer != expected_layer and signatory_layer not in existing_layer_numbers:
                    raise serializers.ValidationError({
                        'signatory_layer': f"Signatory layer must be sequential. Expected layer {expected_layer}, but got {signatory_layer}."
                    })
        
        return attrs
    
    def validate_employees_not_in_other_layers(self, employees):
        """Validate that employees are not in other layers"""
        for employee in employees:
            existing_layers = SalaryAdvanceSignatoryLayer.objects.filter(
                company=self.company,
                signatory=employee
            ).exclude(pk=self.pk)
            
            if existing_layers.exists():
                from django.core.exceptions import ValidationError
                raise ValidationError(
                    f"Employee {employee} is already assigned to another signatory layer for this company."
                )

class SalaryAdvanceSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='salary_advance.employee.employee_company.name', read_only=True)
    signatory_layer_number = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    line_manager_details = serializers.SerializerMethodField()
    department_head_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='salary_advance.status', read_only=True)
    action_by = serializers.SerializerMethodField()
    salary_advance_details = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryAdvanceSignatoryApprovalLayer
        fields = ['id', 'salary_advance',
                 'company_name', 'signatory', 'signatory_layer_number', 'salary_advance_details',
                 'layer_type', 'layer_order',
                 'signatory_details', 'line_manager_details', 'department_head_details',
                 'approvals', 'status', 'status_display', 'comments', 'action_by',
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_signatory_layer_number(self, obj):
        if obj.signatory:
            return obj.signatory.signatory_layer
        return None

    def get_salary_advance_details(self, obj):
        return {
            "employee_id": obj.salary_advance.employee.employee_id,
            "employee_full_name": obj.salary_advance.employee.employee_full_name(),
            "advance_amount": obj.salary_advance.advance_amount,
            "advance_date": obj.salary_advance.advance_date,
            "total_recovered": obj.salary_advance.total_recovered,
            "remaining_balance": obj.salary_advance.remaining_balance,
            "reason": obj.salary_advance.reason,
            "remarks": obj.salary_advance.remarks,
            "final_status": obj.salary_advance.status
        }
    
    def get_signatory_details(self, obj):
        if obj.layer_type == 'SIGNATORY' and obj.signatory:
            return [
                {
                    'employee_id': emp.employee_id,
                    'name': emp.employee_full_name(),
                    'designation': emp.employee_designation.title if emp.employee_designation else None
                }
                for emp in obj.signatory.signatory.all()
            ]
        return []
    
    def get_line_manager_details(self, obj):
        if obj.layer_type == 'LINE_MANAGER' and obj.line_manager_lead:
            return {
                'employee_id': obj.line_manager_lead.employee_id,
                'name': obj.line_manager_lead.employee_full_name(),
                'designation': obj.line_manager_lead.employee_designation.title if obj.line_manager_lead.employee_designation else None
            }
        return None
    
    def get_department_head_details(self, obj):
        if obj.layer_type == 'DEPARTMENT_HEAD' and obj.department_lead:
            return {
                'employee_id': obj.department_lead.employee_id,
                'name': obj.department_lead.employee_full_name(),
                'designation': obj.department_lead.employee_designation.title if obj.department_lead.employee_designation else None
            }
        return None
    
    def get_action_by(self, obj):
        if obj.action_by:
            return f"{obj.action_by.employee_id} - {obj.action_by.employee_full_name()}"
        return None
        
    def get_approvals(self, obj):
        """Get detailed approval information with all signatories in each layer"""
        approval_layers = []
        
        all_approval_layers = obj.salary_advance.approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                # Get all line managers at this layer
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                # Check if all are bypassed
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                # Get all department heads at this layer
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers
    

class LoanSettingsSerializer(serializers.ModelSerializer):

    class Meta:
        model = LoanSettings
        fields = '__all__'

    def validate(self, data):
        company = data.get('company')

        qs = LoanSettings.objects.filter(company=company)
        if self.instance:
            qs = qs.exclude(id=self.instance.id)

        if qs.exists():
            raise ValidationError("Loan settings for this company already exist.")

        return data
    

class LoanSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_count = serializers.SerializerMethodField()
    
    class Meta:
        model = LoanSignatoryLayer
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
    
    def validate(self, attrs):
        """Validate before save - check layer uniqueness"""
        company = attrs.get('company')
        signatory_layer = attrs.get('signatory_layer')
        
        instance = self.instance
        
        if LoanSignatoryLayer.objects.filter(
            company=company,
            signatory_layer=signatory_layer
        ).exclude(pk=instance.pk if instance else None).exists():
            raise serializers.ValidationError({
                'signatory_layer': f"A signatory layer with number {signatory_layer} already exists for this company."
            })
        
        existing_layers = LoanSignatoryLayer.objects.filter(
            company=company
        ).exclude(pk=instance.pk if instance else None).order_by('signatory_layer')

        if existing_layers.exists():
            existing_layer_numbers = list(existing_layers.values_list('signatory_layer', flat=True))
            
            # If this is not the first layer, check sequential order
            if signatory_layer != 1:
                expected_layer = max(existing_layer_numbers) + 1
                if signatory_layer != expected_layer and signatory_layer not in existing_layer_numbers:
                    raise serializers.ValidationError({
                        'signatory_layer': f"Signatory layer must be sequential. Expected layer {expected_layer}, but got {signatory_layer}."
                    })
        
        return attrs
    
    def validate_employees_not_in_other_layers(self, employees):
        """Validate that employees are not in other layers"""
        for employee in employees:
            existing_layers = LoanSignatoryLayer.objects.filter(
                company=self.company,
                signatory=employee
            ).exclude(pk=self.pk)
            
            if existing_layers.exists():
                from django.core.exceptions import ValidationError
                raise ValidationError(
                    f"Employee {employee} is already assigned to another signatory layer for this company."
                )

class LoanSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='loan.employee.employee_company.name', read_only=True)
    signatory_layer_number = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    line_manager_details = serializers.SerializerMethodField()
    department_head_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='loan.status', read_only=True)
    action_by = serializers.SerializerMethodField()
    loan_details = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    
    class Meta:
        model = LoanSignatoryApprovalLayer
        fields = ['id', 'loan',
                 'company_name', 'signatory', 'signatory_layer_number', 'loan_details',
                 'layer_type', 'layer_order',
                 'signatory_details', 'line_manager_details', 'department_head_details',
                 'approvals', 'status', 'status_display', 'comments', 'action_by',
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_signatory_layer_number(self, obj):
        if obj.signatory:
            return obj.signatory.signatory_layer
        return None

    def get_loan_details(self, obj):
        return {
            "employee_id": obj.loan.employee.employee_id,
            "employee_full_name": obj.loan.employee.employee_full_name(),
            "loan_amount": obj.loan.loan_amount,
            "loan_date": obj.loan.loan_date,
            "total_paid": obj.loan.total_paid,
            "remaining_balance": obj.loan.remaining_balance,
            "remarks": obj.loan.remarks,
            "final_status": obj.loan.status
        }
    
    def get_signatory_details(self, obj):
        if obj.layer_type == 'SIGNATORY' and obj.signatory:
            return [
                {
                    'employee_id': emp.employee_id,
                    'name': emp.employee_full_name(),
                    'designation': emp.employee_designation.title if emp.employee_designation else None
                }
                for emp in obj.signatory.signatory.all()
            ]
        return []
    
    def get_line_manager_details(self, obj):
        if obj.layer_type == 'LINE_MANAGER' and obj.line_manager_lead:
            return {
                'employee_id': obj.line_manager_lead.employee_id,
                'name': obj.line_manager_lead.employee_full_name(),
                'designation': obj.line_manager_lead.employee_designation.title if obj.line_manager_lead.employee_designation else None
            }
        return None
    
    def get_department_head_details(self, obj):
        if obj.layer_type == 'DEPARTMENT_HEAD' and obj.department_lead:
            return {
                'employee_id': obj.department_lead.employee_id,
                'name': obj.department_lead.employee_full_name(),
                'designation': obj.department_lead.employee_designation.title if obj.department_lead.employee_designation else None
            }
        return None
    
    def get_action_by(self, obj):
        if obj.action_by:
            return f"{obj.action_by.employee_id} - {obj.action_by.employee_full_name()}"
        return None
        
    def get_approvals(self, obj):
        """Get detailed approval information with all signatories in each layer"""
        approval_layers = []
        
        all_approval_layers = obj.loan.loan_approval_layers.all().order_by('layer_order', 'pk')
        
        # Group by layer_order and layer_type
        processed_layers = set()
        
        for approval_layer in all_approval_layers:
            layer_key = (approval_layer.layer_order, approval_layer.layer_type)
            
            if layer_key in processed_layers:
                continue
            
            processed_layers.add(layer_key)
            
            if approval_layer.layer_type == 'LINE_MANAGER':
                # Get all line managers at this layer
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='LINE_MANAGER'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for lm_layer in same_level_layers:
                    if lm_layer.line_manager_lead:
                        signatories.append({
                            'employee_id': lm_layer.line_manager_lead.employee_id,
                            'employee_name': lm_layer.line_manager_lead.employee_full_name(),
                            'designation': lm_layer.line_manager_lead.employee_designation.title if lm_layer.line_manager_lead.employee_designation else None,
                        })
                    
                    if lm_layer.status in ['Approved', 'Rejected']:
                        layer_status = lm_layer.status
                        comments = lm_layer.comments
                        action_date = lm_layer.updated_at
                        if lm_layer.action_by:
                            action_by_data = {
                                'employee_id': lm_layer.action_by.employee_id,
                                'employee_name': lm_layer.action_by.employee_full_name(),
                                'designation': lm_layer.action_by.employee_designation.title if lm_layer.action_by.employee_designation else None,
                            }
                
                # Check if all are bypassed
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            elif approval_layer.layer_type == 'DEPARTMENT_HEAD':
                # Get all department heads at this layer
                same_level_layers = all_approval_layers.filter(
                    layer_order=approval_layer.layer_order,
                    layer_type='DEPARTMENT_HEAD'
                )
                
                signatories = []
                action_by_data = None
                layer_status = 'Pending'
                comments = {}
                action_date = None
                
                for dh_layer in same_level_layers:
                    if dh_layer.department_lead:
                        signatories.append({
                            'employee_id': dh_layer.department_lead.employee_id,
                            'employee_name': dh_layer.department_lead.employee_full_name(),
                            'designation': dh_layer.department_lead.employee_designation.title if dh_layer.department_lead.employee_designation else None,
                        })
                    
                    if dh_layer.status in ['Approved', 'Rejected']:
                        layer_status = dh_layer.status
                        comments = dh_layer.comments
                        action_date = dh_layer.updated_at
                        if dh_layer.action_by:
                            action_by_data = {
                                'employee_id': dh_layer.action_by.employee_id,
                                'employee_name': dh_layer.action_by.employee_full_name(),
                                'designation': dh_layer.action_by.employee_designation.title if dh_layer.action_by.employee_designation else None,
                            }
                
                if all(l.status == 'Bypassed' for l in same_level_layers):
                    layer_status = 'Bypassed'
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_order': approval_layer.layer_order,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'action_by': action_by_data,
                    'comments': comments,
                    'action_date': action_date,
                })
                
            else:  # SIGNATORY
                if not approval_layer.signatory:
                    continue
                    
                signatories = []
                all_layer_signatories = approval_layer.signatory.signatory.all()
                
                for signatory_employee in all_layer_signatories:
                    signatories.append({
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                    })
                
                action_by_data = None
                if approval_layer.action_by:
                    action_by_data = {
                        'employee_id': approval_layer.action_by.employee_id,
                        'employee_name': approval_layer.action_by.employee_full_name(),
                        'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                    }
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_order': approval_layer.layer_order,
                    'layer_number': approval_layer.signatory.signatory_layer,
                    'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': approval_layer.status,
                    'action_by': action_by_data,
                    'comments': approval_layer.comments,
                    'action_date': approval_layer.updated_at,
                })
        
        return approval_layers