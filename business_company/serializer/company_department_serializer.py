from rest_framework import serializers
from ..models import CompanyDepartment, DepartmentType, CompanyLocation, Company


WRITABLE_FIELDS = [
    'company',
    'location',
    'name',
    'department_type',
    'description',
    'parent_department',
    'department_id_prefix',
]


class DepartmentValidationMixin:
    """Shared field-level validation for the write serializers."""

    def validate_name(self, value):
        return value.strip()

    def validate_department_id_prefix(self, value):
        value = str(value).strip()
        if not value.isdigit():
            raise serializers.ValidationError("Department ID prefix must be a positive integer.")
        return value


class CompanyDepartmentListSerializer(serializers.ModelSerializer):
    """Lightweight payload for list endpoints."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_name = serializers.StringRelatedField(source='location', read_only=True)
    parent_department_name = serializers.StringRelatedField(source='parent_department', read_only=True)
    department_type_names = serializers.SlugRelatedField(
        source='department_type',
        many=True,
        read_only=True,
        slug_field='department_type'
    )

    class Meta:
        model = CompanyDepartment
        fields = [
            'id',
            'name',
            'department_code',
            'department_id_prefix',
            'company',
            'company_name',
            'location',
            'location_name',
            'parent_department',
            'parent_department_name',
            'department_type',
            'department_type_names',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields


class CompanyDepartmentDropdownSerializer(serializers.ModelSerializer):
    """Minimal payload for select inputs."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_name = serializers.StringRelatedField(source='location', read_only=True)

    class Meta:
        model = CompanyDepartment
        fields = ['id', 'name', 'department_code', 'company_name', 'location_name']
        read_only_fields = fields


class CompanyDepartmentDetailSerializer(serializers.ModelSerializer):
    """Full read-only representation for retrieve endpoints."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_name = serializers.StringRelatedField(source='location', read_only=True)
    parent_department_name = serializers.StringRelatedField(source='parent_department', read_only=True)
    department_type_names = serializers.SlugRelatedField(
        source='department_type',
        many=True,
        read_only=True,
        slug_field='department_type'
    )

    class Meta:
        model = CompanyDepartment
        fields = [
            'id',
            'name',
            'department_code',
            'department_id_prefix',
            'company',
            'company_name',
            'location',
            'location_name',
            'parent_department',
            'parent_department_name',
            'department_type',
            'department_type_names',
            'description',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields


class CompanyDepartmentCreateSerializer(DepartmentValidationMixin, serializers.ModelSerializer):
    """Write serializer for POST."""

    class Meta:
        model = CompanyDepartment
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']

    def to_representation(self, instance):
        return CompanyDepartmentDetailSerializer(instance, context=self.context).data


class CompanyDepartmentUpdateSerializer(DepartmentValidationMixin, serializers.ModelSerializer):
    """Write serializer for PUT/PATCH."""

    class Meta:
        model = CompanyDepartment
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']
        extra_kwargs = {
            'company': {'required': False},
            'name': {'required': False},
            'department_id_prefix': {'required': False},
        }

    def to_representation(self, instance):
        return CompanyDepartmentDetailSerializer(instance, context=self.context).data


class CompanyDepartmentBulkCreateSerializer(serializers.Serializer):
    departments = CompanyDepartmentCreateSerializer(many=True)

