from rest_framework import serializers
from attendance.models import AttendanceSettings
from business_company.models import Company

class AttendanceSettingsSerializer(serializers.ModelSerializer):
    company = serializers.PrimaryKeyRelatedField(
        queryset=Company.objects.all()
    )
    tracking_methods = serializers.MultipleChoiceField(choices=AttendanceSettings.TRACKING_METHOD_CHOICES)
    working_days = serializers.MultipleChoiceField(choices=AttendanceSettings.DAY_CHOICES)

    WORKING_DAYS_ORDER = [
        'saturday', 'sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday'
    ]
    
    class Meta:
        model = AttendanceSettings
        fields = [
            'id', 
            'company', 
            'tracking_methods', 
            'working_days', 
            'standard_work_hours',
            'overtime_enabled', 
            'geolocation_required',
            'strict_attendance',
            'auto_lock_enabled',
            'lock_day_of_month',
            'week_start_date',
            'created_at', 
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def validate_standard_work_hours(self, value):
        """Validate that standard work hours are within a reasonable range."""
        if value < 1 or value > 24:
            raise serializers.ValidationError("Standard work hours must be between 1 and 24.")
        return value
    
    def validate(self, data):
        """Additional validation for combined fields."""
        if 'working_days' in data and not data['working_days']:
            raise serializers.ValidationError("At least one working day must be selected.")
        if 'tracking_methods' in data and not data['tracking_methods']:
            raise serializers.ValidationError("At least one tracking method must be selected.")

        company = data.get(
            'company',
            self.instance.company if self.instance else None
        )
        if self.instance is None:
            if AttendanceSettings.objects.filter(company=company).exists():
                raise serializers.ValidationError(
                    "Attendance Settings already exists for this company."
                )
        return data
    
    def to_representation(self, instance):
        rep = super().to_representation(instance)
        working_days_keys = rep.get('working_days', [])

        day_display_map = dict(AttendanceSettings.DAY_CHOICES)
        ordered_days = [day_display_map[k] for k in self.WORKING_DAYS_ORDER if k in working_days_keys]
        rep['working_days'] = ordered_days
        return rep