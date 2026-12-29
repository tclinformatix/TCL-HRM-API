import re

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeBankInformation
from utils.storage_helpers import validate_supporting_document
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    FileURLMixin,
    WriteValidationMixin,
    blank_to_none,
)


FILE_FIELDS = ('bank_document',)

# Digit groups separated by single hyphens, e.g. "0016-23243434".
ACCOUNT_NUMBER_REGEX = re.compile(r'^[0-9]+(-[0-9]+)*$')


def account_number_digits(value):
    return re.sub(r'\D', '', value or '')

# Filling in any of these means the employee's bank details are being recorded,
# which makes the whole set mandatory.
BANK_DETAIL_FIELDS = (
    'bank_name',
    'branch_name',
    'bank_address',
    'account_holder_name',
    'account_number',
)

REQUIRED_WHEN_BANK_DETAILS_PRESENT = (
    ('bank_name', "Bank name"),
    ('branch_name', "Branch name"),
    ('account_holder_name', "Account holder name"),
    ('account_number', "Account number"),
)


class EmployeeBankInformationListSerializer(EmployeeRelatedFieldsMixin,
                                            serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeBankInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'bank_name',
            'branch_name',
            'account_number',
            'account_type',
        ]


class EmployeeBankInformationDetailSerializer(FileURLMixin,
                                              EmployeeRelatedFieldsMixin,
                                              serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    account_type_display = serializers.CharField(source='get_account_type_display', read_only=True)
    bank_document_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeBankInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'bank_name',
            'branch_name',
            'bank_address',
            'account_holder_name',
            'account_number',
            'account_type',
            'account_type_display',
            'bank_document',
            'bank_document_url',
        ]

    def get_bank_document_url(self, obj):
        return self.file_url_of(obj, 'bank_document')


class EmployeeBankInformationWriteSerializer(WriteValidationMixin,
                                             serializers.ModelSerializer):

    class Meta:
        model = EmployeeBankInformation
        fields = [
            'id',
            'employee_id',
            'bank_name',
            'branch_name',
            'bank_address',
            'account_holder_name',
            'account_number',
            'account_type',
            'bank_document',
        ]

    def validate_bank_document(self, value):
        return validate_supporting_document(value)

    def validate_account_number(self, value):
        value = blank_to_none(value)
        if value is None:
            return value

        # Keep hyphens as entered; they are part of how banks format account numbers.
        value = re.sub(r'\s', '', str(value))
        digit_count = len(account_number_digits(value))
        if not ACCOUNT_NUMBER_REGEX.match(value) or not 6 <= digit_count <= 50 or len(value) > 50:
            raise serializers.ValidationError(
                _("Enter a valid account number (6-50 digits, hyphens allowed).")
            )
        return value

    def validate(self, data):
        for field_name in BANK_DETAIL_FIELDS:
            if field_name in data:
                value = blank_to_none(data[field_name])
                data[field_name] = value.strip() if isinstance(value, str) else value

        self._validate_complete_bank_details(data)
        self._validate_account_number_uniqueness(data)
        return data

    def _validate_complete_bank_details(self, data):
        """Half-filled bank details cannot be paid into, so require the full set."""
        has_any_detail = any(self.resolve(data, field_name) for field_name in BANK_DETAIL_FIELDS)
        if not has_any_detail:
            return

        errors = {}
        for field_name, label in REQUIRED_WHEN_BANK_DETAILS_PRESENT:
            if not self.resolve(data, field_name):
                errors[field_name] = [_(f"{label} is required when bank details are provided.")]

        if errors:
            raise serializers.ValidationError(errors)

    def _validate_account_number_uniqueness(self, data):
        """The same account at the same bank must not serve two employees."""
        account_number = self.resolve(data, 'account_number')
        bank_name = self.resolve(data, 'bank_name')
        if not account_number:
            return

        queryset = EmployeeBankInformation.objects.filter(
            bank_name__iexact=bank_name,
            account_number__isnull=False,
        )
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        # Compare digits only so "0016-2324..." and "00162324..." count as the same account.
        digits = account_number_digits(account_number)
        existing_numbers = queryset.values_list('account_number', flat=True)
        if any(account_number_digits(existing) == digits for existing in existing_numbers):
            raise serializers.ValidationError({
                'account_number': [
                    _("This account number is already registered for another employee at this bank.")
                ]
            })


class EmployeeBankInformationCreateSerializer(EmployeeBankInformationWriteSerializer):
    pass


class EmployeeBankInformationUpdateSerializer(EmployeeBankInformationWriteSerializer):

    class Meta(EmployeeBankInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
