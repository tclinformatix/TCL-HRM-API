from django.db.models import Q
from ..models import MessFoodingHeader, MessFooding
from ..serializer.mess_fooding_header_serializer import (
    MessFoodingHeaderListSerializer, MessFoodingHeaderDetailSerializer,
    MessFoodingHeaderCreateSerializer, MessFoodingHeaderUpdateSerializer,
)
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from django.db import transaction
from service_payroll.serializers import PayPeriodListSerializer
from service_payroll.models import PayPeriod
from ..serializer.mess_fooding_serializer import MessFoodingListSerializer
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
import logging

logger = logging.getLogger(__name__)


class MessFoodingHeaderUtil(AuditLogMixin):

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            informations['companies'] = CompanyListSerializer(self.companies,many=True).data
            informations['locations'] = CompanyLocationListSerializer(self.locations,many=True).data

            if company_id:
                informations['pay_periods'] = self._get_pay_periods(company_id)
                if location_id:
                    informations['mess_fooding'] = self._get_mess_fooding(company_id,location_id)
            return informations
        except Exception:
            raise

    def _get_mess_fooding(self,company_id,location_id):
        try:
            mess_fooding = MessFooding.objects.filter(company__id=company_id,location__id=location_id).order_by('-created_at')
            return MessFoodingListSerializer(mess_fooding,many=True).data
        except Exception:
            raise

    def _get_pay_periods(self,company_id):
        try:
            pay_periods = PayPeriod.objects.filter(company__id=company_id).order_by('-created_at')
            return PayPeriodListSerializer(pay_periods,many=True).data
        except Exception:
            raise

    def fetch_mess_fooding_header(self):
        try:
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            mess_fooding_id = self.request.query_params.get('mess_fooding_id')
            pay_period_id = self.request.query_params.get('pay_period_id')
            search = self.request.query_params.get('search')

            qs = MessFoodingHeader.objects.filter(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

            if company_id:
                qs = qs.filter(mess_fooding__company__id=company_id)
            if location_id:
                qs = qs.filter(mess_fooding__location__id=location_id)
            if mess_fooding_id:
                qs = qs.filter(mess_fooding__id=mess_fooding_id)
            if pay_period_id:
                qs = qs.filter(pay_period__id=pay_period_id)
            if search:
                qs = qs.filter(
                    Q(mess_fooding__company__name__icontains=search) |
                    Q(mess_fooding__location__name__icontains=search) |
                    Q(pay_period__period_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingHeaderListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)

            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingHeader',
                record_id='all'
            )

            return data

        except Exception:
            raise

    def get_mess_fooding_header(self, pk):
        try:
            instance = MessFoodingHeader.objects.get(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
                pk=pk
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingHeader',
                record_id=f"{pk}"
            )
            return MessFoodingHeaderDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def create_mess_fooding_header(self):
        try:
            data = self.request.data.copy()
            serializer = MessFoodingHeaderCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='MessFoodingHeader',
                record_id=f'{instance.pk}'
            )

            return MessFoodingHeaderDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_mess_fooding_header(self, pk):
        try:
            instance = MessFoodingHeader.objects.get(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
                pk=pk,
            )

            data = self.request.data.copy()
            old_data = MessFoodingHeaderDetailSerializer(instance).data
            serializer = MessFoodingHeaderUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            new_data = MessFoodingHeaderDetailSerializer(instance).data
            changes = self._get_changes(old_data, new_data)

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='MessFoodingHeader',
                record_id=str(updated.pk),
                changes=changes
            )

            return MessFoodingHeaderDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def delete_mess_fooding_header(self, pk):
        try:
            instance = MessFoodingHeader.objects.get(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
                pk=pk,
            )
            instance.delete()
        except Exception:
            raise
