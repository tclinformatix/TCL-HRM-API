from rest_framework import serializers
from business_company.serializers import CompanySerializer
from .models import *
from business_company.models import Company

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
            'round_to_nearest_cent',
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
            'tax_calculation_enabled',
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

from rest_framework import serializers
from django.core.exceptions import ValidationError
from .models import SalaryGrade
from business_company.models import Company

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