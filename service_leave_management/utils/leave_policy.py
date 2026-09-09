from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from ..models import CompanyLeavePolicy, LeaveRequest
from ..serializer.leave_policy_serializer import (
    CompanyLeavePolicyListSerializer,
    CompanyLeavePolicyDetailSerializer,
    CompanyLeavePolicyCreateSerializer,
    CompanyLeavePolicyUpdateSerializer,
)
from rest_framework.exceptions import ValidationError
from system_manager.utils.metadata_builder import MetadataBuilder
from business_company.serializers import CompanyListSerializer
from system_manager.utils.pagination import Pagination


class CompanyLeavePolicyUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","true")
        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)

        return builder.build()

    def fetch(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = CompanyLeavePolicy.objects.filter(company__id=company_id).order_by('-pk')
            
            is_active = self.request.query_params.get('is_active')
            search = self.request.query_params.get('search')
            if is_active is not None and is_active != '':
                queryset = queryset.filter(is_active=str(is_active).lower() == 'true')
            if search:
                queryset = queryset.filter(
                    Q(leave_type__icontains=search) | Q(company__name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyLeavePolicyListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyLeavePolicy',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def get_details(self, pk):
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            PrivateUserData.can_action(self.request,policy.company.pk)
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
            company = self.request.data.get('company')
            PrivateUserData.can_action(self.request,company)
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
            PrivateUserData.can_action(self.request,policy.company.pk)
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
            PrivateUserData.can_action(self.request,policy.company.pk)
            policy_data = CompanyLeavePolicyDetailSerializer(policy).data
            if LeaveRequest.objects.filter(leave_policy=policy).exists():
                raise ValidationError("Cannot delete leave policy as it is associated with existing leave requests.")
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
