from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import CompanyResignationPolicySettings
from ..employee_serializer.base_serializer import blank_to_none

MAX_NOTICE_PERIOD_DAYS = 365


class CompanyResignationPolicySettingsSerializer(serializers.ModelSerializer):

    company_name = serializers.CharField(source='company.name', read_only=True)
    resignation_count = serializers.SerializerMethodField()

    class Meta:
        model = CompanyResignationPolicySettings
        fields = [
            'id',
            'company',
            'company_name',
            'notice_period_name',
            'notice_period_days',
            'description',
            'resignation_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ('id', 'company_name', 'resignation_count', 'created_at', 'updated_at')

    def get_resignation_count(self, obj):
        # Annotated by the list query; fall back to a count for single records.
        count = getattr(obj, 'resignation_count', None)
        return count if count is not None else obj.employee_resignation.count()

    def validate_notice_period_name(self, value):
        value = value.strip() if isinstance(value, str) else value
        if not value:
            raise serializers.ValidationError(_("Notice period name is required."))
        return value

    def validate_notice_period_days(self, value):
        if value > MAX_NOTICE_PERIOD_DAYS:
            raise serializers.ValidationError(_(f"Notice period cannot exceed {MAX_NOTICE_PERIOD_DAYS} days."))
        return value

    def validate_description(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate_company(self, value):
        # A policy may already be attached to resignations of this company.
        if self.instance is not None and value != self.instance.company:
            raise serializers.ValidationError(_("Company of a resignation policy cannot be changed."))
        return value

    def validate(self, data):
        company = data.get('company', getattr(self.instance, 'company', None))
        notice_period_name = data.get('notice_period_name', getattr(self.instance, 'notice_period_name', None))

        if company and notice_period_name:
            queryset = CompanyResignationPolicySettings.objects.filter(
                company=company,
                notice_period_name__iexact=notice_period_name,
            )
            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)
            if queryset.exists():
                raise serializers.ValidationError({
                    'notice_period_name': _(f'Resignation policy "{notice_period_name}" already exists for this company.')
                })
        return data
