from rest_framework import serializers
from ..models import CompanyLocation

WRITABLE_FIELDS = [
    'company',
    'name',
    'location_type',
    'location_id_prefix',
    'short_name',
    'address_line1',
    'address_line2',
    'city',
    'state_province',
    'postal_code',
    'country',
    'phone',
    'email',
    'opening_date',
    'is_active',
]


class LocationValidationMixin:
    """Shared field-level validation for the write serializers."""

    def validate_name(self, value):
        return value.strip()

    def validate_location_id_prefix(self, value):
        value = str(value).strip()
        if not value.isdigit():
            raise serializers.ValidationError("Location ID prefix must be a positive integer.")
        return value


class CompanyLocationListSerializer(serializers.ModelSerializer):
    """Lightweight payload for list endpoints."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_type_display = serializers.CharField(source='get_location_type_display', read_only=True)
    country = serializers.CharField(read_only=True)
    phone = serializers.CharField(read_only=True)

    class Meta:
        model = CompanyLocation
        fields = [
            'id',
            'name',
            'short_name',
            'location_code',
            'company',
            'company_name',
            'location_type',
            'location_type_display',
            'city',
            'country',
            'phone',
            'email',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields


class CompanyLocationDropdownSerializer(serializers.ModelSerializer):
    """Minimal payload for select inputs."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)

    class Meta:
        model = CompanyLocation
        fields = ['id', 'name', 'short_name', 'company_name']
        read_only_fields = fields


class CompanyLocationDetailSerializer(serializers.ModelSerializer):
    """Full read-only representation for retrieve endpoints."""

    company_name = serializers.StringRelatedField(source='company', read_only=True)
    location_type_display = serializers.CharField(source='get_location_type_display', read_only=True)
    country = serializers.CharField(read_only=True)
    phone = serializers.CharField(read_only=True)
    full_address = serializers.SerializerMethodField()

    class Meta:
        model = CompanyLocation
        fields = [
            'id',
            'name',
            'short_name',
            'location_code',
            'location_id_prefix',
            'company',
            'company_name',
            'location_type',
            'location_type_display',
            'address_line1',
            'address_line2',
            'city',
            'state_province',
            'postal_code',
            'country',
            'full_address',
            'phone',
            'email',
            'opening_date',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_full_address(self, obj):
        parts = [
            obj.address_line1,
            obj.address_line2,
            obj.city,
            obj.state_province,
            obj.postal_code,
            obj.country.name if obj.country else None,
        ]
        return ", ".join(part for part in parts if part)


class CompanyLocationCreateSerializer(LocationValidationMixin, serializers.ModelSerializer):
    """Write serializer for POST."""

    class Meta:
        model = CompanyLocation
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']

    def to_representation(self, instance):
        return CompanyLocationDetailSerializer(instance, context=self.context).data


class CompanyLocationUpdateSerializer(LocationValidationMixin, serializers.ModelSerializer):
    """Write serializer for PUT/PATCH."""

    class Meta:
        model = CompanyLocation
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']
        extra_kwargs = {
            'company': {'required': False},
            'name': {'required': False},
            'location_id_prefix': {'required': False},
            'address_line1': {'required': False},
            'city': {'required': False},
            'country': {'required': False},
        }

    def to_representation(self, instance):
        return CompanyLocationDetailSerializer(instance, context=self.context).data
