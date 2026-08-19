from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ..models import EmployeeContactInformation
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    WriteValidationMixin,
    blank_to_none,
    normalize_contact_number,
    validate_contact_number,
)


CONTACT_NUMBER_FIELDS = (
    'employee_personal_contact_no',
    'employee_alternative_contact_no',
    'employee_office_contact_no',
)


class EmployeeContactInformationListSerializer(EmployeeRelatedFieldsMixin,
                                               serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeContactInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'employee_personal_contact_no',
            'employee_personal_email',
            'employee_office_email',
        ]


class EmployeeContactInformationDetailSerializer(EmployeeRelatedFieldsMixin,
                                                 serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeContactInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_personal_contact_no',
            'employee_alternative_contact_no',
            'employee_office_contact_no',
            'employee_personal_email',
            'employee_office_email',
            'employee_present_address',
            'employee_permanent_address',
        ]


class EmployeeContactInformationWriteSerializer(WriteValidationMixin,
                                                serializers.ModelSerializer):

    # Accepted as an input convenience: when true the permanent address is
    # copied from the present address.
    same_as_present_address = serializers.BooleanField(write_only=True, required=False, default=False)

    class Meta:
        model = EmployeeContactInformation
        fields = [
            'id',
            'employee_id',
            'employee_personal_contact_no',
            'employee_alternative_contact_no',
            'employee_office_contact_no',
            'employee_personal_email',
            'employee_office_email',
            'employee_present_address',
            'employee_permanent_address',
            'same_as_present_address',
        ]

    def validate_employee_personal_contact_no(self, value):
        return validate_contact_number(value, 'employee_personal_contact_no')

    def validate_employee_alternative_contact_no(self, value):
        value = blank_to_none(value)
        if not value:
            return None
        return validate_contact_number(value, 'employee_alternative_contact_no')

    def validate_employee_office_contact_no(self, value):
        value = blank_to_none(value)
        if not value:
            return None
        return validate_contact_number(value, 'employee_office_contact_no')

    def validate_employee_personal_email(self, value):
        return (value or '').strip().lower()

    def validate_employee_office_email(self, value):
        value = blank_to_none(value)
        return value.strip().lower() if value else value

    def validate(self, data):
        if data.pop('same_as_present_address', False):
            self._copy_present_address(data)
        self._validate_addresses(data)
        self._validate_distinct_contact_numbers(data)
        self._validate_email_uniqueness(data)
        return data

    def _copy_present_address(self, data):
        present_address = self.resolve(data, 'employee_present_address')
        if not present_address:
            raise serializers.ValidationError({
                'employee_present_address': [
                    _("Present address is required to copy it into the permanent address.")
                ]
            })
        data['employee_permanent_address'] = present_address

    def _validate_addresses(self, data):
        for field_name, label in (('employee_present_address', "Present address"),
                                  ('employee_permanent_address', "Permanent address")):
            value = self.resolve(data, field_name)
            value = value.strip() if isinstance(value, str) else value
            if not value:
                raise serializers.ValidationError({field_name: [_(f"{label} is required.")]})
            if field_name in data:
                data[field_name] = value

    def _validate_distinct_contact_numbers(self, data):
        """The same number must not be filed under two different roles."""
        numbers = [
            normalize_contact_number(self.resolve(data, field_name))
            for field_name in CONTACT_NUMBER_FIELDS
        ]
        provided = [number for number in numbers if number]
        if len(provided) != len(set(provided)):
            raise serializers.ValidationError({
                'employee_alternative_contact_no': [
                    _("Personal, alternative and office contact numbers must be different.")
                ]
            })

    def _validate_email_uniqueness(self, data):
        checks = (
            ('employee_personal_email', "personal email"),
            ('employee_office_email', "office email"),
        )
        for field_name, label in checks:
            value = self.resolve(data, field_name)
            if not value:
                continue

            queryset = EmployeeContactInformation.objects.filter(**{f'{field_name}__iexact': value})
            if self.instance is not None:
                queryset = queryset.exclude(pk=self.instance.pk)
            if queryset.exists():
                raise serializers.ValidationError({
                    field_name: [_(f"This {label} is already used by another employee.")]
                })


class EmployeeContactInformationCreateSerializer(EmployeeContactInformationWriteSerializer):
    pass


class EmployeeContactInformationUpdateSerializer(EmployeeContactInformationWriteSerializer):

    class Meta(EmployeeContactInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
