from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeEducationalInformation
from .base_serializer import (
    EmployeeRelatedFieldsMixin,
    FileURLMixin,
    WriteValidationMixin,
)


# Degree -> the certificate field that proves it, ordered lowest to highest.
DEGREE_CERTIFICATE_FIELDS = (
    ('PSC', 'employee_psc_certificate'),
    ('JSC', 'employee_jsc_certificate'),
    ('SSC', 'employee_ssc_certificate'),
    ('HSC', 'employee_hsc_certificate'),
    ('Diploma', 'employee_diploma_certificate'),
    ('Bachelor', 'employee_bachelor_certificate'),
    ('Master', 'employee_master_certificate'),
    ('PhD', 'employee_phd_certificate'),
)

CERTIFICATE_FIELD_BY_DEGREE = dict(DEGREE_CERTIFICATE_FIELDS)
CERTIFICATE_FIELDS = tuple(field for _degree, field in DEGREE_CERTIFICATE_FIELDS)


class EmployeeEducationalInformationListSerializer(EmployeeRelatedFieldsMixin,
                                                   serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()
    uploaded_certificate_count = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeEducationalInformation
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'employee_highest_achieved_degree',
            'employee_highest_achieving_institution_name',
            'uploaded_certificate_count',
        ]

    def get_uploaded_certificate_count(self, obj):
        return sum(1 for field in CERTIFICATE_FIELDS if getattr(obj, field))


class EmployeeEducationalInformationDetailSerializer(EmployeeRelatedFieldsMixin,
                                                     FileURLMixin,
                                                     serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    employee_highest_achieved_degree_display = serializers.CharField(
        source='get_employee_highest_achieved_degree_display', read_only=True
    )

    employee_psc_certificate_url = serializers.SerializerMethodField()
    employee_jsc_certificate_url = serializers.SerializerMethodField()
    employee_ssc_certificate_url = serializers.SerializerMethodField()
    employee_hsc_certificate_url = serializers.SerializerMethodField()
    employee_diploma_certificate_url = serializers.SerializerMethodField()
    employee_bachelor_certificate_url = serializers.SerializerMethodField()
    employee_master_certificate_url = serializers.SerializerMethodField()
    employee_phd_certificate_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeEducationalInformation
        fields = [
            'id',
            'employee_id',
            'employee_details',
            'employee_highest_achieved_degree',
            'employee_highest_achieved_degree_display',
            'employee_highest_achieving_institution_name',
            'employee_psc_certificate', 'employee_psc_certificate_url',
            'employee_jsc_certificate', 'employee_jsc_certificate_url',
            'employee_ssc_certificate', 'employee_ssc_certificate_url',
            'employee_hsc_certificate', 'employee_hsc_certificate_url',
            'employee_diploma_certificate', 'employee_diploma_certificate_url',
            'employee_bachelor_certificate', 'employee_bachelor_certificate_url',
            'employee_master_certificate', 'employee_master_certificate_url',
            'employee_phd_certificate', 'employee_phd_certificate_url',
        ]

    def get_employee_psc_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_psc_certificate')

    def get_employee_jsc_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_jsc_certificate')

    def get_employee_ssc_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_ssc_certificate')

    def get_employee_hsc_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_hsc_certificate')

    def get_employee_diploma_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_diploma_certificate')

    def get_employee_bachelor_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_bachelor_certificate')

    def get_employee_master_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_master_certificate')

    def get_employee_phd_certificate_url(self, obj):
        return self.file_url_of(obj, 'employee_phd_certificate')


class EmployeeEducationalInformationWriteSerializer(WriteValidationMixin,
                                                    serializers.ModelSerializer):

    class Meta:
        model = EmployeeEducationalInformation
        fields = [
            'id',
            'employee_id',
            'employee_highest_achieved_degree',
            'employee_highest_achieving_institution_name',
            'employee_psc_certificate',
            'employee_jsc_certificate',
            'employee_ssc_certificate',
            'employee_hsc_certificate',
            'employee_diploma_certificate',
            'employee_bachelor_certificate',
            'employee_master_certificate',
            'employee_phd_certificate',
        ]

    def validate_employee_highest_achieving_institution_name(self, value):
        value = (value or '').strip()
        if not value:
            raise serializers.ValidationError(_("Institution name is required."))
        return value

    def validate(self, data):
        #self._validate_highest_degree_certificate(data)
        return data

    def _validate_highest_degree_certificate(self, data):
        """
        The certificate proving the highest achieved degree must be on file.
        Changing the highest degree therefore requires the new certificate.
        """
        degree = self.resolve(data, 'employee_highest_achieved_degree')
        certificate_field = CERTIFICATE_FIELD_BY_DEGREE.get(degree)
        if not certificate_field:
            return

        if not self.resolve(data, certificate_field):
            raise serializers.ValidationError({
                certificate_field: [
                    _(f"This certificate is required when the highest achieved degree is '{degree}'.")
                ]
            })


class EmployeeEducationalInformationCreateSerializer(EmployeeEducationalInformationWriteSerializer):
    pass


class EmployeeEducationalInformationUpdateSerializer(EmployeeEducationalInformationWriteSerializer):

    class Meta(EmployeeEducationalInformationWriteSerializer.Meta):
        read_only_fields = ['employee_id']
