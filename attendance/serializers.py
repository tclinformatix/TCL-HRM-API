from rest_framework import serializers
from business_company.serializers import *
from . models import *

class AttendanceSettingsSerializer(serializers.ModelSerializer):
    """
    Serializer for the AttendanceSettings model with comprehensive validation.

    """
    company = serializers.PrimaryKeyRelatedField(
        queryset=Company.objects.all(),
        write_only=True
    )
    
    class Meta:
        model = AttendanceSettings
        fields = [
            'id', 
            'company', 
            'tracking_methods', 
            'working_days', 
            'standard_work_hours',
            'grace_period_minutes', 
            'overtime_enabled', 
            'geolocation_required',
            'created_at', 
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def validate_standard_work_hours(self, value):
        """Validate that standard work hours are within a reasonable range."""
        if value < 1 or value > 24:
            raise serializers.ValidationError("Standard work hours must be between 1 and 24.")
        return value
    
    def validate_grace_period_minutes(self, value):
        """Validate that grace period is within allowed range."""
        if value < 0 or value > 120:
            raise serializers.ValidationError("Grace period must be between 0 and 120 minutes.")
        return value
    
    def validate(self, data):
        """Additional validation for combined fields."""
        if 'working_days' in data and not data['working_days']:
            raise serializers.ValidationError("At least one working day must be selected.")
        if 'tracking_methods' in data and not data['tracking_methods']:
            raise serializers.ValidationError("At least one tracking method must be selected.")
        return data
    


class WorkShiftSerializer(serializers.ModelSerializer):

    """
    Serializer for the WorkShift model with validation.
    """
    class Meta:
        model = WorkShift
        fields = [
            'company',
            'department',
            'location',
            'name',
            'start_time',
            'end_time',
            'break_duration_minutes',
            'flexible_hours',
            'grace_period_minutes',
            'is_night_shift',
            'created_at',
            'updated_at'
        ]
        
    def validate(self, data):
        """
        Validate the most critical WorkShift data constraints
        """
        if 'start_time' in data and 'end_time' in data:
            if data['start_time'] >= data['end_time']:
                raise serializers.ValidationError("End time must be after start time")
        if 'break_duration_minutes' in data and data['break_duration_minutes'] < 0:
            raise serializers.ValidationError("Break duration cannot be negative")
            
        if 'grace_period_minutes' in data and data['grace_period_minutes'] < 0:
            raise serializers.ValidationError("Grace period cannot be negative")
            
        return data