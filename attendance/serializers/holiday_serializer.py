from business_company.models import Holiday
from rest_framework import serializers

class HolidayListSerializer(serializers.ModelSerializer):
    company = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()

    class Meta:
        model = Holiday
        fields = [
            'id',
            'company',
            'location',
            'name',
            'date',
            'end_date',
            'created_by',
            'created_at'
        ]

    def get_company(self,obj):
        if obj.company:
            return {
                'id':obj.company.id,
                'name':obj.company.name
            }
        return {}

    def get_location(self,obj):
        if obj.location:
            return {
                'id':obj.location.id,
                'name':obj.location.name,
            }
        return {}

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name(),
                'employee_designation':obj.created_by.employee_designation.title if obj.created_by.employee_designation else None,
                'employee_department':obj.created_by.employee_department.name if obj.created_by.employee_department else None
            }
        return {}


class HolidaySerializer(serializers.ModelSerializer):
    company_info = serializers.SerializerMethodField()
    location_info = serializers.SerializerMethodField()
    created_by_info = serializers.SerializerMethodField()
    updated_by_info = serializers.SerializerMethodField()

    class Meta:
        model = Holiday
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

    def get_company_info(self,obj):
        if obj.company:
            return {
                'id':obj.company.id,
                'name':obj.company.name
            }
        return {}

    def get_location_info(self,obj):
        if obj.location:
            return {
                'id':obj.location.id,
                'name':obj.location.name,
            }
        return {}

    def get_created_by_info(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name(),
                'employee_designation':obj.created_by.employee_designation.title,
                'employee_department':obj.created_by.employee_department.name
            }
        return {}

    def get_updated_by_info(self,obj):
        if obj.updated_by:
            return {
                'employee_id':obj.updated_by.employee_id,
                'employee_full_name':obj.updated_by.employee_full_name(),
                'employee_designation':obj.updated_by.employee_designation.title,
                'employee_department':obj.updated_by.employee_department.name
            }
        return {}

    def validate(self, data):
        # Ensure only one recurring type is selected
        recurring_types = sum([
            1 if data.get('is_recurring_weekly', False) else 0,
            1 if data.get('is_recurring_monthly', False) else 0,
            1 if data.get('is_recurring_yearly', False) else 0
        ])
        
        if recurring_types > 1:
            raise serializers.ValidationError("Only one recurring type can be selected")
        
        # Date validation for various types
        if data.get('is_recurring_weekly', False):
            # For weekly holidays, date fields are optional
            # Skip non_working_days validation for create_holidays endpoint
            # This will be handled by the create_holidays action
            request = self.context.get('request')
            if request and request.path.endswith('/create-holidays/'):
                pass  # Skip validation, will be handled in the action
            # For other endpoints, validate non_working_days
            elif not data.get('non_working_days'):
                raise serializers.ValidationError("Non-working days must be specified for weekly recurring holidays")
        elif data.get('is_recurring_monthly', False) or data.get('is_recurring_yearly', False) or not any([
            data.get('is_recurring_weekly', False),
            data.get('is_recurring_monthly', False),
            data.get('is_recurring_yearly', False)
        ]):
            # For monthly, yearly, or non-recurring holidays, ensure date is provided
            if not data.get('date'):
                raise serializers.ValidationError("Date is required for non-weekly holidays")
                
        # Validate end_date is after date if both provided and not None
        if (data.get('date') and data.get('end_date') and 
            data['date'] is not None and data['end_date'] is not None and 
            data['end_date'] < data['date']):
            raise serializers.ValidationError("End date must be after start date")
            
        return data
    
    def to_representation(self, instance):
        representation = super().to_representation(instance)
        
        # Format non_working_days for better readability if present
        if instance.is_recurring_weekly and instance.non_working_days:
            days_list = [day.strip().capitalize() for day in instance.non_working_days.split(',')]
            representation['non_working_days_display'] = ', '.join(days_list)
            
        # Add a formatted display of the recurrence type
        if instance.is_recurring_weekly:
            representation['recurrence_display'] = f"Weekly (every {instance.recurring_weekly} week(s))"
        elif instance.is_recurring_monthly:
            representation['recurrence_display'] = f"Monthly (every {instance.recurring_monthly} month(s))"
        elif instance.is_recurring_yearly:
            representation['recurrence_display'] = f"Yearly (every {instance.recurring_yearly} year(s))"
        else:
            representation['recurrence_display'] = "Not recurring"
            
        return representation