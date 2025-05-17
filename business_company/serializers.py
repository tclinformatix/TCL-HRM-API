from rest_framework import serializers
from .models import (
    Industry, CompanyGroup, Company, CompanyRelationship,
    CompanyDocument, ExternalContact, CompanyLocation,
    DepartmentType, CompanyDepartment, Designation
)

class IndustrySerializer(serializers.ModelSerializer):
    class Meta:
        model = Industry
        fields = '__all__'
        read_only_fields = ['id']

class CompanyGroupSerializer(serializers.ModelSerializer):
    company_count = serializers.ReadOnlyField()
    
    class Meta:
        model = CompanyGroup
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_count']

class CompanySerializer(serializers.ModelSerializer):
    is_sister_concern = serializers.ReadOnlyField()
    sister_companies = serializers.SerializerMethodField()
    company_group_name = serializers.StringRelatedField(source='company_group', read_only=True)
    industries_names = serializers.StringRelatedField(source='industries', many=True, read_only=True)
    
    class Meta:
        model = Company
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_sister_concern']
    
    def get_sister_companies(self, obj):
        return [{'id': company.id, 'name': company.name} for company in obj.sister_companies]
    
    def to_representation(self, instance):
        """Convert instance to JSON-serializable representation"""
        representation = super().to_representation(instance)
        # Convert Country field to string if present
        if 'country' in representation and representation['country'] is not None:
            representation['country'] = str(representation['country'])
            
        return representation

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
        if value < 0:
            raise serializers.ValidationError("Location ID prefix must be a positive integer.")
        return value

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