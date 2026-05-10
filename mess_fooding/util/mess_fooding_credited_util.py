from django.db.models import Q
from ..models import MessFoodingCredited,MessFoodingHeader
from ..serializer.mess_fooding_credited_serializer import (
    MessFoodingCreditedListSerializer, MessFoodingCreditedDetailSerializer,
    MessFoodingCreditedCreateSerializer, MessFoodingCreditedUpdateSerializer,
)
from ..serializer.mess_fooding_header_serializer import MessFoodingHeaderListSerializer
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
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
            informations['mess_fooding_header'] = self._get_mess_fooding_header()
            return informations
        except Exception:
            raise

    def _get_mess_fooding_header(self):
        try:
            mess_fooding_header = MessFoodingHeader.objects.filter(mess_fooding__company__in=self.companies).order_by('-created_at')
            return MessFoodingHeaderListSerializer(mess_fooding_header,many=True).data
        except Exception:
            raise

    def fetch_mess_fooding_credited(self):
        try:
            mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')
            date = self.request.query_params.get('date')
            search = self.request.query_params.get('search')

            qs = MessFoodingCredited.objects.filter(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

            if mess_fooding_header_id:
                qs = qs.filter(mess_fooding_header__id=mess_fooding_header_id)
            if date:
                qs = qs.filter(date=date)
            if search:
                qs = qs.filter(
                    Q(mess_fooding_header__mess_fooding__company__name__icontains=search) |
                    Q(mess_fooding_header__mess_fooding__location__name__icontains=search) |
                    Q(mess_fooding_header__pay_period__period_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingCreditedListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)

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
            instance.delete()
        except Exception:
            raise
