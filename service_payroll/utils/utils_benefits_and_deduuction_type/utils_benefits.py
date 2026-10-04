from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination
from business_company.serializers import CompanyListSerializer
from ...models import AllowanceType
from ...serializers import (
    AllowanceTypeListSerializer,
    AllowanceTypeDetailSerializer,
    AllowanceTypeCreateSerializer,
    AllowanceTypeUpdateSerializer,
)


class AllowanceTypeUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("calculation_types", AllowanceType.CALCULATION_TYPE_CHOICES)
        return builder.build()

    def _get_allowance_type(self, pk, lock=False):
        queryset = AllowanceType.objects.select_related('company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        allowance_type = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(self.request, allowance_type.company_id)
        return allowance_type

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            is_active = self.request.query_params.get("is_active")
            is_taxable = self.request.query_params.get("is_taxable")
            is_mandatory = self.request.query_params.get("is_mandatory")
            calculation_type = self.request.query_params.get("calculation_type")
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = AllowanceType.objects.filter(company_id=company_id).order_by("-created_at")

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if is_taxable in ("true", "false"):
                queryset = queryset.filter(is_taxable=is_taxable == "true")
            if is_mandatory in ("true", "false"):
                queryset = queryset.filter(is_mandatory=is_mandatory == "true")
            if calculation_type:
                queryset = queryset.filter(calculation_type=calculation_type)
            if search:
                queryset = queryset.filter(Q(allowance_code__icontains=search) | Q(allowance_name__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = AllowanceTypeListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='AllowanceType',
                record_id='All'
            )
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return AllowanceTypeDetailSerializer(self._get_allowance_type(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = AllowanceTypeCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            allowance_type = serializer.save()
            data = AllowanceTypeDetailSerializer(allowance_type).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='AllowanceType',
                record_id=allowance_type.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            allowance_type = self._get_allowance_type(pk, lock=True)
            old_data = AllowanceTypeDetailSerializer(allowance_type).data
            serializer = AllowanceTypeUpdateSerializer(allowance_type, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            allowance_type = serializer.save()
            new_data = AllowanceTypeDetailSerializer(allowance_type).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='AllowanceType',
                record_id=pk,
                changes=self._get_changes(old_data, new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            allowance_type = self._get_allowance_type(pk, lock=True)
            allowance_type_data = AllowanceTypeDetailSerializer(allowance_type).data
            allowance_type.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='AllowanceType',
                record_id=pk,
                changes=allowance_type_data
            )
            return {"detail": "Allowance type deleted successfully."}
        except Exception:
            raise
