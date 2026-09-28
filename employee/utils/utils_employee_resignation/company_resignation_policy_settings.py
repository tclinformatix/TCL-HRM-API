from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from ...models import CompanyResignationPolicySettings
from ...serializer.employee_resignation.company_resignation_policy_settings_serializer import CompanyResignationPolicySettingsSerializer


class CompanyResignationPolicySettingsUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        return builder.build()

    def _get_policy(self,pk,lock=False):
        queryset = CompanyResignationPolicySettings.objects.select_related('company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        policy = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(self.request,policy.company.pk)
        return policy

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            search = self.request.query_params.get("search")
            queryset = CompanyResignationPolicySettings.objects.select_related('company').filter(
                company__id=company_id
            ).annotate(
                resignation_count=Count('employee_resignation')
            ).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(notice_period_name__icontains=search)|
                    Q(description__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyResignationPolicySettingsSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyResignationPolicySettings',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            return CompanyResignationPolicySettingsSerializer(self._get_policy(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company is required")
            PrivateUserData.can_action(self.request,company_id)

            serializer = CompanyResignationPolicySettingsSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            policy = serializer.save()
            data = CompanyResignationPolicySettingsSerializer(policy).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyResignationPolicySettings',
                record_id=policy.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            policy = self._get_policy(pk,lock=True)
            old_data = CompanyResignationPolicySettingsSerializer(policy).data
            serializer = CompanyResignationPolicySettingsSerializer(policy,data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            policy = serializer.save()
            new_data = CompanyResignationPolicySettingsSerializer(policy).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyResignationPolicySettings',
                record_id=pk,
                changes=self._get_changes(old_data,new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            policy = self._get_policy(pk,lock=True)
            if policy.employee_resignation.exists():
                raise ValidationError("Cannot delete resignation policy that is being used in employee resignations.")
            policy_data = CompanyResignationPolicySettingsSerializer(policy).data
            policy.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyResignationPolicySettings',
                record_id=pk,
                changes=policy_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise
