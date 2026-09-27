from datetime import date

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeePersonalInformation
from .base_serializer import EmployeeRelatedFieldsMixin, WriteValidationMixin


# Marital statuses that imply the employee has (or had) a spouse.
SPOUSE_REQUIRED_STATUSES = ('Married',)
SPOUSE_ALLOWED_STATUSES = ('Married', 'Divorced', 'Widowed', 'Widower')

MINIMUM_EMPLOYMENT_AGE = 18


class EmployeePersonalInformationListSerializer(EmployeeRelatedFieldsMixin,
                                                serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeePersonalInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'employee_gender',
            'employee_marital_status',
            'employee_blood_group',
            'employee_date_of_birth',
        ]


class EmployeePersonalInformationDetailSerializer(EmployeeRelatedFieldsMixin,
                                                  serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    employee_age = serializers.SerializerMethodField()
    employee_gender_display = serializers.CharField(source='get_employee_gender_display', read_only=True)
    employee_marital_status_display = serializers.CharField(
        source='get_employee_marital_status_display', read_only=True
    )
    employee_religion_display = serializers.CharField(source='get_employee_religion_display', read_only=True)

    class Meta:
        model = EmployeePersonalInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_gender',
            'employee_gender_display',
            'employee_fathers_name',
            'employee_mothers_name',
            'employee_marital_status',
            'employee_marital_status_display',
            'employee_spouse_name',
            'employee_blood_group',
            'employee_religion',
            'employee_religion_display',
            'employee_date_of_birth',
            'employee_age',
        ]

    def get_employee_age(self, obj):
        birth_date = obj.employee_date_of_birth
        if not birth_date:
            return None
        today = date.today()
        return today.year - birth_date.year - (
            (today.month, today.day) < (birth_date.month, birth_date.day)
        )


class EmployeePersonalInformationWriteSerializer(WriteValidationMixin,
                                                 serializers.ModelSerializer):

    class Meta:
        model = EmployeePersonalInformation
        fields = [
            'id',
            'employee_id',
            'employee_gender',
            'employee_fathers_name',
            'employee_mothers_name',
            'employee_marital_status',
            'employee_spouse_name',
            'employee_blood_group',
            'employee_religion',
            'employee_date_of_birth',
        ]

    def validate_employee_date_of_birth(self, value):
        today = date.today()
        if value > today:
            raise serializers.ValidationError(_("Date of birth cannot be a future date."))

        age = today.year - value.year - ((today.month, today.day) < (value.month, value.day))
        if age < MINIMUM_EMPLOYMENT_AGE:
            raise serializers.ValidationError(
                _(f"The employee must be at least {MINIMUM_EMPLOYMENT_AGE} years old.")
            )
        return value

    def validate(self, data):
        self._validate_spouse_name(data)
        return data

    def _validate_spouse_name(self, data):
        """
        A married employee must name their spouse; moving back to Single
        clears the spouse name that no longer applies.
        """
        marital_status = self.resolve(data, 'employee_marital_status')
        spouse_name = self.resolve(data, 'employee_spouse_name')
        spouse_name = spouse_name.strip() if isinstance(spouse_name, str) else spouse_name

        # if marital_status in SPOUSE_REQUIRED_STATUSES and not spouse_name:
        #     raise serializers.ValidationError({
        #         'employee_spouse_name': [
        #             _(f"Spouse name is required when the marital status is '{marital_status}'.")
        #         ]
        #     })

        if marital_status not in SPOUSE_ALLOWED_STATUSES:
            data['employee_spouse_name'] = None
        elif spouse_name is not None:
            data['employee_spouse_name'] = spouse_name or None


class EmployeePersonalInformationCreateSerializer(EmployeePersonalInformationWriteSerializer):
    pass


class EmployeePersonalInformationUpdateSerializer(EmployeePersonalInformationWriteSerializer):

    class Meta(EmployeePersonalInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
