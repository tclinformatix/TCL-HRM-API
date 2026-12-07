from django.db.models import Q, Sum
from ..models import (
    MessFoodingCredited, MessFoodingDebited, MessFoodingHeader,
    MessFoodingPayrollCollection,
)
from ..serializer.mess_fooding_debited_serializer import (
    MessFoodingDebitedListSerializer, MessFoodingDebitedDetailSerializer,
    MessFoodingDebitedCreateSerializer, MessFoodingDebitedUpdateSerializer,
)
from ..serializer.mess_fooding_header_serializer import MessFoodingHeaderListSerializer
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from django.db import transaction
from business_company.serializers import CompanyListSerializer
from employee.serializers import EmployeeBasicInformationListSerializer
from service_payroll.models import PayPeriod
from rest_framework.exceptions import ValidationError
from service_payroll.serializers import PayPeriodListSerializer
from ..serializer.mess_fooding_credited_serializer import MessFoodingCreditedListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
import logging

logger = logging.getLogger(__name__)


class MessFoodingDebitedUtil(AuditLogMixin):

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get('static', 'false')
        employee = self.request.query_params.get('employee', 'false')
        pay_period = self.request.query_params.get('pay_period', 'false')
        mess_fooding_header = self.request.query_params.get('mess_fooding_header', 'false')

        if static == "true":
            builder.add_choices("mess_fooding_header_status", dict(MessFoodingHeader.STATUS_CHOICES))
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'], include_exited_in_period=True)
        if pay_period == "true":
            builder.add_pay_period()
        if mess_fooding_header == "true":
            builder.add_mess_fooding_header()

        return builder.build()

    def summary(self):
        try:
            mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            pay_period_id = self.request.query_params.get('pay_period_id')

            if not company_id:
                raise ValidationError("Company ID is required")

            if company_id and location_id:
                PrivateUserData.can_action(self.request, company_id, location_id)
            else:
                PrivateUserData.can_action(self.request, company_id)

            qs = MessFoodingCredited.objects.filter(
                mess_fooding_header__mess_fooding__company__id=company_id,
                mess_fooding_header__mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

            if mess_fooding_header_id:
                qs = qs.filter(mess_fooding_header__id=mess_fooding_header_id)
            if pay_period_id:
                qs = qs.filter(mess_fooding_header__pay_period__id=pay_period_id)
            if location_id:
                qs = qs.filter(mess_fooding_header__mess_fooding__location__id=location_id)
            
            return MessFoodingCreditedListSerializer(qs,many=True).data
        except Exception:
            raise

    def fetch_mess_fooding_debited(self):
        try:
            mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            employee_id = self.request.query_params.get('employee_id')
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

            qs = MessFoodingDebited.objects.filter(
                mess_fooding_header__mess_fooding__company__id=company_id,
                mess_fooding_header__mess_fooding__location__in=self.locations,
            ).order_by('-created_at')

            if mess_fooding_header_id:
                qs = qs.filter(mess_fooding_header__id=mess_fooding_header_id)
            if employee_id:
                qs = qs.filter(employee__employee_id=employee_id)
            if start_date:
                qs = qs.filter(date__gte=start_date)
            if end_date:
                qs = qs.filter(date__lte=end_date)
            if pay_period_id:
                qs = qs.filter(mess_fooding_header__pay_period__id=pay_period_id)
            if location_id:
                qs = qs.filter(mess_fooding_header__mess_fooding__location__id=location_id)
            if search:
                qs = qs.filter(
                    Q(employee__employee_first_name__icontains=search) |
                    Q(employee__employee_middle_name__icontains=search) |
                    Q(employee__employee_last_name__icontains=search) |
                    Q(employee__employee_id__icontains=search) |
                    Q(mess_fooding_header__pay_period__period_name__icontains=search)
                )

            total_credited = MessFoodingCredited.objects.filter(
                mess_fooding_header__in=qs.values('mess_fooding_header').distinct()
            ).aggregate(total=Sum('amount'))['total'] or 0

            if total_credited == 0:
                total_credited = MessFoodingCredited.objects.filter(
                    mess_fooding_header__pk=mess_fooding_header_id
                ).aggregate(total=Sum('amount'))['total'] or 0


            total_debited_all = qs.aggregate(total=Sum('amount'))['total'] or 0
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingDebitedListSerializer(page, many=True)

            total_debited_page = sum(item.amount for item in page) if page else 0

            # What payroll actually withheld against the headers this filter covers. The
            # debited total above is what the sheet *asked for*; this is what was taken, and
            # they differ whenever a salary could not cover the deduction. The page called
            # the debited figure "collectable" and had nothing to put beside it, so there was
            # no way to see whether the money had actually come in.
            #
            # Scoped to the same headers rather than the same rows: a collection belongs to a
            # header and a run, not to one employee's debit line, so filtering it by employee
            # would report a per-header total under a per-employee filter.
            collections = MessFoodingPayrollCollection.objects.filter(
                mess_fooding_header__in=qs.values('mess_fooding_header').distinct()
            ).aggregate(total=Sum('amount'))['total'] or 0

            data = paginator.get_paginated_response(serializer.data)
            data['grand_total_credited'] = total_credited
            data['grand_total_debited'] = total_debited_all
            data['grand_total_collected_by_payroll'] = collections
            data['total_debited_current_page'] = total_debited_page
            data['can_submit_header'] = qs.first().mess_fooding_header.status == 'DRAFT' if qs.first() else None
            data['can_finalize_header'] = qs.first().mess_fooding_header.status == 'SUBMITTED' if qs.first() else None
            data['mess_fooding_header_status'] = qs.first().mess_fooding_header.status.capitalize() if qs.first() else None
            data['can_update'] = qs.first().mess_fooding_header.status == 'DRAFT' if qs.first() else False
            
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
            instance = MessFoodingDebited.objects.select_related('mess_fooding_header', 'mess_fooding_header__mess_fooding').get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding_header.mess_fooding.company.id, instance.mess_fooding_header.mess_fooding.location.id)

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
            mess_fooding = serializer.validated_data['mess_fooding_header'].mess_fooding
            PrivateUserData.can_action(self.request, mess_fooding.company_id, mess_fooding.location_id)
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
            instance = MessFoodingDebited.objects.select_related('mess_fooding_header', 'mess_fooding_header__mess_fooding').get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding_header.mess_fooding.company.id, instance.mess_fooding_header.mess_fooding.location.id)
            if instance.mess_fooding_header.status != 'DRAFT':
                raise ValidationError(f"Mess Fooding Header is '{instance.mess_fooding_header.status}' and cannot be edited.")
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
            instance = MessFoodingDebited.objects.select_related('mess_fooding_header', 'mess_fooding_header__mess_fooding').get(
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding_header.mess_fooding.company.id, instance.mess_fooding_header.mess_fooding.location.id)
            if instance.mess_fooding_header.status != 'DRAFT':
                raise ValidationError(f"Cannot delete Collection as current status: {instance.mess_fooding_header.get_status_display()}")
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='MessFoodingDebited',
                record_id=str(instance.pk)
            )
            instance.delete()
        except Exception:
            raise
