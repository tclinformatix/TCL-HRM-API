from rest_framework import serializers
from ..models import Designation, Company


WRITABLE_FIELDS = [
    'company',
    'title',
    'description',
    'designation_weight',
    'is_management',
    'is_executive',
]


class DesignationValidationMixin:
    """Shared field-level validation for Designation write serializers."""

    def validate_title(self, value):
        val = value.strip()
        if not val:
            raise serializers.ValidationError("Designation title cannot be empty.")
        return val

    def validate_designation_weight(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Designation weight must be a non-negative integer.")
        return value


class CompanyDesignationListSerializer(serializers.ModelSerializer):
    """Lightweight payload for Designation list endpoints."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    employee_count = serializers.SerializerMethodField()

    class Meta:
        model = Designation
        fields = [
            'id',
            'title',
            'designation_code',
            'designation_weight',
            'is_management',
            'is_executive',
            'description',
            'company',
            'company_name',
            'employee_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_employee_count(self, obj):
        from employee.models import EmployeeBasicInformation
        return EmployeeBasicInformation.objects.filter(employee_designation=obj).count()


class CompanyDesignationDropdownSerializer(serializers.ModelSerializer):
    """Minimal payload for Designation select inputs."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)

    class Meta:
        model = Designation
        fields = [
            'id',
            'title',
            'designation_code',
            'company_name',
            'designation_weight',
            'is_management',
            'is_executive',
        ]
        read_only_fields = fields


class CompanyDesignationDetailSerializer(serializers.ModelSerializer):
    """Full representation for Designation retrieve endpoints with assigned employee details."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    employee_count = serializers.SerializerMethodField()
    employees = serializers.SerializerMethodField()

    class Meta:
        model = Designation
        fields = [
            'id',
            'title',
            'designation_code',
            'designation_weight',
            'is_management',
            'is_executive',
            'description',
            'company',
            'company_name',
            'employee_count',
            'employees',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_employee_count(self, obj):
        from employee.models import EmployeeBasicInformation
        return EmployeeBasicInformation.objects.filter(employee_designation=obj).count()

    def get_employees(self, obj):
        from employee.models import EmployeeBasicInformation
        employees = EmployeeBasicInformation.objects.filter(
            employee_designation=obj,
            employee_status='Active'
        ).select_related(
            'employee_department',
            'employee_working_location'
        ).order_by('employee_id')

        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'first_name': emp.employee_first_name,
                'last_name': emp.employee_last_name,
                'status': emp.employee_status,
                'department': {
                    'id': emp.employee_department.id,
                    'name': emp.employee_department.name,
                } if emp.employee_department else None,
                'working_location': {
                    'id': emp.employee_working_location.id,
                    'name': emp.employee_working_location.name,
                } if emp.employee_working_location else None,
                'joining_date': emp.employee_joining_date,
            }
            for emp in employees
        ]


class CompanyDesignationCreateSerializer(DesignationValidationMixin, serializers.ModelSerializer):
    """Write serializer for creating a single designation."""

    class Meta:
        model = Designation
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']

    def to_representation(self, instance):
        return CompanyDesignationDetailSerializer(instance, context=self.context).data


class CompanyDesignationUpdateSerializer(DesignationValidationMixin, serializers.ModelSerializer):
    """Write serializer for updating an existing designation."""

    class Meta:
        model = Designation
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']
        extra_kwargs = {
            'company': {'required': False},
            'title': {'required': False},
            'designation_weight': {'required': False},
            'is_management': {'required': False},
            'is_executive': {'required': False},
        }

    def to_representation(self, instance):
        return CompanyDesignationDetailSerializer(instance, context=self.context).data


class CompanyDesignationBulkCreateSerializer(serializers.Serializer):
    """Serializer for bulk creation of designations."""
    designations = CompanyDesignationCreateSerializer(many=True)
