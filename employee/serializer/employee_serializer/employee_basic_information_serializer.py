import os
from decimal import Decimal

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeBasicInformation, EmployeeContactInformation, EmployeeEmergencyContactInformation
from .base_serializer import FileURLMixin, WriteValidationMixin
from .employee_emergency_contact_information_serializer import EmployeeEmergencyContactInformationListSerializer


# Exit statuses and the date field each one requires.
EXIT_STATUS_DATE_FIELDS = {
    'Resigned': 'employee_resigned_date',
    'Terminated': 'employee_termination_date',
    'Retired': 'employee_retired_date',
    'Inactive':'employee_inactive_date'
}

ALL_EXIT_DATE_FIELDS = tuple(EXIT_STATUS_DATE_FIELDS.values())


class EmployeeBasicInformationListSerializer(FileURLMixin, serializers.ModelSerializer):
    """Minimum payload for the employee list/grid."""

    employee_full_name = serializers.SerializerMethodField()
    employee_photo_url = serializers.SerializerMethodField()
    employee_contact_number = serializers.SerializerMethodField()
    employee_department_name = serializers.CharField(source='employee_department.name', read_only=True)
    employee_designation_name = serializers.CharField(source='employee_designation.title', read_only=True)
    employee_working_location_name = serializers.CharField(source='employee_working_location.name', read_only=True)

    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id',
            'employee_full_name',
            'employee_photo_url',
            'employee_contact_number',
            'employee_department_name',
            'employee_designation_name',
            'employee_working_location_name',
            'employee_status',
            'employee_joining_date',
        ]

    def get_employee_full_name(self, obj):
        return obj.employee_full_name()

    def get_employee_photo_url(self, obj):
        return self.file_url_of(obj, 'employee_photo')

    def get_employee_contact_number(self, obj):
        # Reverse one-to-one; select_related('employeecontactinformation') on the
        # queryset keeps this from turning into a query per row.
        contact = getattr(obj, 'employeecontactinformation', None)
        return contact.employee_personal_contact_no if contact else None


class EmployeeBasicInformationDetailSerializer(FileURLMixin, serializers.ModelSerializer):
    """Everything stored on the employee, plus resolved names and file URLs."""

    employee_full_name = serializers.SerializerMethodField()
    employee_formatted_name = serializers.SerializerMethodField()
    employee_photo_url = serializers.SerializerMethodField()
    employee_contact_number = serializers.SerializerMethodField()
    employee_email = serializers.SerializerMethodField()
    employee_emergency_contacts = serializers.SerializerMethodField()

    employee_company_name = serializers.CharField(source='employee_company.name', read_only=True)
    employee_department_name = serializers.CharField(source='employee_department.name', read_only=True)
    employee_designation_name = serializers.CharField(source='employee_designation.title', read_only=True)
    employee_appointment_location_name = serializers.CharField(
        source='employee_appointment_location.name', read_only=True
    )
    employee_working_location_name = serializers.CharField(
        source='employee_working_location.name', read_only=True
    )
    employee_salary_location_name = serializers.CharField(
        source='employee_salary_location.name', read_only=True
    )
    employee_salary_amount = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id',
            'employee_first_name',
            'employee_middle_name',
            'employee_last_name',
            'employee_full_name',
            'employee_formatted_name',
            'employee_company',
            'employee_company_name',
            'employee_department',
            'employee_department_name',
            'employee_designation',
            'employee_designation_name',
            'employee_appointment_location',
            'employee_appointment_location_name',
            'employee_working_location',
            'employee_working_location_name',
            'employee_salary_location',
            'employee_salary_location_name',
            'employee_salary_amount',
            'employee_status',
            'employee_photo',
            'employee_photo_url',
            'employee_contact_number',
            'employee_email',
            'employee_emergency_contacts',
            'employee_hiring_date',
            'employee_joining_date',
            'employee_resigned_date',
            'employee_termination_date',
            'employee_retired_date',
            'employee_inactive_date'
        ]

    def get_employee_full_name(self, obj):
        return obj.employee_full_name()

    def get_employee_formatted_name(self, obj):
        return obj.employee_formatted_name()

    def get_employee_photo_url(self, obj):
        return self.file_url_of(obj, 'employee_photo')

    def _contact_information(self, obj):
        if not hasattr(self, '_contact_cache'):
            self._contact_cache = {}
        if obj.pk not in self._contact_cache:
            self._contact_cache[obj.pk] = EmployeeContactInformation.objects.filter(
                employee_id=obj
            ).first()
        return self._contact_cache[obj.pk]

    def get_employee_contact_number(self, obj):
        contact = self._contact_information(obj)
        return contact.employee_personal_contact_no if contact else None

    def get_employee_email(self, obj):
        contact = self._contact_information(obj)
        return contact.employee_office_email if contact else None

    def get_employee_salary_amount(self, obj):
        # One salary assignment per employee (EmployeeSalaryStructure.clean).
        assignment = obj.salary_assignments.select_related('salary_structure').first()
        if not assignment:
            return None
        # Hourly-rate structures depend on company attendance settings, which
        # may be missing; a partial profile must not break the read.
        try:
            amount = assignment.salary_amount
        except Exception:
            return None
        return Decimal(amount) if amount is not None else None

    def get_employee_emergency_contacts(self, obj):
        contacts = EmployeeEmergencyContactInformation.objects.filter(employee_id=obj)
        return EmployeeEmergencyContactInformationListSerializer(
            contacts, many=True, context=self.context
        ).data


class EmployeeBasicInformationWriteSerializer(WriteValidationMixin, serializers.ModelSerializer):
    """Shared write behaviour for create and update."""

    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id',
            'employee_first_name',
            'employee_middle_name',
            'employee_last_name',
            'employee_company',
            'employee_department',
            'employee_designation',
            'employee_appointment_location',
            'employee_working_location',
            'employee_salary_location',
            'employee_status',
            'employee_photo',
            'employee_hiring_date',
            'employee_joining_date',
            'employee_inactive_date',
            'employee_resigned_date',
            'employee_termination_date',
            'employee_retired_date',
        ]

    def validate_employee_id(self, value):
        value = (value or '').strip()
        if not value:
            raise serializers.ValidationError(_("Employee ID is required."))
        return value

    def validate(self, data):
        self._validate_names(data)
        self._validate_employment_dates(data)
        self._validate_exit_status_dates(data)
        return data

    def _validate_names(self, data):
        first_name = self.resolve(data, 'employee_first_name')
        if not (first_name or '').strip():
            raise serializers.ValidationError({
                'employee_first_name': [_("First name is required.")]
            })

    def _validate_employment_dates(self, data):
        hiring_date = self.resolve(data, 'employee_hiring_date')
        joining_date = self.resolve(data, 'employee_joining_date')

        self.require_ordered_dates(
            hiring_date, joining_date, 'employee_joining_date',
            "Joining date cannot be earlier than the hiring date.",
        )

        for field_name in ALL_EXIT_DATE_FIELDS:
            self.require_ordered_dates(
                joining_date, self.resolve(data, field_name), field_name,
                "This date cannot be earlier than the joining date.",
            )

    def _validate_exit_status_dates(self, data):
        """
        Require the matching exit date when the status is Resigned/Terminated/
        Retired, and clear any exit date that no longer matches the status
        (e.g. a Resigned employee moved back to Active loses the resigned date).
        """
        employee_status = self.resolve(data, 'employee_status')
        required_field = EXIT_STATUS_DATE_FIELDS.get(employee_status)

        if required_field:
            exit_date = self.resolve(data, required_field)
            if not exit_date:
                raise serializers.ValidationError({
                    required_field: [
                        _(f"This field is required when the employment status is '{employee_status}'.")
                    ]
                })
            data[required_field] = exit_date

        # Any exit date that does not belong to the current status is dropped.
        for date_field in ALL_EXIT_DATE_FIELDS:
            if date_field != required_field:
                data[date_field] = None


class EmployeeBasicInformationCreateSerializer(EmployeeBasicInformationWriteSerializer):

    def validate_employee_id(self, value):
        value = super().validate_employee_id(value)
        if EmployeeBasicInformation.objects.filter(employee_id__iexact=value).exists():
            raise serializers.ValidationError(_("An employee with this ID already exists."))
        return value


class EmployeeBasicInformationUpdateSerializer(EmployeeBasicInformationWriteSerializer):

    class Meta(EmployeeBasicInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']

    def update(self, instance, validated_data):
        # Replacing the photo removes the file the old one pointed at.
        new_photo = validated_data.get('employee_photo')
        if new_photo and instance.employee_photo:
            old_photo_path = instance.employee_photo.path
            if os.path.isfile(old_photo_path):
                try:
                    os.remove(old_photo_path)
                except OSError:
                    pass

        return super().update(instance, validated_data)
