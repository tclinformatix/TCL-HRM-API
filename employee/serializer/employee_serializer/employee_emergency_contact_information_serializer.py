from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeContactInformation, EmployeeEmergencyContactInformation
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    WriteValidationMixin,
    blank_to_none,
    normalize_contact_number,
    validate_contact_number,
)


# An employee may register several emergency contacts; this caps the list.
MAX_EMERGENCY_CONTACTS_PER_EMPLOYEE = 5


class EmployeeEmergencyContactInformationListSerializer(EmployeeRelatedFieldsMixin,
                                                        serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeEmergencyContactInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'employee_emergency_contact_name',
            'employee_emergency_contact_relationship',
            'employee_emergency_contact_no',
        ]


class EmployeeEmergencyContactInformationDetailSerializer(EmployeeRelatedFieldsMixin,
                                                          serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    employee_emergency_contact_relationship_display = serializers.CharField(
        source='get_employee_emergency_contact_relationship_display', read_only=True
    )

    class Meta:
        model = EmployeeEmergencyContactInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_emergency_contact_name',
            'employee_emergency_contact_relationship',
            'employee_emergency_contact_relationship_display',
            'employee_emergency_contact_no',
            'employee_emergency_contact_address',
        ]


class EmployeeEmergencyContactInformationWriteSerializer(WriteValidationMixin,
                                                         serializers.ModelSerializer):

    class Meta:
        model = EmployeeEmergencyContactInformation
        fields = [
            'id',
            'employee_id',
            'employee_emergency_contact_name',
            'employee_emergency_contact_relationship',
            'employee_emergency_contact_no',
            'employee_emergency_contact_address',
        ]

    def validate_employee_emergency_contact_name(self, value):
        value = (value or '').strip()
        if not value:
            raise serializers.ValidationError(_("Emergency contact name is required."))
        return value

    def validate_employee_emergency_contact_no(self, value):
        return validate_contact_number(value, 'employee_emergency_contact_no')

    def validate_employee_emergency_contact_address(self, value):
        return blank_to_none(value)

    def validate(self, data):
        employee = self.resolve(data, 'employee_id')
        self._validate_relationship_details(data)
        self._validate_not_own_number(data, employee)
        self._validate_no_duplicate_contact(data, employee)
        self._validate_contact_limit(employee)
        return data

    def _validate_relationship_details(self, data):
        """
        'Others' hides who the contact actually is, so the address is required
        to make the contact reachable; a known relationship does not need it.
        """
        relationship = self.resolve(data, 'employee_emergency_contact_relationship')
        if relationship == 'Others' and not self.resolve(data, 'employee_emergency_contact_address'):
            raise serializers.ValidationError({
                'employee_emergency_contact_address': [
                    _("Address is required when the relationship is 'Others'.")
                ]
            })

    def _validate_not_own_number(self, data, employee):
        """An emergency contact the employee themselves answers is useless."""
        contact_no = normalize_contact_number(
            self.resolve(data, 'employee_emergency_contact_no')
        )
        if not (contact_no and employee):
            return

        own_numbers = EmployeeContactInformation.objects.filter(
            employee_id=employee
        ).values_list('employee_personal_contact_no', 'employee_alternative_contact_no').first()

        if not own_numbers:
            return

        normalized_own = {normalize_contact_number(number) for number in own_numbers if number}
        if contact_no in normalized_own:
            raise serializers.ValidationError({
                'employee_emergency_contact_no': [
                    _("The emergency contact number cannot be the employee's own contact number.")
                ]
            })

    def _validate_no_duplicate_contact(self, data, employee):
        contact_no = self.resolve(data, 'employee_emergency_contact_no')
        if not (contact_no and employee):
            return

        queryset = EmployeeEmergencyContactInformation.objects.filter(
            employee_id=employee,
            employee_emergency_contact_no=contact_no,
        )
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise serializers.ValidationError({
                'employee_emergency_contact_no': [
                    _("This emergency contact number is already registered for the employee.")
                ]
            })

    def _validate_contact_limit(self, employee):
        # Only a new record can push the employee past the limit.
        if self.instance is not None or not employee:
            return

        existing_count = EmployeeEmergencyContactInformation.objects.filter(
            employee_id=employee
        ).count()
        if existing_count >= MAX_EMERGENCY_CONTACTS_PER_EMPLOYEE:
            raise serializers.ValidationError({
                'employee_id': [
                    _(f"An employee can have at most {MAX_EMERGENCY_CONTACTS_PER_EMPLOYEE} emergency contacts.")
                ]
            })


class EmployeeEmergencyContactInformationCreateSerializer(
    EmployeeEmergencyContactInformationWriteSerializer
):
    pass


class EmployeeEmergencyContactInformationUpdateSerializer(
    EmployeeEmergencyContactInformationWriteSerializer
):

    class Meta(EmployeeEmergencyContactInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
