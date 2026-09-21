from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import CompanyLocation
from django.db import transaction
from django.db.models import Q
from ..serializers import CompanyListSerializer
from ..serializer.company_location_serializer import CompanyLocationListSerializer,CompanyLocationDetailSerializer,CompanyLocationCreateSerializer,CompanyLocationUpdateSerializer
from system_manager.utils.pagination import Pagination

class CompanyLocationUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_location_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        company = self.request.query_params.get("company","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("location_type",CompanyLocation.LOCATION_TYPES)
        if company == "true":
            builder.add_company()

        return builder.build()

    def fetch_all_company_locations(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = CompanyLocation.objects.select_related('company').filter(company__id=company_id).order_by('-created_at')
            location_type = self.request.query_params.get("location_type")
            search = self.request.query_params.get("search")

            if location_type:
                queryset = queryset.filter(location_type=location_type)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)|
                    Q(location_code__icontains=search)|
                    Q(short_name__icontains=search)|
                    Q(location_type__icontains=search)|
                    Q(city__icontains=search)|
                    Q(country__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyLocationListSerializer(page, many=True,context={'request':self.request})
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyLocation',
                record_id='All'
            )
            return data
            
        except Exception:
            raise

    def details(self,pk):
        try:
            instance = get_object_or_404(CompanyLocation.objects.select_related('company'),pk=pk)
            return CompanyLocationDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_company_location(self):
        try:
            serializer = CompanyLocationCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyLocation',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyLocationDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company_location(self,pk):
        try:
            company_location = get_object_or_404(CompanyLocation,pk=pk)
            old_data = CompanyLocationDetailSerializer(company_location ,context={'request':self.request}).data
            serializer = CompanyLocationUpdateSerializer(company_location , data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyLocation',
                record_id=company_location .pk,
                changes=changes
            )
            return CompanyLocationDetailSerializer(instance,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company_location(self,pk):
        try:
            company_location = get_object_or_404(CompanyLocation,pk=pk)
            if company_location.company.exists():
                raise ValidationError("This Location is associated with a Company. Cannot delete.")
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyLocation',
                record_id=company_location.pk
            )
            company_location.delete()
        except Exception:
            raise