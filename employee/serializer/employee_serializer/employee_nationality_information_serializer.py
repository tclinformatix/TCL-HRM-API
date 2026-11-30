import re

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeNationalityInformation
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    FileURLMixin,
    WriteValidationMixin,
    blank_to_none,
)


# Valid National ID lengths issued in Bangladesh.
BANGLADESHI_NID_LENGTHS = (10, 13, 17)
PASSPORT_NUMBER_REGEX = re.compile(r'^[A-Z0-9]{6,30}$')

# Every uploaded document on this model, for storage cleanup on delete/replace.
FILE_FIELDS = (
    'employee_national_id_scanned_copy',
    'employee_passport_scanned_copy',
    'employee_other_nationality_document',
)


class EmployeeNationalityInformationListSerializer(EmployeeRelatedFieldsMixin,
                                                   serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeNationalityInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'employee_nationality',
            'employee_national_id',
            'employee_passport_number',
        ]


class EmployeeNationalityInformationDetailSerializer(EmployeeRelatedFieldsMixin,
                                                     FileURLMixin,
                                                     serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    employee_nationality_display = serializers.CharField(
        source='get_employee_nationality_display', read_only=True
    )
    employee_national_id_scanned_copy_url = serializers.SerializerMethodField()
    employee_passport_scanned_copy_url = serializers.SerializerMethodField()
    employee_other_nationality_document_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeNationalityInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_nationality',
            'employee_nationality_display',
            'employee_national_id',
            'employee_national_id_scanned_copy',
            'employee_national_id_scanned_copy_url',
            'employee_passport_number',
            'employee_passport_scanned_copy',
            'employee_passport_scanned_copy_url',
            'employe_ssn',
            'employee_birth_certificate_number',
            'employee_other_nationality_document',
            'employee_other_nationality_document_url',
        ]

    def get_employee_national_id_scanned_copy_url(self, obj):
        return self.file_url_of(obj, 'employee_national_id_scanned_copy')

    def get_employee_passport_scanned_copy_url(self, obj):
        return self.file_url_of(obj, 'employee_passport_scanned_copy')

    def get_employee_other_nationality_document_url(self, obj):
        return self.file_url_of(obj, 'employee_other_nationality_document')


class EmployeeNationalityInformationWriteSerializer(WriteValidationMixin,
                                                    serializers.ModelSerializer):

    class Meta:
        model = EmployeeNationalityInformation
        fields = [
            'id',
            'employee_id',
            'employee_nationality',
            'employee_national_id',
            'employee_national_id_scanned_copy',
            'employee_passport_number',
            'employee_passport_scanned_copy',
            'employe_ssn',
            'employee_birth_certificate_number',
            'employee_other_nationality_document',
        ]

    def validate_employee_national_id(self, value):
        value = blank_to_none(value)
        if value is None:
            return value

        value = re.sub(r'[\s-]', '', str(value))
        if not value.isdigit():
            raise serializers.ValidationError(_("National ID must contain digits only."))
        return value

    def validate_employee_passport_number(self, value):
        value = blank_to_none(value)
        if value is None:
            return value

        value = str(value).strip().upper()
        if not PASSPORT_NUMBER_REGEX.match(value):
            raise serializers.ValidationError(
                _("Enter a valid passport number (6-30 letters/digits).")
            )
        return value

    def validate_employee_birth_certificate_number(self, value):
        value = blank_to_none(value)
        if value is None:
            return value
        return str(value).strip() or None

    def validate(self, data):
        self._validate_national_id_format(data)
        self._validate_identity_document_present(data)
        self._validate_scanned_copies(data)
        self._validate_uniqueness(data)
        return data

    def _validate_national_id_format(self, data):
        """Bangladeshi NIDs have fixed lengths; other nationalities are not constrained."""
        nationality = self.resolve(data, 'employee_nationality')
        national_id = self.resolve(data, 'employee_national_id')

        if nationality == 'Bangladeshi' and national_id:
            if len(national_id) not in BANGLADESHI_NID_LENGTHS:
                allowed = '/'.join(str(length) for length in BANGLADESHI_NID_LENGTHS)
                raise serializers.ValidationError({
                    'employee_national_id': [
                        _(f"A Bangladeshi National ID must be {allowed} digits long.")
                    ]
                })

    def _validate_identity_document_present(self, data):
        """The employee must be identifiable by at least one government document."""
        if not (self.resolve(data, 'employee_national_id')
                or self.resolve(data, 'employee_passport_number')
                or self.resolve(data, 'employe_ssn')
                or self.resolve(data, 'employee_birth_certificate_number')):
            raise serializers.ValidationError({
                'employee_national_id': [
                    _("Provide at least one of: National ID, passport number, SSN or birth certificate number.")
                ]
            })

    def _validate_scanned_copies(self, data):
        """
        A scanned copy without its number is unusable; clearing the number
        clears the copy that belonged to it.
        """
        pairs = (
            ('employee_national_id', 'employee_national_id_scanned_copy', "National ID"),
            ('employee_passport_number', 'employee_passport_scanned_copy', "passport"),
        )
        for number_field, copy_field, label in pairs:
            number = self.resolve(data, number_field)
            scanned_copy = self.resolve(data, copy_field)

            if scanned_copy and not number:
                raise serializers.ValidationError({
                    number_field: [_(f"The {label} number is required when its scanned copy is uploaded.")]
                })
            if not number and copy_field not in data:
                data[copy_field] = None

    def _validate_uniqueness(self, data):
        """The same NID/passport must not be registered against two employees."""
        checks = (
            ('employee_national_id', "National ID"),
            ('employee_passport_number', "passport number"),
        )
        for field_name, label in checks:
            value = self.resolve(data, field_name)
            if not value:
                continue

            queryset = EmployeeNationalityInformation.objects.filter(**{field_name: value})
            if self.instance is not None:
                queryset = queryset.exclude(pk=self.instance.pk)
            if queryset.exists():
                raise serializers.ValidationError({
                    field_name: [_(f"This {label} is already registered for another employee.")]
                })


class EmployeeNationalityInformationCreateSerializer(EmployeeNationalityInformationWriteSerializer):
    pass


class EmployeeNationalityInformationUpdateSerializer(EmployeeNationalityInformationWriteSerializer):

    class Meta(EmployeeNationalityInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
