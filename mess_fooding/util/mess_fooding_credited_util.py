from django.db.models import Q,Sum
from ..models import MessFoodingCredited,MessFoodingHeader
from ..serializer.mess_fooding_credited_serializer import (
    MessFoodingCreditedListSerializer, MessFoodingCreditedDetailSerializer,
    MessFoodingCreditedCreateSerializer, MessFoodingCreditedUpdateSerializer,
)
from service_payroll.models import PayPeriod
from service_payroll.serializers import PayPeriodListSerializer
from ..serializer.mess_fooding_header_serializer import MessFoodingHeaderListSerializer
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from system_manager.utils.audit_log import AuditLogMixin
from rest_framework.exceptions import ValidationError
from django.db import transaction
import logging

logger = logging.getLogger(__name__)


class MessFoodingCreditedUtil(AuditLogMixin):

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            pay_period_id = self.request.query_params.get('pay_period_id')

            informations['companies'] = CompanyListSerializer(self.companies,many=True).data
            if company_id:
                informations['pay_periods'] = self._get_pay_periods(company_id)
                if pay_period_id:
                    informations['mess_fooding_header'] = self._get_mess_fooding_header(company_id,pay_period_id)
            return informations
        except Exception:
            raise

    def _get_pay_periods(self,company_id):
        try:
            pay_periods = PayPeriod.objects.filter(company__id=company_id)
            return PayPeriodListSerializer(pay_periods,many=True).data
        except Exception:
            raise

    def _get_mess_fooding_header(self,company_id,pay_period_id):
        try:
            mess_fooding_header = MessFoodingHeader.objects.filter(mess_fooding__company__id=company_id,pay_period__id=pay_period_id,
                                                                   mess_fooding__location__in=self.locations).order_by('-created_at')
            return MessFoodingHeaderListSerializer(mess_fooding_header,many=True).data
        except Exception:
            raise

    def fetch_mess_fooding_credited(self):
        try:
            mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            pay_period_id = self.request.query_params.get('pay_period_id')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            search = self.request.query_params.get('search')

            qs = MessFoodingCredited.objects.select_related('mess_fooding_header').filter(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

            if company_id:
                qs = qs.filter(mess_fooding_header__mess_fooding__company__id=company_id)
            if location_id:
                qs = qs.filter(mess_fooding_header__mess_fooding__location__id=location_id)
            if mess_fooding_header_id:
                qs = qs.filter(mess_fooding_header__id=mess_fooding_header_id)
            if start_date:
                qs = qs.filter(date__gte=start_date)
            if end_date:
                qs = qs.filter(date__lte=end_date)
            if pay_period_id:
                qs = qs.filter(mess_fooding_header__pay_period__id=pay_period_id)
            if search:
                qs = qs.filter(
                    Q(mess_fooding_header__mess_fooding__company__name__icontains=search) |
                    Q(mess_fooding_header__mess_fooding__location__name__icontains=search) |
                    Q(mess_fooding_header__pay_period__period_name__icontains=search)
                )

            total_credited = MessFoodingCredited.objects.filter(
                mess_fooding_header__in=qs.values('mess_fooding_header').distinct()
            ).aggregate(total=Sum('amount'))['total'] or 0

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingCreditedListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            data['grand_total_credited'] = total_credited

            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingCredited',
                record_id='all'
            )

            return data

        except Exception:
            raise

    def get_mess_fooding_credited(self, pk):
        try:
            instance = MessFoodingCredited.objects.get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingCredited',
                record_id=f"{pk}"
            )
            return MessFoodingCreditedDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def create_mess_fooding_credited(self):
        try:
            data = self.request.data.copy()
            serializer = MessFoodingCreditedCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='MessFoodingCredited',
                record_id=f'{instance.pk}'
            )

            return MessFoodingCreditedDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_mess_fooding_credited(self, pk):
        try:
            instance = MessFoodingCredited.objects.get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )

            data = self.request.data.copy()
            old_data = MessFoodingCreditedDetailSerializer(instance).data
            serializer = MessFoodingCreditedUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            new_data = MessFoodingCreditedDetailSerializer(instance).data
            changes = self._get_changes(old_data, new_data)

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='MessFoodingCredited',
                record_id=str(updated.pk),
                changes=changes
            )

            return MessFoodingCreditedDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def delete_mess_fooding_credited(self, pk):
        try:
            instance = MessFoodingCredited.objects.get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            if instance.mess_fooding_header.status != 'DRAFT':
                raise ValidationError(f"Cannot delete Disbursement as current status: {instance.mess_fooding_header.get_status_display()}")
            instance.delete()
        except Exception:
            raise
