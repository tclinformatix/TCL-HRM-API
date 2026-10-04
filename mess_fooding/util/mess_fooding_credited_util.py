from django.db.models import Q,Sum
from ..models import MessFoodingCredited,MessFoodingHeader
from ..serializer.mess_fooding_credited_serializer import (
    MessFoodingCreditedListSerializer, MessFoodingCreditedDetailSerializer,
    MessFoodingCreditedCreateSerializer, MessFoodingCreditedUpdateSerializer,
    disbursement_shortfall,
)
from service_payroll.models import PayPeriod
from service_payroll.serializers import PayPeriodListSerializer
from ..serializer.mess_fooding_header_serializer import MessFoodingHeaderListSerializer
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.audit_log import AuditLogMixin
from rest_framework.exceptions import ValidationError
from django.db import transaction
from system_manager.utils.metadata_builder import MetadataBuilder
import logging

logger = logging.getLogger(__name__)


class MessFoodingCreditedUtil(AuditLogMixin):

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get('static','false')
        pay_period = self.request.query_params.get('pay_period','false')
        mess_fooding_header = self.request.query_params.get('mess_fooding_header','false')

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if pay_period == "true":
            builder.add_pay_period()
        if mess_fooding_header == "true":
            builder.add_mess_fooding_header()
        return builder.build()

    def fetch_mess_fooding_credited(self):
        try:
            company_id = self.request.query_params.get('company_id')
            mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')
            location_id = self.request.query_params.get('location_id')
            pay_period_id = self.request.query_params.get('pay_period_id')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            search = self.request.query_params.get('search')

            if not company_id:
                raise ValidationError("Company ID is required")

            if company_id and location_id:
                PrivateUserData.can_action(self.request, company_id, location_id)
            else:
                PrivateUserData.can_action(self.request, company_id)

            qs = MessFoodingCredited.objects.select_related('mess_fooding_header').filter(
                mess_fooding_header__mess_fooding__company_id=company_id,
                mess_fooding_header__mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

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

    def ensure_accessible(self, pk):
        """Raise unless the caller's companies and locations cover record ``pk``.

        Used by the history endpoint, which reads the audit log by record id alone.
        """
        instance = MessFoodingCredited.objects.select_related('mess_fooding_header__mess_fooding').get(
            mess_fooding_header__mess_fooding__company__in=self.companies,
            mess_fooding_header__mess_fooding__location__in=self.locations,
            pk=pk,
        )
        mess_fooding = instance.mess_fooding_header.mess_fooding
        PrivateUserData.can_action(self.request, mess_fooding.company_id, mess_fooding.location_id)

    def get_mess_fooding_credited(self, pk):
        try:
            instance = MessFoodingCredited.objects.select_related('mess_fooding_header','mess_fooding_header__mess_fooding').get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding_header.mess_fooding.company.id, instance.mess_fooding_header.mess_fooding.location.id)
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
            mess_fooding = serializer.validated_data['mess_fooding_header'].mess_fooding
            PrivateUserData.can_action(self.request, mess_fooding.company_id, mess_fooding.location_id)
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
            instance = MessFoodingCredited.objects.select_related('mess_fooding_header','mess_fooding_header__mess_fooding').get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding_header.mess_fooding.company.id, instance.mess_fooding_header.mess_fooding.location.id)
            if instance.mess_fooding_header.status != 'DRAFT':
                raise ValidationError(f"Cannot update Disbursement as current status: {instance.mess_fooding_header.get_status_display()}")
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
            instance = MessFoodingCredited.objects.select_related('mess_fooding_header','mess_fooding_header__mess_fooding').get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding_header.mess_fooding.company.id, instance.mess_fooding_header.mess_fooding.location.id)
            if instance.mess_fooding_header.status != 'DRAFT':
                raise ValidationError(f"Cannot delete Disbursement as current status: {instance.mess_fooding_header.get_status_display()}")
            shortfall = disbursement_shortfall(instance.mess_fooding_header, instance)
            if shortfall > 0:
                raise ValidationError(
                    f"Deleting this disbursement would leave it {shortfall} below what has already "
                    f"been collected under this header. Reduce the collections first."
                )
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='MessFoodingCredited',
                record_id=str(instance.pk)
            )
            instance.delete()
        except Exception:
            raise
