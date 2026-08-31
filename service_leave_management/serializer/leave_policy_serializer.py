from rest_framework import serializers
from ..models import CompanyLeavePolicy


class CompanyLeavePolicyListSerializer(serializers.ModelSerializer):
    company = serializers.SerializerMethodField()

    class Meta:
        model = CompanyLeavePolicy
        fields = [
            'id',
            'company',
            'leave_type',
            'leave_days_per_year',
            'is_paid',
            'include_earned_leave',
            'is_special_leave',
            'is_active',
            'created_at',
        ]

    def get_company(self, obj):
        if obj.company:
            return {'id': obj.company.id, 'name': obj.company.name}
        return {}


class CompanyLeavePolicyDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.SerializerMethodField()

    class Meta:
        model = CompanyLeavePolicy
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

    def get_company_name(self, obj):
        return obj.company.name if obj.company else None


class CompanyLeavePolicyCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyLeavePolicy
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')


class CompanyLeavePolicyUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyLeavePolicy
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'company')
