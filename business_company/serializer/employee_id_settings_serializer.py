from rest_framework import serializers
from ..models import EmployeeIDCreationSettings, Company, CompanyLocation, CompanyDepartment


WRITABLE_FIELDS = [
    'company',
    'use_company_prefix',
    'use_location_prefix',
    'use_department_prefix',
    'id_format',
    'id_length',
    'padding_type',
    'starting_number',
    'separator',
    'case_format',
    'analyze_existing_ids',
    'allow_duplicates',
    'is_active',
]


class EmployeeIDSettingsValidationMixin:
    """Shared validation logic for Employee ID Settings."""

    def validate_id_format(self, value):
        if not value or '{id_number}' not in value:
            raise serializers.ValidationError("ID format template must contain the '{id_number}' placeholder.")
        return value

    def validate_id_length(self, value):
        if value is not None and (value < 1 or value > 10):
            raise serializers.ValidationError("ID length must be between 1 and 10.")
        return value

    def validate_starting_number(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError("Starting number must be at least 1.")
        return value

    def validate(self, attrs):
        id_format = attrs.get('id_format') or getattr(self.instance, 'id_format', '')
        use_company = attrs.get('use_company_prefix', getattr(self.instance, 'use_company_prefix', True))
        use_location = attrs.get('use_location_prefix', getattr(self.instance, 'use_location_prefix', True))
        use_department = attrs.get('use_department_prefix', getattr(self.instance, 'use_department_prefix', False))

        if '{company_prefix}' in id_format and not use_company:
            raise serializers.ValidationError({
                'use_company_prefix': "ID format includes {company_prefix} but use_company_prefix is disabled."
            })
        if '{location_prefix}' in id_format and not use_location:
            raise serializers.ValidationError({
                'use_location_prefix': "ID format includes {location_prefix} but use_location_prefix is disabled."
            })
        if '{department_prefix}' in id_format and not use_department:
            raise serializers.ValidationError({
                'use_department_prefix': "ID format includes {department_prefix} but use_department_prefix is disabled."
            })

        return attrs


class EmployeeIDSettingsListSerializer(serializers.ModelSerializer):
    """Lightweight payload for Employee ID Settings list views."""

    company_name = serializers.CharField(source='company.name', read_only=True)
    company_prefix = serializers.SerializerMethodField()
    id_format_display = serializers.CharField(source='get_id_format_display', read_only=True)
    padding_type_display = serializers.CharField(source='get_padding_type_display', read_only=True)
    case_format_display = serializers.CharField(source='get_case_format_display', read_only=True)
    sample_preview = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeIDCreationSettings
        fields = [
            'id',
            'company',
            'company_name',
            'company_prefix',
            'use_company_prefix',
            'use_location_prefix',
            'use_department_prefix',
            'id_format',
            'id_format_display',
            'id_length',
            'padding_type',
            'padding_type_display',
            'starting_number',
            'separator',
            'case_format',
            'case_format_display',
            'analyze_existing_ids',
            'allow_duplicates',
            'is_active',
            'sample_preview',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_company_prefix(self, obj):
        try:
            return obj.get_company_prefix()
        except Exception:
            return getattr(obj.company, 'employee_id_prefix', '') or (obj.company.name[:3] if obj.company else '')

    def get_sample_preview(self, obj):
        try:
            sample_loc = CompanyLocation.objects.filter(company=obj.company).first()
            sample_dept = CompanyDepartment.objects.filter(company=obj.company).first()
            preview = obj.preview_format(location=sample_loc, department=sample_dept)
            return preview.get('preview_id')
        except Exception:
            # Fallback simple preview
            c_p = obj.get_company_prefix() if obj.use_company_prefix else ''
            l_p = 'LOC' if obj.use_location_prefix else ''
            d_p = 'DEP' if obj.use_department_prefix else ''
            num = obj.format_number(obj.starting_number)
            try:
                return obj.id_format.format(
                    company_prefix=c_p,
                    location_prefix=l_p,
                    department_prefix=d_p,
                    id_number=num
                )
            except Exception:
                return f"{c_p}{l_p}{num}"


class EmployeeIDSettingsDropdownSerializer(serializers.ModelSerializer):
    """Minimal payload for select dropdowns."""

    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = EmployeeIDCreationSettings
        fields = [
            'id',
            'company',
            'company_name',
            'id_format',
            'is_active',
        ]
        read_only_fields = fields


class EmployeeIDSettingsDetailSerializer(serializers.ModelSerializer):
    """Full detailed representation for Employee ID Settings retrieve view."""

    company_name = serializers.CharField(source='company.name', read_only=True)
    company_prefix = serializers.SerializerMethodField()
    id_format_display = serializers.CharField(source='get_id_format_display', read_only=True)
    padding_type_display = serializers.CharField(source='get_padding_type_display', read_only=True)
    case_format_display = serializers.CharField(source='get_case_format_display', read_only=True)
    sample_preview = serializers.SerializerMethodField()
    locations_count = serializers.SerializerMethodField()
    departments_count = serializers.SerializerMethodField()
    combinations_preview = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeIDCreationSettings
        fields = [
            'id',
            'company',
            'company_name',
            'company_prefix',
            'use_company_prefix',
            'use_location_prefix',
            'use_department_prefix',
            'id_format',
            'id_format_display',
            'id_length',
            'padding_type',
            'padding_type_display',
            'starting_number',
            'separator',
            'case_format',
            'case_format_display',
            'analyze_existing_ids',
            'allow_duplicates',
            'is_active',
            'sample_preview',
            'locations_count',
            'departments_count',
            'combinations_preview',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_company_prefix(self, obj):
        try:
            return obj.get_company_prefix()
        except Exception:
            return getattr(obj.company, 'employee_id_prefix', '') or (obj.company.name[:3] if obj.company else '')

    def get_sample_preview(self, obj):
        try:
            sample_loc = CompanyLocation.objects.filter(company=obj.company).first()
            sample_dept = CompanyDepartment.objects.filter(company=obj.company).first()
            preview = obj.preview_format(location=sample_loc, department=sample_dept)
            return preview.get('preview_id')
        except Exception:
            return None

    def get_locations_count(self, obj):
        return CompanyLocation.objects.filter(company=obj.company).count()

    def get_departments_count(self, obj):
        return CompanyDepartment.objects.filter(company=obj.company).count()

    def get_combinations_preview(self, obj):
        """Generate a preview for the first 5 locations of the company."""
        locations = CompanyLocation.objects.filter(company=obj.company)[:5]
        results = []
        for loc in locations:
            try:
                prev = obj.preview_format(location=loc)
                results.append({
                    'location_id': loc.id,
                    'location_name': loc.name,
                    'location_prefix': obj.get_location_prefix(loc),
                    'preview_id': prev.get('preview_id'),
                    'next_number': prev.get('next_number'),
                })
            except Exception:
                pass
        return results


class EmployeeIDSettingsCreateSerializer(EmployeeIDSettingsValidationMixin, serializers.ModelSerializer):
    """Write serializer for creating Employee ID Settings."""

    class Meta:
        model = EmployeeIDCreationSettings
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']

    def validate_company(self, value):
        if EmployeeIDCreationSettings.objects.filter(company=value).exists():
            raise serializers.ValidationError("Employee ID Settings already exist for this company.")
        return value

    def to_representation(self, instance):
        return EmployeeIDSettingsDetailSerializer(instance, context=self.context).data


class EmployeeIDSettingsUpdateSerializer(EmployeeIDSettingsValidationMixin, serializers.ModelSerializer):
    """Write serializer for updating Employee ID Settings."""

    class Meta:
        model = EmployeeIDCreationSettings
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']
        extra_kwargs = {
            'company': {'required': False},
            'id_format': {'required': False},
            'id_length': {'required': False},
            'padding_type': {'required': False},
            'starting_number': {'required': False},
            'is_active': {'required': False},
        }

    def validate_company(self, value):
        if self.instance and self.instance.company_id != value.id:
            if EmployeeIDCreationSettings.objects.filter(company=value).exclude(id=self.instance.id).exists():
                raise serializers.ValidationError("Employee ID Settings already exist for this company.")
        return value

    def to_representation(self, instance):
        return EmployeeIDSettingsDetailSerializer(instance, context=self.context).data


class EmployeeIDCreationSettingsSerializer(serializers.ModelSerializer):
    """Backwards-compatible serializer for legacy imports and tests."""

    company_name = serializers.CharField(source='company.name', read_only=True)

    class Meta:
        model = EmployeeIDCreationSettings
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_id_format(self, value):
        if '{id_number}' not in value:
            raise serializers.ValidationError("ID format must contain {id_number}")
        return value
