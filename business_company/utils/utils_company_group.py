from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import CompanyGroup
from django.db import transaction
from django.db.models import Q
from ..serializer.company_group_serializer import CompanyGroupListSerializer,CompanyGroupDetailSerializer,CompanyGroupCreateSerializer,CompanyGroupUpdateSerializer
from system_manager.utils.pagination import Pagination

class CompanyGroupUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def fetch_all_company_groups(self):
        try:
            queryset = CompanyGroup.objects.all().order_by('-created_at')
            search = self.request.query_params.get("search")
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)|
                    Q(website__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyGroupListSerializer(page, many=True,context={'request':self.request})
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyGroup',
                record_id='All'
            )
            return data
            
        except Exception:
            raise

    def details(self,pk):
        try:
            instance = get_object_or_404(CompanyGroup,pk=pk)
            return CompanyGroupDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_company_group(self):
        try:
            serializer = CompanyGroupCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyGroup',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyGroupDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company_group(self,pk):
        try:
            company_group = get_object_or_404(CompanyGroup,pk=pk)
            old_data = CompanyGroupDetailSerializer(company_group).data
            serializer = CompanyGroupUpdateSerializer(company_group, data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyGroup',
                record_id=company_group.pk,
                changes=changes
            )
            return CompanyGroupDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company_group(self,pk):
        try:
            company_group = get_object_or_404(CompanyGroup,pk=pk)
            if company_group.company.exists():
                raise ValidationError("This company group cannot be deleted because it is associated with one company.")
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyGroup',
                record_id=company_group.pk
            )
            company_group.delete()
        except Exception:
            raise