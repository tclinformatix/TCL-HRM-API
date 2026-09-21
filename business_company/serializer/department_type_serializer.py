from rest_framework import serializers
from ..models import DepartmentType

class DepartmentTypeSerializer(serializers.ModelSerializer):
    company_name = serializers.StringRelatedField(source='company', read_only=True)
    
    class Meta:
        model = DepartmentType
        fields = ['id','company','company_name','department_type','description','created_at','updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']