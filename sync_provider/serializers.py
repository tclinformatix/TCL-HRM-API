from rest_framework import serializers
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation


class CompanySerializer(serializers.ModelSerializer):
    """
    Serialize Company data for sync
    Only include fields needed by ERP or that might be useful
    """
    class Meta:
        model = Company
        fields = [
            'id',  # This will be the reference_id in services
            'name',
            'legal_name',
            'trading_name',
            'short_name',
            'company_type',
            'status',
            'email',
            'phone',
            'website',
            'address_line1',
            'address_line2',
            'city',
            'state_province',
            'country',
            'postal_code',
            'created_at',
            'updated_at',
        ]
    
    def to_representation(self, instance):
        """Convert instance to JSON-serializable representation"""
        representation = super().to_representation(instance)
        # Convert Country field to string if present
        if 'country' in representation and representation['country'] is not None:
            representation['country'] = str(representation['country'])
            
        return representation

class CompanyImageSerializer(serializers.ModelSerializer):
    """
    Serialize Company Image data for sync
    """
    logo_url = serializers.SerializerMethodField()
    big_logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = ['logo_url','big_logo_url','small_logo_url']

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


class CompanyLocationSerializer(serializers.ModelSerializer):
    """
    Serialize CompanyLocation data for sync
    """
    company_id = serializers.IntegerField(source='company.id')
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = CompanyLocation
        fields = [
            'id',  # This will be the reference_id in services
            'company_id',
            'company_name',
            'name',
            'location_type',
            'location_code',
            'location_id_prefix',
            'city',
            'state_province',
            'country',
            'is_active',
            'created_at',
            'updated_at',
        ]


class EmployeeSerializer(serializers.ModelSerializer):
    """
    Serialize Employee data for sync
    """
    employee_full_name = serializers.SerializerMethodField()
    company_id = serializers.IntegerField(source='employee_company.id', allow_null=True)
    company_name = serializers.CharField(source='employee_company.name', read_only=True, allow_null=True)
    appointment_location_id = serializers.IntegerField(
        source='employee_appointment_location.id', 
        allow_null=True
    )
    working_location_id = serializers.IntegerField(
        source='employee_working_location.id', 
        allow_null=True
    )

    employee_department_id = serializers.IntegerField(
        source='employee_department.id',
        allow_null=True
    )
    employee_department_name = serializers.CharField(
        source='employee_department.name',
        allow_null=True
    )

    employee_designation_id = serializers.IntegerField(
        source='employee_designation.id',
        allow_null=True
    )
    employee_designation_title = serializers.CharField(
        source='employee_designation.title',
        allow_null=True
    )
    
    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id',
            'employee_full_name',
            'employee_first_name',
            'employee_middle_name',
            'employee_last_name',
            'employee_status',
            'company_id',
            'company_name',
            'appointment_location_id',
            'working_location_id',
            'employee_hiring_date',
            'employee_joining_date',
            'employee_department_id',
            'employee_department_name',
            'employee_designation_id',
            'employee_designation_title'
        ]
    
    def get_employee_full_name(self, obj):
        """Use the model's method to get full name"""
        return obj.employee_full_name()