from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeePoliceCaseInformation
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    WriteValidationMixin,
    blank_to_none,
)


MINIMUM_CASE_DESCRIPTION_LENGTH = 10


class EmployeePoliceCaseInformationListSerializer(EmployeeRelatedFieldsMixin,
                                                  serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeePoliceCaseInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'police_case_history',
        ]


class EmployeePoliceCaseInformationDetailSerializer(EmployeeRelatedFieldsMixin,
                                                    serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()

    class Meta:
        model = EmployeePoliceCaseInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'police_case_history',
            'police_case_description',
        ]


class EmployeePoliceCaseInformationWriteSerializer(WriteValidationMixin,
                                                   serializers.ModelSerializer):

    class Meta:
        model = EmployeePoliceCaseInformation
        fields = [
            'id',
            'employee_id',
            'police_case_history',
            'police_case_description',
        ]

    def validate_police_case_description(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate(self, data):
        self._validate_case_description(data)
        return data

    def _validate_case_description(self, data):
        """
        A declared police case must be described; clearing the flag drops the
        description that no longer applies.
        """
        has_case = self.resolve(data, 'police_case_history')
        description = self.resolve(data, 'police_case_description')

        if has_case:
            if not description:
                raise serializers.ValidationError({
                    'police_case_description': [
                        _("A description is required when a police case history is declared.")
                    ]
                })
            if len(description) < MINIMUM_CASE_DESCRIPTION_LENGTH:
                raise serializers.ValidationError({
                    'police_case_description': [
                        _(f"Describe the case in at least {MINIMUM_CASE_DESCRIPTION_LENGTH} characters.")
                    ]
                })
            data['police_case_description'] = description
        else:
            data['police_case_description'] = None


class EmployeePoliceCaseInformationCreateSerializer(EmployeePoliceCaseInformationWriteSerializer):
    pass


class EmployeePoliceCaseInformationUpdateSerializer(EmployeePoliceCaseInformationWriteSerializer):

    class Meta(EmployeePoliceCaseInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
