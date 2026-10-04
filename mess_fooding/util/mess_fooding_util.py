from django.db.models import Q
from ..models import MessFooding
from ..serializer.mess_fooding_serializer import (MessFoodingListSerializer,MessFoodingDetailSerializer,
                                                  MessFoodingCreateSerializer,MessFoodingUpdateSerializer)
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from django.db import transaction
from rest_framework.exceptions import ValidationError
import logging

logger=logging.getLogger(__name__)

class MessFoodingUtil(AuditLogMixin):


    def __init__(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get('static','false')
        location = self.request.query_params.get('location','false')

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        return builder.build()

    def fetch_mess_fooding(self):
        try:
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            search = self.request.query_params.get('search')

            if not company_id:
                raise ValidationError("Company ID is required")

            if company_id and location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)
            
            qs = MessFooding.objects.filter(company__id=company_id,location__in=self.locations).order_by('-created_at')

            if location_id:
                qs = qs.filter(location__id = location_id)
            if search:
                qs = qs.filter(location__name__icontains=search)

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)

            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFooding',
                record_id='all'
            )

            return data

        except Exception:
            raise

    def ensure_accessible(self, pk):
        """Raise unless the caller's companies and locations cover record ``pk``.

        Used by the history endpoint, which reads the audit log by record id alone.
        """
        instance = MessFooding.objects.get(company__in=self.companies,location__in=self.locations,pk=pk)
        PrivateUserData.can_action(self.request,instance.company.id,instance.location.id)

    def get_mess_fooding(self,pk):
        try:
            instance = MessFooding.objects.get(company__in=self.companies,location__in=self.locations,pk=pk)
            PrivateUserData.can_action(self.request,instance.company.id,instance.location.id)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFooding',
                record_id=f"{pk}"
            )
            return MessFoodingDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def create_mess_fooding(self):
        try:

            data = self.request.data.copy()
            PrivateUserData.can_action(self.request,data.get('company'),data.get('location'))
            serializer = MessFoodingCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='MessFooding',
                record_id=f'{instance.pk}'
            )

            return MessFoodingDetailSerializer(instance).data
        
        except Exception:
            raise

    @transaction.atomic
    def update_mess_fooding(self,pk):
        try:
            instance = MessFooding.objects.get(company__in=self.companies,location__in=self.locations,pk=pk)
            PrivateUserData.can_action(self.request,instance.company.id,instance.location.id)
            data = self.request.data.copy()
            old_data = MessFoodingDetailSerializer(instance).data
            serializer = MessFoodingUpdateSerializer(instance,data=data,partial=True)
            serializer.is_valid(raise_exception=True)
            target_company = serializer.validated_data.get('company', instance.company)
            target_location = serializer.validated_data.get('location', instance.location)
            PrivateUserData.can_action(self.request,target_company.id,target_location.id)
            updated = serializer.save()
            new_data = MessFoodingDetailSerializer(instance).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='MessFooding',
                record_id=str(updated.pk),
                changes=changes
            )

            return MessFoodingDetailSerializer(instance).data
        
        except Exception:
            raise

    @transaction.atomic
    def delete_mess_fooding(self,pk):
        try:
            instance = MessFooding.objects.get(company__in=self.companies,location__in=self.locations,pk=pk)
            PrivateUserData.can_action(self.request,instance.company.id,instance.location.id)
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='MessFooding',
                record_id=str(instance.pk)
            )
            instance.delete()
        except Exception:
            raise

    
