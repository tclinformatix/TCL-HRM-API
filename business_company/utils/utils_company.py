from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import Company
from django.db import transaction
from django.db.models import Q
from ..serializer.company_serializer import CompanyListSerializer,CompanyDetailSerializer,CompanyCreateSerializer,CompanyUpdateSerializer
from system_manager.utils.pagination import Pagination

class CompanyUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        industry = self.request.query_params.get("industry","false")
        company_group = self.request.query_params.get("company_group","false")

        if static == "true":
            builder.add_choices("company_type",Company.COMPANY_TYPES)
            builder.add_choices("status",Company.STATUS_CHOICES)
        if industry == "true":
            builder.add_industry()
        if company_group == "true":
            builder.add_company_group()

        return builder.build()

    def fetch_all_companies(self):
        try:
            queryset = Company.objects.select_related('company_group').order_by('-created_at')
            company_type = self.request.query_params.get("company_type")
            status_ = self.request.query_params.get("status")
            search = self.request.query_params.get("search")
            if company_type:
                queryset = queryset.filter(company_type=company_type)
            if status_:
                queryset = queryset.filter(status=status_)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)|
                    Q(short_name__icontains=search)|
                    Q(company_type__icontains=search)|
                    Q(city__icontains=search)|
                    Q(country__icontains=search)|
                    Q(status__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyListSerializer(page, many=True,context={'request':self.request})
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='Company',
                record_id='All'
            )
            return data
            
        except Exception:
            raise

    def details(self,pk):
        try:
            instance = get_object_or_404(Company.objects.select_related('company_group').prefetch_related('industries'),pk=pk)
            return CompanyDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_company(self):
        try:
            serializer = CompanyCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='Company',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company(self,pk):
        try:
            company = get_object_or_404(Company,pk=pk)
            old_data = CompanyDetailSerializer(company,context={'request':self.request}).data
            serializer = CompanyUpdateSerializer(company, data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='Company',
                record_id=company.pk,
                changes=changes
            )
            return CompanyDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company(self,pk):
        try:
            company = get_object_or_404(Company,pk=pk)
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='Company',
                record_id=company.pk
            )
            company.delete()
        except Exception:
            raise