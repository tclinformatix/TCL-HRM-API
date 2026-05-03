from rest_framework import serializers
from .models import (
    EmployeeIDCreationSettings, Industry, CompanyGroup, Company, CompanyRelationship,
    CompanyDocument, ExternalContact, CompanyLocation,
    DepartmentType, CompanyDepartment, Designation,Holiday
)
import os

class IndustrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Industry
        fields = '__all__'
        read_only_fields = ['id']

class CompanyGroupSerializer(serializers.ModelSerializer):
    company_count = serializers.ReadOnlyField()
    logo_url = serializers.SerializerMethodField()
    big_logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()
    favicon_url = serializers.SerializerMethodField()

    class Meta:
        model = CompanyGroup
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_count']
    
    def update(self, instance, validated_data):
        logo_fields = [
            'logo',
            'big_logo',
            'small_logo',
            'favicon'
        ]
        for field_name in logo_fields:
            if field_name in validated_data and validated_data[field_name]:
                old_file = getattr(instance, field_name)
                if old_file:
                    old_file_path = old_file.path
                    if os.path.isfile(old_file_path):
                        try:
                            os.remove(old_file_path)
                        except OSError as e:
                            print(f"Error deleting old {field_name}: {e}")
        
        return super().update(instance, validated_data)

    def get_logo_url(self,obj):
        request = self.context.get('request')
        if obj.logo and request:
            return request.build_absolute_uri(obj.logo.url)
        else:
            return None
        
    def get_big_logo_url(self,obj):
        request = self.context.get('request')
        if obj.big_logo and request:
            return request.build_absolute_uri(obj.big_logo.url)
        else:
            return None

    def get_small_logo_url(self,obj):
        request = self.context.get('request')
        if obj.small_logo and request:
            return request.build_absolute_uri(obj.small_logo.url)
        else:
            return None
        
    def get_favicon_url(self,obj):
        request = self.context.get('request')
        if obj.favicon and request:
            return request.build_absolute_uri(obj.favicon.url)
        else:
            return None

class CompanySerializer(serializers.ModelSerializer):
    is_sister_concern = serializers.ReadOnlyField()
    sister_companies = serializers.SerializerMethodField()
    company_group_name = serializers.StringRelatedField(source='company_group', read_only=True)
    industries_names = serializers.StringRelatedField(source='industries', many=True, read_only=True)
    logo_url = serializers.SerializerMethodField()
    big_logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()
    favicon_url = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_sister_concern']

    def update(self, instance, validated_data):
        logo_fields = [
            'logo',
            'big_logo',
            'small_logo',
            'favicon'
        ]
        for field_name in logo_fields:
            if field_name in validated_data and validated_data[field_name]:
                old_file = getattr(instance, field_name)
                if old_file:
                    old_file_path = old_file.path
                    if os.path.isfile(old_file_path):
                        try:
                            os.remove(old_file_path)
                        except OSError as e:
                            print(f"Error deleting old {field_name}: {e}")
        
        return super().update(instance, validated_data)
    
    def get_sister_companies(self, obj):
        if obj.sister_companies:
            return [{'id': company.id, 'name': company.name} for company in obj.sister_companies]
        return []
    
    def to_representation(self, instance):
        """Convert instance to JSON-serializable representation"""
        representation = super().to_representation(instance)
        # Convert Country field to string if present
        if 'country' in representation and representation['country'] is not None:
            representation['country'] = str(representation['country'])
            
        return representation
    
    def get_logo_url(self,obj):
        request = self.context.get('request')
        if obj.logo and request:
            return request.build_absolute_uri(obj.logo.url)
        else:
            return None
        
    def get_big_logo_url(self,obj):
        request = self.context.get('request')
        if obj.big_logo and request:
            return request.build_absolute_uri(obj.big_logo.url)
        else:
            return None

    def get_small_logo_url(self,obj):
        request = self.context.get('request')
        if obj.small_logo and request:
            return request.build_absolute_uri(obj.small_logo.url)
        else:
            return None
        
    def get_favicon_url(self,obj):
        request = self.context.get('request')
        if obj.favicon and request:
            return request.build_absolute_uri(obj.favicon.url)
        else:
            return None
        
class CompanyListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = ['id','name','short_name']
        read_only_fields = ['id','name','short_name']
        

class CompanyRelationshipSerializer(serializers.ModelSerializer):
    from_company_name = serializers.StringRelatedField(source='from_company', read_only=True)
    to_company_name = serializers.StringRelatedField(source='to_company', read_only=True)
    
    class Meta:
        model = CompanyRelationship
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def validate(self, data):
        if data.get('from_company') == data.get('to_company'):
            raise serializers.ValidationError("A company cannot have a relationship with itself.")
        return data

class CompanyDocumentSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    
    class Meta:
        model = CompanyDocument
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

class ExternalContactSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    
    class Meta:
        model = ExternalContact
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

class CompanyLocationSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    
    class Meta:
        model = CompanyLocation
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def validate_location_id_prefix(self, value):
        if int(value) < 0:
            raise serializers.ValidationError("Location ID prefix must be a positive integer.")
        return value
    
class CompanyLocationListSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    class Meta:
        model = CompanyLocation
        fields = ['id','company_name','name']
    

class DepartmentTypeSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    
    class Meta:
        model = DepartmentType
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

class CompanyDepartmentSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_name = serializers.StringRelatedField(source='location', read_only=True)
    parent_department_name = serializers.StringRelatedField(source='parent_department', read_only=True)
    department_type_names = serializers.StringRelatedField(source='department_type', many=True, read_only=True)
    
    class Meta:
        model = CompanyDepartment
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

class CompanyDepartmentListSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_name = serializers.StringRelatedField(source='location', read_only=True)
    
    class Meta:
        model = CompanyDepartment
        fields = ['id','company_name','location_name','name']

class DesignationSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    department_name = serializers.StringRelatedField(source='department', read_only=True)
    
    class Meta:
        model = Designation
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def validate_designation_weight(self, value):
        if value < 0:
            raise serializers.ValidationError("Designation weight must be non-negative.")
        return value
    
class DesignationListSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    department_name = serializers.StringRelatedField(source='department', read_only=True)
    
    class Meta:
        model = Designation
        fields = ['id','company_name','department_name','title']
    
    
class EmployeeIDCreationSettingsSerializer(serializers.ModelSerializer):
    """Simple serializer for Employee ID Creation Settings"""
    
    # Just add company name for display
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = EmployeeIDCreationSettings
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def validate_id_format(self, value):
        """Ensure ID format has required placeholder"""
        if '{id_number}' not in value:
            raise serializers.ValidationError("ID format must contain {id_number}")
        return value

class HolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = Holiday
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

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