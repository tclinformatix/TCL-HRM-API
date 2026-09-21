from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import Industry
from django.db import transaction
from django.db.models import Q
from ..serializer.industry_serializer import IndustrySerializer
from system_manager.utils.pagination import Pagination

class IndustryUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def industry_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")

        if static == "true":
            builder.add_choices("industry_type",Industry.INDUSTRY_TYPES)

        return builder.build()

    def fetch_all_industries(self):
        try:
            queryset = Industry.objects.all()

            industry_type = self.request.query_params.get("industry_type")
            search = self.request.query_params.get("search")
            if industry_type:
                queryset = queryset.filter(industry_type=industry_type).order_by('-created_at','-pk')
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)|
                    Q(industry_type__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = IndustrySerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='Industry',
                record_id='All'
            )
            return data
            
        except Exception:
            raise

    @transaction.atomic
    def create_industry(self):
        try:
            serializer = IndustrySerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='Industry',
                record_id=instance.pk,
                changes=serializer.data
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def update_industry(self,pk):
        try:
            industry = get_object_or_404(Industry,pk=pk)
            old_data = IndustrySerializer(industry).data
            serializer = IndustrySerializer(industry, data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            changes = changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='Industry',
                record_id=industry.pk,
                changes=changes
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def delete_industry(self,pk):
        try:
            industry = get_object_or_404(Industry,pk=pk)
            if industry.companies.exists():
                raise ValidationError("This industry cannot be deleted because it is associated with one or more companies.")
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='Industry',
                record_id=industry.pk
            )
            industry.delete()
        except Exception:
            raise