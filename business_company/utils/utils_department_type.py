from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import DepartmentType
from django.db import transaction
from django.db.models import Q
from ..serializers import CompanyListSerializer
from ..serializer.department_type_serializer import DepartmentTypeSerializer
from system_manager.utils.pagination import Pagination

class DepartmentTypeUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def department_type_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)

        return builder.build()

    def fetch_all_department_types(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = DepartmentType.objects.filter(company__id=company_id).order_by('-created_at')
            search = self.request.query_params.get("search")
            if search:
                queryset = queryset.filter(
                    Q(department_type__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = DepartmentTypeSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='DepartmentType',
                record_id='All'
            )
            return data
            
        except Exception:
            raise

    @transaction.atomic
    def create_department_type(self):
        try:
            serializer = DepartmentTypeSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='DepartmentType',
                record_id=instance.pk,
                changes=serializer.data
            )
            return DepartmentTypeSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def update_department_type(self,pk):
        try:
            department_type = get_object_or_404(DepartmentType,pk=pk)
            old_data = DepartmentTypeSerializer(department_type ,context={'request':self.request}).data
            serializer = DepartmentTypeSerializer(department_type , data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='DepartmentType',
                record_id=department_type .pk,
                changes=changes
            )
            return DepartmentTypeSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def delete_department_type(self,pk):
        try:
            department_type = get_object_or_404(DepartmentType,pk=pk)
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='DepartmentType',
                record_id=department_type.pk
            )
            department_type.delete()
        except Exception:
            raise