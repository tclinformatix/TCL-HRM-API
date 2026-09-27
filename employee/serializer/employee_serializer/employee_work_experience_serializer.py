from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeWorkExperience
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    FileURLMixin,
    WriteValidationMixin,
    blank_to_none,
)


# Every uploaded document on this model, for storage cleanup on delete/replace.
FILE_FIELDS = (
    'employee_previous_organization_experience_certificate',
)

PREVIOUS_EMPLOYMENT_FIELDS = (
    'employee_previous_organization_name',
    'employee_previous_organization_designation',
    'employee_previous_organization_joining_date',
    'employee_previous_organization_leaving_date',
    'employee_previous_organization_experience_certificate',
)


class EmployeeWorkExperienceListSerializer(EmployeeRelatedFieldsMixin,
                                           serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeWorkExperience
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'employee_previous_organization_name',
            'employee_previous_organization_designation',
            'employee_previous_organization_joining_date',
            'employee_previous_organization_leaving_date',
        ]


class EmployeeWorkExperienceDetailSerializer(EmployeeRelatedFieldsMixin,
                                             FileURLMixin,
                                             serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    employee_previous_organization_experience_certificate_url = serializers.SerializerMethodField()
    total_experience_in_months = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeWorkExperience
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_previous_organization_name',
            'employee_previous_organization_designation',
            'employee_previous_organization_joining_date',
            'employee_previous_organization_leaving_date',
            'employee_previous_organization_experience_certificate',
            'employee_previous_organization_experience_certificate_url',
            'total_experience_in_months',
        ]

    def get_employee_previous_organization_experience_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_previous_organization_experience_certificate')

    def get_total_experience_in_months(self, obj):
        start = obj.employee_previous_organization_joining_date
        end = obj.employee_previous_organization_leaving_date
        if not (start and end):
            return None
        return (end.year - start.year) * 12 + (end.month - start.month)


class EmployeeWorkExperienceWriteSerializer(WriteValidationMixin,
                                            serializers.ModelSerializer):

    class Meta:
        model = EmployeeWorkExperience
        fields = [
            'id',
            'employee_id',
            'employee_previous_organization_name',
            'employee_previous_organization_designation',
            'employee_previous_organization_joining_date',
            'employee_previous_organization_leaving_date',
            'employee_previous_organization_experience_certificate',
        ]

    def validate(self, data):
        for field_name in ('employee_previous_organization_name',
                           'employee_previous_organization_designation'):
            if field_name in data:
                data[field_name] = blank_to_none(data[field_name])

        self._validate_organization_name_present(data)
        self._validate_employment_period(data)
        return data

    def _validate_organization_name_present(self, data):
        """Any detail about a previous job only makes sense with the employer named."""
        has_any_detail = any(
            self.resolve(data, field_name) for field_name in PREVIOUS_EMPLOYMENT_FIELDS
        )
        if has_any_detail and not self.resolve(data, 'employee_previous_organization_name'):
            raise serializers.ValidationError({
                'employee_previous_organization_name': [
                    _("Organization name is required when any previous employment detail is provided.")
                ]
            })

    def _validate_employment_period(self, data):
        joining_date = self.resolve(data, 'employee_previous_organization_joining_date')
        leaving_date = self.resolve(data, 'employee_previous_organization_leaving_date')

        self.reject_future_date(
            joining_date, 'employee_previous_organization_joining_date',
            "Previous organization joining date",
        )
        self.reject_future_date(
            leaving_date, 'employee_previous_organization_leaving_date',
            "Previous organization leaving date",
        )
        self.require_ordered_dates(
            joining_date, leaving_date,
            'employee_previous_organization_leaving_date',
            "Leaving date cannot be earlier than the joining date.",
        )

        if leaving_date and not joining_date:
            raise serializers.ValidationError({
                'employee_previous_organization_joining_date': [
                    _("Joining date is required when a leaving date is provided.")
                ]
            })


class EmployeeWorkExperienceCreateSerializer(EmployeeWorkExperienceWriteSerializer):
    pass


class EmployeeWorkExperienceUpdateSerializer(EmployeeWorkExperienceWriteSerializer):

    class Meta(EmployeeWorkExperienceWriteSerializer.Meta):
        read_only_fields = ['employee_id']
