import os

from rest_framework import serializers

from ..models import CompanyGroup
from utils.storage_helpers import delete_field_file

IMAGE_FIELDS = ['logo', 'big_logo', 'small_logo', 'favicon']

# Nullable non-string fields that clients may send as "" (e.g. a cleared date
# input in a JSON body). DRF only maps "" -> None for form-data, not JSON.
BLANK_TO_NULL_FIELDS = ['founded_date']


class BlankToNullMixin:
    """Treats "" as null for BLANK_TO_NULL_FIELDS so JSON and form-data behave the same."""

    def to_internal_value(self, data):
        if hasattr(data, 'copy'):
            data = data.copy()
        for field_name in BLANK_TO_NULL_FIELDS:
            if field_name in data and data[field_name] == '':
                data[field_name] = None
        return super().to_internal_value(data)


class CompanyGroupImageURLMixin:
    """Builds absolute URLs for the group's image fields."""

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


class CompanyGroupListSerializer(CompanyGroupImageURLMixin, serializers.ModelSerializer):
    """Lightweight payload for list endpoints."""

    company_count = serializers.ReadOnlyField()
    logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()
    headquarters_country = serializers.CharField(read_only=True)

    class Meta:
        model = CompanyGroup
        fields = [
            'id',
            'name',
            'website',
            'headquarters_country',
            'headquarters_city',
            'company_count',
            'logo_url',
            'small_logo_url',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields


class CompanyGroupDetailSerializer(CompanyGroupImageURLMixin, serializers.ModelSerializer):
    """Full read-only representation for retrieve endpoints."""

    company_count = serializers.ReadOnlyField()
    companies = serializers.SerializerMethodField()
    logo_url = serializers.SerializerMethodField()
    big_logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()
    favicon_url = serializers.SerializerMethodField()
    headquarters_country = serializers.CharField(read_only=True)

    class Meta:
        model = CompanyGroup
        fields = [
            'id',
            'name',
            'description',
            'website',
            'founded_date',
            'headquarters_country',
            'headquarters_city',
            'logo',
            'big_logo',
            'small_logo',
            'favicon',
            'logo_url',
            'big_logo_url',
            'small_logo_url',
            'favicon_url',
            'company_count',
            'companies',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_companies(self, obj):
        return [
            {'id': company.id, 'name': company.name}
            for company in obj.company.all()
        ]


class CompanyGroupCreateSerializer(
    BlankToNullMixin, CompanyGroupImageURLMixin, serializers.ModelSerializer
):
    """Write serializer for POST."""

    logo_url = serializers.SerializerMethodField(read_only=True)
    big_logo_url = serializers.SerializerMethodField(read_only=True)
    small_logo_url = serializers.SerializerMethodField(read_only=True)
    favicon_url = serializers.SerializerMethodField(read_only=True)
    company_count = serializers.ReadOnlyField()

    class Meta:
        model = CompanyGroup
        fields = [
            'id',
            'name',
            'description',
            'website',
            'founded_date',
            'headquarters_country',
            'headquarters_city',
            'logo',
            'big_logo',
            'small_logo',
            'favicon',
            'logo_url',
            'big_logo_url',
            'small_logo_url',
            'favicon_url',
            'company_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_count']

    def validate_name(self, value):
        return value.strip()

    def to_representation(self, instance):
        return CompanyGroupDetailSerializer(instance, context=self.context).data


class CompanyGroupUpdateSerializer(
    BlankToNullMixin, OldImageCleanupMixin, CompanyGroupImageURLMixin, serializers.ModelSerializer
):
    """Write serializer for PUT/PATCH; removes replaced image files from disk."""

    logo_url = serializers.SerializerMethodField(read_only=True)
    big_logo_url = serializers.SerializerMethodField(read_only=True)
    small_logo_url = serializers.SerializerMethodField(read_only=True)
    favicon_url = serializers.SerializerMethodField(read_only=True)
    company_count = serializers.ReadOnlyField()

    class Meta:
        model = CompanyGroup
        fields = [
            'id',
            'name',
            'description',
            'website',
            'founded_date',
            'headquarters_country',
            'headquarters_city',
            'logo',
            'big_logo',
            'small_logo',
            'favicon',
            'logo_url',
            'big_logo_url',
            'small_logo_url',
            'favicon_url',
            'company_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_count']
        extra_kwargs = {
            'name': {'required': False},
        }

    def validate_name(self, value):
        return value.strip()

    def update(self, instance, validated_data):
        self.delete_replaced_images(instance, validated_data)
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        return CompanyGroupDetailSerializer(instance, context=self.context).data
