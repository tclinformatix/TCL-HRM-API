from django.db.models import Q, Sum
from ..models import MessFoodingCredited, MessFoodingDebited
from ..serializer.mess_fooding_debited_serializer import (
    MessFoodingDebitedListSerializer, MessFoodingDebitedDetailSerializer,
    MessFoodingDebitedCreateSerializer, MessFoodingDebitedUpdateSerializer,
)
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from django.db import transaction
import logging

logger = logging.getLogger(__name__)


class MessFoodingDebitedUtil(AuditLogMixin):

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def fetch_mess_fooding_debited(self):
        try:
            mess_fooding_credited_id = self.request.query_params.get('mess_fooding_credited_id')
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            employee_id = self.request.query_params.get('employee_id')
            date = self.request.query_params.get('date')
            search = self.request.query_params.get('search')

            qs = MessFoodingDebited.objects.filter(
                mess_fooding_credited__mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_credited__mess_fooding_header__mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

            if mess_fooding_credited_id:
                qs = qs.filter(mess_fooding_credited__id=mess_fooding_credited_id)
            if employee_id:
                qs = qs.filter(employee__employee_id=employee_id)
            if date:
                qs = qs.filter(date=date)
            if company_id:
                qs = qs.filter(mess_fooding_credited__mess_fooding_header__mess_fooding__company__id=company_id)
            if location_id:
                qs = qs.filter(mess_fooding_credited__mess_fooding_header__mess_fooding__location__id=location_id)
            if search:
                qs = qs.filter(
                    Q(employee__employee_first_name__icontains=search) |
                    Q(employee__employee_last_name__icontains=search) |
                    Q(employee__employee_id__icontains=search) |
                    Q(mess_fooding_credited__mess_fooding_header__pay_period__period_name__icontains=search)
                )

            total_credited = MessFoodingCredited.objects.filter(
                mess_fooding_header__in=qs.values('mess_fooding_credited__mess_fooding_header').distinct()
            ).aggregate(total=Sum('amount'))['total'] or 0

            total_debited_all = qs.aggregate(total=Sum('amount'))['total'] or 0
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingDebitedListSerializer(page, many=True)

            total_debited_page = sum(item.amount for item in page) if page else 0
            data = paginator.get_paginated_response(serializer.data)
            data['total_credited'] = total_credited
            data['total_debited_all'] = total_debited_all
            data['total_debited_page'] = total_debited_page

            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingDebited',
                record_id='all'
            )

            return data

        except Exception:
            raise

    def get_mess_fooding_debited(self, pk):
        try:
            instance = MessFoodingDebited.objects.get(
                mess_fooding_credited__mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_credited__mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )

            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingDebited',
                record_id=f"{pk}"
            )
            return MessFoodingDebitedDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def create_mess_fooding_debited(self):
        try:
            data = self.request.data.copy()
            serializer = MessFoodingDebitedCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='MessFoodingDebited',
                record_id=f'{instance.pk}'
            )

            return MessFoodingDebitedDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_mess_fooding_debited(self, pk):
        try:
            instance = MessFoodingDebited.objects.get(
                mess_fooding_credited__mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_credited__mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )

            data = self.request.data.copy()
            old_data = MessFoodingDebitedDetailSerializer(instance).data
            serializer = MessFoodingDebitedUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated = serializer.save()
            new_data = MessFoodingDebitedDetailSerializer(instance).data
            changes = self._get_changes(old_data, new_data)

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='MessFoodingDebited',
                record_id=str(updated.pk),
                changes=changes
            )

            return MessFoodingDebitedDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def delete_mess_fooding_debited(self, pk):
        try:
            instance = MessFoodingDebited.objects.get(
                mess_fooding_credited__mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_credited__mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            instance.delete()
        except Exception:
            raise
