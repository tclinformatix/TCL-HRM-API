from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from ..models import CompanyLeavePolicy
from ..serializer.leave_policy_serializer import (
    CompanyLeavePolicyListSerializer,
    CompanyLeavePolicyDetailSerializer,
    CompanyLeavePolicyCreateSerializer,
    CompanyLeavePolicyUpdateSerializer,
)


class CompanyLeavePolicyUtils(AuditLogMixin):
    """Business logic for HR/Admin management of company leave policies."""

    def __init__(self, request):
        self.request = request

    def _get_queryset(self):
        companies, _locations = PrivateUserData._get_user_company_and_location(self.request)
        return CompanyLeavePolicy.objects.filter(company__in=companies)

    def fetch(self):
        try:
            queryset = self._get_queryset()

            company_id = self.request.query_params.get('company_id')
            is_active = self.request.query_params.get('is_active')
            search = self.request.query_params.get('search')

            if company_id:
                queryset = queryset.filter(company_id=company_id)
            if is_active is not None and is_active != '':
                queryset = queryset.filter(is_active=str(is_active).lower() == 'true')
            if search:
                queryset = queryset.filter(
                    Q(leave_type__icontains=search) | Q(company__name__icontains=search)
                )

            serializer = CompanyLeavePolicyListSerializer(queryset, many=True)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyLeavePolicy',
                record_id='all',
            )
            return serializer.data
        except Exception:
            raise

    def get_details(self, pk):
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyLeavePolicy',
                record_id=f'{pk}',
            )
            return CompanyLeavePolicyDetailSerializer(policy).data
        except Exception:
            raise

    @transaction.atomic
    def create_policy(self):
        try:
            serializer = CompanyLeavePolicyCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            policy = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyLeavePolicy',
                record_id=str(policy.id),
                changes=serializer.data,
            )
            return CompanyLeavePolicyDetailSerializer(policy).data
        except Exception:
            raise

    @transaction.atomic
    def update_policy(self, pk):
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            old_data = CompanyLeavePolicyDetailSerializer(policy).data

            serializer = CompanyLeavePolicyUpdateSerializer(policy, data=self.request.data)
            serializer.is_valid(raise_exception=True)
            policy = serializer.save()

            new_data = CompanyLeavePolicyDetailSerializer(policy).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyLeavePolicy',
                record_id=pk,
                changes=changes,
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete_policy(self, pk):
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            policy_data = CompanyLeavePolicyDetailSerializer(policy).data
            policy.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyLeavePolicy',
                record_id=pk,
                changes=policy_data,
            )
            return None
        except Exception:
            raise
