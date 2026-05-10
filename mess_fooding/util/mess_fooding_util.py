from django.db.models import Q
from ..models import MessFooding
from ..serializer.mess_fooding_serializer import (MessFoodingListSerializer,MessFoodingDetailSerializer,
                                                  MessFoodingCreateSerializer,MessFoodingUpdateSerializer)
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from django.db import transaction
import logging

logger=logging.getLogger(__name__)

class MessFoodingUtil(AuditLogMixin):


    def __init__(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            if company_id:
                informations['locations'] = CompanyLocationListSerializer(self.locations,many=True).data
            informations['companies'] = CompanyListSerializer(self.companies,many=True).data
            return informations
        except Exception:
            raise

    def fetch_mess_fooding(self):
        try:

            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            search = self.request.query_params.get('search')
            
            qs = MessFooding.objects.filter(company__in=self.companies,location__in=self.locations).order_by('-created_at')

            if company_id:
                qs = qs.filter(company__id=company_id)
            if location_id:
                qs = qs.filter(location_id = location_id)
            if search:
                qs = qs.filter(
                    Q(company__name__icontains=search)|
                    Q(location__name__icontains=search)
                )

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

    def get_mess_fooding(self,pk):
        try:
            instance = MessFooding.objects.get(company__in=self.companies,location__in=self.locations,pk=pk)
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

            data = self.request.data.copy()
            old_data = MessFoodingDetailSerializer(instance).data
            serializer = MessFoodingUpdateSerializer(instance,data=data,partial=True)
            serializer.is_valid(raise_exception=True)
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
            instance.delete()
        except Exception:
            raise

    
