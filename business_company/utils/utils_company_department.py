from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import CompanyDepartment, CompanyLocation, DepartmentType
from django.db import transaction
from django.db.models import Q
from ..serializers import CompanyListSerializer
from ..serializer.company_location_serializer import CompanyLocationDropdownSerializer
from ..serializer.department_type_serializer import DepartmentTypeSerializer
from ..serializer.company_department_serializer import (
    CompanyDepartmentListSerializer,
    CompanyDepartmentDropdownSerializer,
    CompanyDepartmentDetailSerializer,
    CompanyDepartmentCreateSerializer,
    CompanyDepartmentUpdateSerializer,
)
from system_manager.utils.pagination import Pagination


class CompanyDepartmentUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_department_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        location = self.request.query_params.get("location", "false")
        department = self.request.query_params.get("department", "false")
        department_type = self.request.query_params.get("department_type", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)

        if location == "true":
            builder.add_location()

        if department == "true":
            builder.add_department(key="parent_departments")

        if department_type == "true":
            builder.require_company()
            builder.add_queryset(
                key="department_types",
                queryset=DepartmentType.objects.filter(company__id=builder.company_id).order_by('-created_at'),
                values=["id", "department_type", "description"],
                search=self.request.query_params.get("department_type_search"),
                search_fields=["department_type", "description"],
                limit=20
            )

        return builder.build()

    def fetch_all_company_departments(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")

            queryset = (
                CompanyDepartment.objects.select_related('company', 'location', 'parent_department')
                .prefetch_related('department_type')
                .filter(company__id=company_id)
                .order_by('-created_at')
            )

            location_id = self.request.query_params.get("location_id")
            department_type_id = self.request.query_params.get("department_type_id")
            search = self.request.query_params.get("search")

            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if department_type_id:
                queryset = queryset.filter(department_type__id=department_type_id)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search) |
                    Q(department_code__icontains=search) |
                    Q(department_id_prefix__icontains=search) |
                    Q(location__name__icontains=search) |
                    Q(department_type__department_type__icontains=search)
                ).distinct()

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyDepartmentListSerializer(page, many=True, context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyDepartment',
                record_id='All'
            )
            return data

        except Exception:
            raise

    def details(self, pk):
        try:
            instance = get_object_or_404(
                CompanyDepartment.objects.select_related('company', 'location', 'parent_department')
                .prefetch_related('department_type'),
                pk=pk
            )
            return CompanyDepartmentDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_company_department(self):
        try:
            serializer = CompanyDepartmentCreateSerializer(data=self.request.data, context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyDepartment',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyDepartmentDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company_department(self, pk):
        try:
            company_department = get_object_or_404(CompanyDepartment, pk=pk)
            old_data = CompanyDepartmentDetailSerializer(company_department, context={'request': self.request}).data
            serializer = CompanyDepartmentUpdateSerializer(
                company_department, data=self.request.data, partial=True, context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyDepartment',
                record_id=company_department.pk,
                changes=changes
            )
            return CompanyDepartmentDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company_department(self, pk):
        try:
            company_department = get_object_or_404(CompanyDepartment, pk=pk)
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyDepartment',
                record_id=company_department.pk
            )
            company_department.delete()
        except Exception:
            raise
