from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination
from system_manager.utils.query_params import csv_params
from business_company.serializers import CompanyListSerializer
from ...models import LoanType, EmployeeLoan
from ...serializers import (
    LoanTypeListSerializer,
    LoanTypeDetailSerializer,
    LoanTypeCreateSerializer,
    LoanTypeUpdateSerializer,
)


class LoanTypeUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("repayment_types", LoanType.REPAYMENT_TYPE_CHOICES)
            builder.add_choices("max_loan_calculation_types", LoanType.MAX_LOAN_CALCULATION_CHOICES)
            builder.add_choices("interest_methods", LoanType.INTEREST_METHOD_CHOICES)
        return builder.build()

    def _get_loan_type(self, pk, lock=False):
        queryset = LoanType.objects.select_related('company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        loan_type = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(self.request, loan_type.company_id)
        return loan_type

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            is_active = self.request.query_params.get("is_active")
            allow_multiple = self.request.query_params.get("allow_multiple")
            repayment_types = csv_params(self.request.query_params.get("repayment_type"))
            calculation_types = csv_params(self.request.query_params.get("max_loan_calculation_type"))
            interest_methods = csv_params(self.request.query_params.get("interest_method"))
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = LoanType.objects.filter(company_id=company_id).order_by("-created_at")

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if allow_multiple in ("true", "false"):
                queryset = queryset.filter(allow_multiple=allow_multiple == "true")
            if repayment_types:
                queryset = queryset.filter(repayment_type__in=repayment_types)
            if calculation_types:
                queryset = queryset.filter(max_loan_calculation_type__in=calculation_types)
            if interest_methods:
                queryset = queryset.filter(interest_method__in=interest_methods)
            if search:
                queryset = queryset.filter(Q(loan_code__icontains=search) | Q(loan_name__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = LoanTypeListSerializer(page, many=True)
            return paginator.get_paginated_response(serializer.data)
        except Exception:
            raise

    def details(self, pk):
        try:
            return LoanTypeDetailSerializer(self._get_loan_type(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = LoanTypeCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            loan_type = serializer.save()
            data = LoanTypeDetailSerializer(loan_type).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='LoanType',
                record_id=loan_type.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            loan_type = self._get_loan_type(pk, lock=True)
            old_data = LoanTypeDetailSerializer(loan_type).data
            serializer = LoanTypeUpdateSerializer(loan_type, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            loan_type = serializer.save()
            new_data = LoanTypeDetailSerializer(loan_type).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='LoanType',
                record_id=pk,
                changes=self._get_changes(old_data, new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            loan_type = self._get_loan_type(pk, lock=True)
            # EmployeeLoan.loan_type cascades, so deleting a type that any loan uses -
            # settled or rejected ones included - would silently erase loan history.
            if EmployeeLoan.objects.filter(loan_type=loan_type).exists():
                raise ValidationError(
                    "Cannot delete a loan type that has loans recorded against it. Deactivate it instead."
                )
            loan_type_data = LoanTypeDetailSerializer(loan_type).data
            loan_type.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='LoanType',
                record_id=pk,
                changes=loan_type_data
            )
            return {"detail": "Loan type deleted successfully."}
        except Exception:
            raise
