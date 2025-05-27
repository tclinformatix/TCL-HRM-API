from rest_framework import serializers
from .models import PayrollSettings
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