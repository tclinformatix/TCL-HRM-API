from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination
from business_company.serializers import CompanyListSerializer
from ...models import DeductionType
from ...serializers import (
    DeductionTypeListSerializer,
    DeductionTypeDetailSerializer,
    DeductionTypeCreateSerializer,
    DeductionTypeUpdateSerializer,
)


class DeductionTypeUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("calculation_types", DeductionType.CALCULATION_TYPE_CHOICES)
            builder.add_choices("categories", DeductionType.DEDUCTION_CATEGORY_CHOICES)
        return builder.build()

    def _get_deduction_type(self, pk, lock=False):
        queryset = DeductionType.objects.select_related('company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        deduction_type = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(self.request, deduction_type.company_id)
        return deduction_type

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            is_active = self.request.query_params.get("is_active")
            is_mandatory = self.request.query_params.get("is_mandatory")
            category = self.request.query_params.get("category")
            calculation_type = self.request.query_params.get("calculation_type")
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = DeductionType.objects.filter(company_id=company_id).order_by("-created_at")

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if is_mandatory in ("true", "false"):
                queryset = queryset.filter(is_mandatory=is_mandatory == "true")
            if category:
                queryset = queryset.filter(category=category)
            if calculation_type:
                queryset = queryset.filter(calculation_type=calculation_type)
            if search:
                queryset = queryset.filter(Q(deduction_code__icontains=search) | Q(deduction_name__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = DeductionTypeListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='DeductionType',
                record_id='All'
            )
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return DeductionTypeDetailSerializer(self._get_deduction_type(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = DeductionTypeCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            deduction_type = serializer.save()
            data = DeductionTypeDetailSerializer(deduction_type).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='DeductionType',
                record_id=deduction_type.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            deduction_type = self._get_deduction_type(pk, lock=True)
            old_data = DeductionTypeDetailSerializer(deduction_type).data
            serializer = DeductionTypeUpdateSerializer(deduction_type, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            deduction_type = serializer.save()
            new_data = DeductionTypeDetailSerializer(deduction_type).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='DeductionType',
                record_id=pk,
                changes=self._get_changes(old_data, new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            deduction_type = self._get_deduction_type(pk, lock=True)
            deduction_type_data = DeductionTypeDetailSerializer(deduction_type).data
            deduction_type.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='DeductionType',
                record_id=pk,
                changes=deduction_type_data
            )
            return {"detail": "Deduction type deleted successfully."}
        except Exception:
            raise
