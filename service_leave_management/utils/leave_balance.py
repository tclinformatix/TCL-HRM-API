from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer

from employee.models import EmployeeBasicInformation

from ..models import CompanyLeavePolicy, EmployeeLeaveBalance, LeaveRequest
from .utils_service_leavel_management import ServiceLeaveManagementUtils
from ..serializer.leave_balance_serializer import (
    EmployeeLeaveBalanceListSerializer,
    EmployeeLeaveBalanceDetailSerializer,
    EmployeeLeaveBalanceCreateSerializer,
    EmployeeLeaveBalanceUpdateSerializer,
)

MODEL_NAME = 'EmployeeLeaveBalance'


class LeaveBalanceUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    # ------------------------------------------------------------------ helpers
    def _scoped_queryset(self):
        return EmployeeLeaveBalance.objects.select_related('employee__employee_company',
                                                           'employee__employee_working_location').filter(
            employee__employee_company__in=self.companies,
            employee__employee_working_location__in=self.locations,
        )

    # ------------------------------------------------------------------ metadata
    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        leave = self.request.query_params.get("leave", "false")
        employee = self.request.query_params.get("employee", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
        if leave == "true":
            builder.add_leave()
        if employee == "true":
            builder.add_employee(status=['Active'])

        return builder.build()

    # ------------------------------------------------------------------ read
    def fetch(self):
        company_id = self.request.query_params.get("company_id")
        if not company_id:
            raise ValidationError("Company ID is required")

        queryset = self._scoped_queryset().filter(
            leave_policy__company__id=company_id
        ).order_by('-created_at')

        year = self.request.query_params.get("year")
        leave_policy_id = self.request.query_params.get("leave_policy_id")
        employee_id = self.request.query_params.get("employee_id")
        search = self.request.query_params.get("search")

        if year:
            queryset = queryset.filter(year=year)
        if leave_policy_id:
            queryset = queryset.filter(leave_policy_id=leave_policy_id)
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if search:
            queryset = NameSearch.annotate(
                queryset,
                name_fields=('employee__employee_first_name', 'employee__employee_middle_name', 'employee__employee_last_name'),
            )
            queryset = queryset.filter(
                NameSearch.build_q(search)
                | Q(employee__employee_id__icontains=search)
                | Q(leave_policy__leave_type__icontains=search)
                | Q(year__icontains=search)
            )

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = EmployeeLeaveBalanceListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id='all'
        )
        return data

    def get_details(self, pk):
        balance = get_object_or_404(self._scoped_queryset(), pk=pk)
        PrivateUserData.can_action(self.request,balance.employee.employee_company.pk,balance.employee.employee_working_location.pk)
        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id=str(pk)
        )
        data = EmployeeLeaveBalanceDetailSerializer(balance).data
        data['leave_requests'] = self._balance_leave_requests(balance)
        return data

    def _balance_leave_requests(self, balance):
        """Approved and pending leave requests that draw on this balance.

        Approved days make up total_used_days and pending days are reserved against
        the available balance. A leave spanning a year boundary is listed under each
        year it touches, with days_in_year holding only that year's share.
        """
        leave_requests = LeaveRequest.objects.select_related(
            'leave_policy', 'replacement_employee',
            'employee__employee_company', 'employee__employee_working_location',
        ).filter(
            employee=balance.employee,
            leave_policy=balance.leave_policy,
            status__in=['Approved', 'Pending'],
            leave_start_date__year__lte=balance.year,
            leave_end_date__year__gte=balance.year,
        ).order_by('-leave_start_date')

        rows = []
        for leave_request in leave_requests:
            if leave_request.leave_start_date.year == leave_request.leave_end_date.year:
                days_in_year = leave_request.leave_days
            else:
                days_in_year = leave_request.get_days_breakdown_for_year_interval().get(balance.year, 0)
            replacement = leave_request.replacement_employee
            rows.append({
                'id': leave_request.id,
                'leave_start_date': leave_request.leave_start_date,
                'leave_end_date': leave_request.leave_end_date,
                'leave_days': leave_request.leave_days,
                'days_in_year': days_in_year,
                'status': leave_request.status,
                'leave_reason': leave_request.leave_reason,
                'return_date': leave_request.return_date,
                'replacement_employee': (
                    f"{replacement.employee_full_name()} ({replacement.employee_id})" if replacement else None
                ),
                'created_by_hr': leave_request.created_by_hr,
                'created_at': leave_request.created_at,
            })
        return rows

    # ------------------------------------------------------------------ write
    @transaction.atomic
    def create_balance(self):
        serializer = EmployeeLeaveBalanceCreateSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        # Every other write here is scope-checked; without this a user could create a
        # balance for an employee outside the companies/locations they administer.
        employee = serializer.validated_data['employee']
        PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location.pk)
        balance = serializer.save()
        data = EmployeeLeaveBalanceDetailSerializer(balance).data
        self.log_action(
            request=self.request,
            action='CREATE',
            model_name=MODEL_NAME,
            record_id=str(balance.id),
            changes=data,
        )
        return data

    @transaction.atomic
    def update_balance(self, pk):
        balance = get_object_or_404(self._scoped_queryset(), pk=pk)
        PrivateUserData.can_action(self.request,balance.employee.employee_company.pk,balance.employee.employee_working_location.pk)
        old_data = EmployeeLeaveBalanceDetailSerializer(balance).data

        serializer = EmployeeLeaveBalanceUpdateSerializer(balance, data=self.request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        balance = serializer.save()

        new_data = EmployeeLeaveBalanceDetailSerializer(balance).data
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name=MODEL_NAME,
            record_id=str(pk),
            changes=self._get_changes(old_data, new_data),
        )
        return new_data

    # ------------------------------------------------------------------ carry forward
    @transaction.atomic
    def carry_forward(self, pk):
        balance = get_object_or_404(self._scoped_queryset(), pk=pk)
        PrivateUserData.can_action(self.request,balance.employee.employee_company.pk,balance.employee.employee_working_location.pk)
        next_year_balance = balance.carry_forward_to_next_year()
        if next_year_balance is None:
            raise ValidationError(
                "This leave policy does not support manual carry forward."
            )

        self.log_action(
            request=self.request,
            action='CREATE',
            model_name=MODEL_NAME,
            record_id=str(next_year_balance.id),
            changes={
                "action": "carry_forward",
                "from_year": balance.year,
                "to_year": next_year_balance.year,
            },
        )
        return EmployeeLeaveBalanceDetailSerializer(next_year_balance).data

    @transaction.atomic
    def bulk_carry_forward(self):
        company_id = self.request.data.get('company_id')
        year = self.request.data.get('year', timezone.now().year)
        if not company_id:
            raise ValidationError("Company ID is required")
        PrivateUserData.can_action(self.request,company_id)

        year = int(year)
        # An employee who never touched a policy has no row for it, and an untouched
        # policy is a full entitlement (see calculate_leave_balance_for_year) -- the
        # very people with the most unused days. Give them the row so they carry over.
        carrying_policies = CompanyLeavePolicy.objects.filter(
            company_id=company_id, is_active=True, include_earned_leave=False,
            is_special_leave=False, max_carry_forward_percentage__gt=0,
        )
        employees = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id, employee_status='Active',
            employee_working_location__in=self.locations,
            employee_joining_date__year__lte=year,
        )
        service = ServiceLeaveManagementUtils()
        for policy in carrying_policies:
            for employee in employees:
                service.create_leave_balance(employee, year, policy)

        balances = self._scoped_queryset().filter(
            leave_policy__company_id=company_id,
            year=year,
        )

        results = []
        for balance in balances:
            next_year_balance = balance.carry_forward_to_next_year()
            results.append({
                "employee_id": balance.employee.employee_id,
                "leave_type": balance.leave_policy.leave_type,
                "carried_forward": next_year_balance.carry_forward_balance if next_year_balance else 0,
            })

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name=MODEL_NAME,
            record_id=f"bulk-{company_id}-{year}",
            changes={"action": "bulk_carry_forward", "company_id": company_id, "from_year": year},
        )
        return {
            "message": f"Carried forward {len(results)} leave balances",
            "details": results,
        }
