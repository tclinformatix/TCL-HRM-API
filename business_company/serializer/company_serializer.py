import os
from rest_framework import serializers
from ..models import Company
from utils.storage_helpers import delete_field_file

IMAGE_FIELDS = ['logo', 'big_logo', 'small_logo', 'monochrome_logo', 'favicon']

WRITABLE_FIELDS = [
    'name',
    'legal_name',
    'trading_name',
    'short_name',
    'employee_id_prefix',
    'company_type',
    'registration_number',
    'tax_id',
    'company_group',
    'is_parent_company',
    'email',
    'phone',
    'website',
    'address_line1',
    'address_line2',
    'city',
    'state_province',
    'postal_code',
    'country',
    'description',
    'mission_statement',
    'vision_statement',
    'tag_line',
    'founded_date',
    'industries',
    'status',
] + IMAGE_FIELDS


class CompanyImageURLMixin:
    """Builds absolute URLs for the company's image fields."""

    def _image_url(self, obj, field_name):
        request = self.context.get('request')
        image = getattr(obj, field_name, None)
        if image and request:
            return request.build_absolute_uri(image.url)
        return None

    def get_logo_url(self, obj):
        return self._image_url(obj, 'logo')

    def get_big_logo_url(self, obj):
        return self._image_url(obj, 'big_logo')

    def get_small_logo_url(self, obj):
        return self._image_url(obj, 'small_logo')

    def get_monochrome_logo_url(self, obj):
        return self._image_url(obj, 'monochrome_logo')

    def get_favicon_url(self, obj):
        return self._image_url(obj, 'favicon')


class OldImageCleanupMixin:
    """Deletes the file on disk when an image field is replaced."""

    def delete_replaced_images(self, instance, validated_data):
        for field_name in IMAGE_FIELDS:
            if not validated_data.get(field_name):
                continue
            old_file = getattr(instance, field_name)
            if not old_file:
                continue
            delete_field_file(old_file)


class CompanyListSerializer(CompanyImageURLMixin, serializers.ModelSerializer):
    """Lightweight payload for list endpoints."""

    company_group_name = serializers.StringRelatedField(source='company_group', read_only=True)
    company_type_display = serializers.CharField(source='get_company_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    country = serializers.CharField(read_only=True)
    logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            'id',
            'name',
            'short_name',
            'company_type',
            'company_type_display',
            'company_group',
            'company_group_name',
            'is_parent_company',
            'email',
            'phone',
            'city',
            'country',
            'status',
            'status_display',
            'logo_url',
            'small_logo_url',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields


class CompanyDropdownSerializer(serializers.ModelSerializer):
    """Minimal payload for select inputs."""

    class Meta:
        model = Company
        fields = ['id', 'name', 'short_name']
        read_only_fields = fields


class CompanyDetailSerializer(CompanyImageURLMixin, serializers.ModelSerializer):
    """Full read-only representation for retrieve endpoints."""

    company_group_name = serializers.StringRelatedField(source='company_group', read_only=True)
    company_type_display = serializers.CharField(source='get_company_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    industries_names = serializers.StringRelatedField(source='industries', many=True, read_only=True)
    is_sister_concern = serializers.ReadOnlyField()
    sister_companies = serializers.SerializerMethodField()
    full_address = serializers.CharField(source='get_company_address', read_only=True)
    country = serializers.CharField(read_only=True)
    logo_url = serializers.SerializerMethodField()
    big_logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()
    monochrome_logo_url = serializers.SerializerMethodField()
    favicon_url = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            'id',
            'name',
            'legal_name',
            'trading_name',
            'short_name',
            'employee_id_prefix',
            'company_type',
            'company_type_display',
            'registration_number',
            'tax_id',
            'company_group',
            'company_group_name',
            'is_parent_company',
            'is_sister_concern',
            'sister_companies',
            'email',
            'phone',
            'website',
            'address_line1',
            'address_line2',
            'city',
            'state_province',
            'postal_code',
            'country',
            'full_address',
            'description',
            'mission_statement',
            'vision_statement',
            'tag_line',
            'founded_date',
            'industries',
            'industries_names',
            'logo',
            'big_logo',
            'small_logo',
            'monochrome_logo',
            'favicon',
            'logo_url',
            'big_logo_url',
            'small_logo_url',
            'monochrome_logo_url',
            'favicon_url',
            'status',
            'status_display',
            'created_at',
            'updated_at',
            'can_edit',
            'can_delete',
        ]
        read_only_fields = fields

    def get_sister_companies(self, obj):
        return [
            {'id': company.id, 'name': company.name}
            for company in obj.sister_companies
        ]

    def get_can_edit(self, obj):
        return True

    def get_can_delete(self, obj):
        return True


class CompanyCreateSerializer(serializers.ModelSerializer):
    """Write serializer for POST."""

    class Meta:
        model = Company
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        company_group = attrs.get('company_group')
        is_parent_company = attrs.get('is_parent_company', False)
        if is_parent_company and not company_group:
            raise serializers.ValidationError(
                {'company_group': 'A parent company must belong to a company group.'}
            )
        return attrs

    def to_representation(self, instance):
        return CompanyDetailSerializer(instance, context=self.context).data


class CompanyUpdateSerializer(OldImageCleanupMixin, serializers.ModelSerializer):
    """Write serializer for PUT/PATCH; removes replaced image files from disk."""

    class Meta:
        model = Company
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']
        extra_kwargs = {
            'name': {'required': False},
        }

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        company_group = attrs.get('company_group', self.instance.company_group)
        is_parent_company = attrs.get('is_parent_company', self.instance.is_parent_company)
        if is_parent_company and not company_group:
            raise serializers.ValidationError(
                {'company_group': 'A parent company must belong to a company group.'}
            )
        return attrs

    def update(self, instance, validated_data):
        self.delete_replaced_images(instance, validated_data)
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        return CompanyDetailSerializer(instance, context=self.context).data
