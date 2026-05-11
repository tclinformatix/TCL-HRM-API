from django.db.models import Q, Sum
from ..models import MessFoodingCredited, MessFoodingDebited, MessFoodingHeader
from ..serializer.mess_fooding_debited_serializer import (
    MessFoodingDebitedListSerializer, MessFoodingDebitedDetailSerializer,
    MessFoodingDebitedCreateSerializer, MessFoodingDebitedUpdateSerializer,
)
from ..serializer.mess_fooding_header_serializer import MessFoodingHeaderListSerializer
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from django.db import transaction
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from employee.serializers import EmployeeBasicInformationListSerializer
from employee.models import EmployeeBasicInformation
from service_payroll.models import PayPeriod
from service_payroll.serializers import PayPeriodListSerializer
import logging

logger = logging.getLogger(__name__)


class MessFoodingDebitedUtil(AuditLogMixin):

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
                informations['employees'] = self._get_employee(company_id)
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

    def _get_employee(self,company_id):
        try:
            employee = EmployeeBasicInformation.objects.filter(employee_company__id=company_id)
            return EmployeeBasicInformationListSerializer(employee,many=True).data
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

            qs = MessFoodingDebited.objects.filter(
                mess_fooding_header__mess_fooding__company__in=self.companies,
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
            if company_id:
                qs = qs.filter(mess_fooding_header__mess_fooding__company__id=company_id)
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

            total_debited_all = qs.aggregate(total=Sum('amount'))['total'] or 0
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = MessFoodingDebitedListSerializer(page, many=True)

            total_debited_page = sum(item.amount for item in page) if page else 0
            data = paginator.get_paginated_response(serializer.data)
            data['grand_total_credited'] = total_credited
            data['grand_total_debited'] = total_debited_all
            data['total_debited_current_page'] = total_debited_page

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
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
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
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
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
                mess_fooding_header__mess_fooding__company__in=self.companies,
                mess_fooding_header__mess_fooding__location__in=self.locations,
                pk=pk,
            )
            instance.delete()
        except Exception:
            raise
