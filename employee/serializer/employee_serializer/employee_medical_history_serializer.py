from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeMedicalHistory
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    WriteValidationMixin,
    blank_to_none,
)


CONDITION_FIELDS = (
    ('asthma_history', 'Asthma'),
    ('diabetes_history', 'Diabetes'),
    ('heart_disease_history', 'Heart Disease'),
    ('epilepsy_history', 'Epilepsy'),
    ('kidney_disease_history', 'Kidney Disease'),
    ('blood_pressure_history', 'Blood Pressure'),
)


class EmployeeMedicalHistoryListSerializer(EmployeeRelatedFieldsMixin,
                                           serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()
    has_medical_condition = serializers.SerializerMethodField()
    reported_conditions = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeMedicalHistory
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'has_medical_condition',
            'reported_conditions',
        ]

    def get_has_medical_condition(self, obj):
        return any(getattr(obj, field_name) for field_name, _label in CONDITION_FIELDS) or bool(
            obj.allergy_history
        )

    def get_reported_conditions(self, obj):
        return [label for field_name, label in CONDITION_FIELDS if getattr(obj, field_name)]


class EmployeeMedicalHistoryDetailSerializer(EmployeeRelatedFieldsMixin,
                                             serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    employee_blood_group = serializers.SerializerMethodField()
    reported_conditions = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeMedicalHistory
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_blood_group',
            'asthma_history',
            'diabetes_history',
            'heart_disease_history',
            'epilepsy_history',
            'kidney_disease_history',
            'blood_pressure_history',
            'allergy_history',
            'reported_conditions',
        ]

    def get_reported_conditions(self, obj):
        return [label for field_name, label in CONDITION_FIELDS if getattr(obj, field_name)]

    def get_employee_blood_group(self, obj):
        personal_information = getattr(obj.employee_id, 'employeepersonalinformation', None)
        return personal_information.employee_blood_group if personal_information else None


class EmployeeMedicalHistoryWriteSerializer(WriteValidationMixin,
                                            serializers.ModelSerializer):

    class Meta:
        model = EmployeeMedicalHistory
        fields = [
            'id',
            'employee_id',
            'asthma_history',
            'diabetes_history',
            'heart_disease_history',
            'epilepsy_history',
            'kidney_disease_history',
            'blood_pressure_history',
            'allergy_history',
        ]

    def validate_allergy_history(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate(self, data):
        self._validate_allergy_detail_length(data)
        return data

    def _validate_allergy_detail_length(self, data):
        """A recorded allergy needs enough text to be actionable in an emergency."""
        allergy_history = self.resolve(data, 'allergy_history')
        if allergy_history and len(allergy_history) < 3:
            raise serializers.ValidationError({
                'allergy_history': [
                    _("Describe the allergy in at least 3 characters, or leave the field empty.")
                ]
            })


class EmployeeMedicalHistoryCreateSerializer(EmployeeMedicalHistoryWriteSerializer):
    pass


class EmployeeMedicalHistoryUpdateSerializer(EmployeeMedicalHistoryWriteSerializer):

    class Meta(EmployeeMedicalHistoryWriteSerializer.Meta):
        read_only_fields = ['employee_id']
