from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from ..models import CompanySalaryAppraisalSettings
from ..serializers.company_salary_appraisal_settings_serializer import (
    CompanySalaryAppraisalSettingsCreateSerializer,
    CompanySalaryAppraisalSettingsDetailSerializer,
    CompanySalaryAppraisalSettingsListSerializer,
    CompanySalaryAppraisalSettingsUpdateSerializer,
)

MODEL_NAME = 'CompanySalaryAppraisalSettings'


class CompanySalaryAppraisalSettingsUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        if self.request.query_params.get("static", "false") == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
        if self.request.query_params.get("employee", "false") == "true":
            builder.add_employee(status=['Active'])
        return builder.build()

    def _get_settings(self, pk, lock=False):
        queryset = CompanySalaryAppraisalSettings.objects.select_related('company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        settings = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(self.request, settings.company_id)
        return settings

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = CompanySalaryAppraisalSettings.objects.select_related('company').filter(
                company_id=company_id
            ).order_by('-id')

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            data = paginator.get_paginated_response(CompanySalaryAppraisalSettingsListSerializer(page, many=True).data)
            self.log_action(request=self.request, action='READ', model_name=MODEL_NAME, record_id='all')
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return CompanySalaryAppraisalSettingsDetailSerializer(self._get_settings(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = CompanySalaryAppraisalSettingsCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            settings = serializer.save()
            data = CompanySalaryAppraisalSettingsDetailSerializer(settings).data
            self.log_action(request=self.request, action='CREATE', model_name=MODEL_NAME, record_id=settings.pk, changes=data)
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            settings = self._get_settings(pk, lock=True)
            old_data = CompanySalaryAppraisalSettingsDetailSerializer(settings).data
            serializer = CompanySalaryAppraisalSettingsUpdateSerializer(settings, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            settings = serializer.save()
            new_data = CompanySalaryAppraisalSettingsDetailSerializer(settings).data
            self.log_action(
                request=self.request, action='UPDATE', model_name=MODEL_NAME, record_id=pk,
                changes=self._get_changes(old_data, new_data),
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            settings = self._get_settings(pk, lock=True)
            if settings.salaryincrementrequest_set.exists():
                raise ValidationError("Cannot delete settings that salary increment requests belong to.")
            data = CompanySalaryAppraisalSettingsDetailSerializer(settings).data
            settings.delete()
            self.log_action(request=self.request, action='DELETE', model_name=MODEL_NAME, record_id=pk, changes=data)
            return {"detail": "Salary appraisal settings deleted successfully."}
        except Exception:
            raise
