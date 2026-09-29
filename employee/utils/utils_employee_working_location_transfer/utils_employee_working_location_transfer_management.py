from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from ...models import EmployeeWorkingLocationTransferRequest,EmployeeBasicInformation
from ...serializer.employee_working_location_transfer.employee_working_location_transfer_serializer import (
    EmployeeWorkingLocationTransferRequestListSerializer,EmployeeWorkingLocationTransferRequestCreateSerializer,
    EmployeeWorkingLocationTransferRequestUpdateSerializer,EmployeeWorkingLocationTransferRequestDetailSerializer)
from .utils_employee_working_location_transfer_request import _audit_snapshot, push_erp_signatory

# HR can withdraw a request until a signatory has approved it.
CANCELLABLE_STATUSES = ('Draft', 'Pending')

# An employee's own draft stays private to them until submitted; HR only sees drafts it created.
HR_VISIBLE_TRANSFERS = ~Q(status='Draft') | ~Q(initiated_by=F('employee'))


class EmployeeWorkingLocationTransferManagementUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",EmployeeWorkingLocationTransferRequest.STATUS_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if location == "true":
            builder.add_location()
        return builder.build()

    def _serialize(self,transfer_request):
        return EmployeeWorkingLocationTransferRequestDetailSerializer(
            transfer_request,
            context={'request':self.request,'all_false':False,'cancellable_statuses':CANCELLABLE_STATUSES}
        ).data

    def _can_action_transfer(self,transfer_request):
        """HR of either end of the move may act on it, so history stays visible at the old location."""
        PrivateUserData.can_action(self.request,transfer_request.employee.employee_company.pk)
        location_ids = {str(location.pk) for location in self.locations}
        if (str(transfer_request.current_location_id) not in location_ids
                and str(transfer_request.transferred_location_id) not in location_ids):
            raise ValidationError("You do not have permission for this location")

    def _get_transfer_request(self,pk,lock=False):
        queryset = EmployeeWorkingLocationTransferRequest.objects.select_related(
            'employee','employee__employee_company','employee__employee_department','employee__employee_designation',
            'current_location','transferred_location','initiated_by'
        ).filter(HR_VISIBLE_TRANSFERS)
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        transfer_request = get_object_or_404(queryset,pk=pk)
        self._can_action_transfer(transfer_request)
        return transfer_request

    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError("Current user does not have employee instance")

    def _get_employee(self,employee_id):
        if not employee_id:
            raise ValidationError("employee is required")
        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=employee_id)
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError(f"Employee with ID {employee_id} not found")
        if not employee.employee_company:
            raise ValidationError(f"Employee {employee_id} is not assigned to a company")
        PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location_id)
        if employee.employee_status != 'Active':
            raise ValidationError(f"Working location transfer can only be created for an active employee. Current status is '{employee.employee_status}'.")
        return employee

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company Id is required")
            PrivateUserData.can_action(self.request,company_id)

            status_ = self.request.query_params.get("status")
            employee_id = self.request.query_params.get("employee_id")
            current_location = self.request.query_params.get("current_location")
            transferred_location = self.request.query_params.get("transferred_location")
            transfer_applied = self.request.query_params.get("transfer_applied")
            search = self.request.query_params.get("search")

            queryset = EmployeeWorkingLocationTransferRequest.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation',
                'current_location','transferred_location','initiated_by'
            ).filter(
                HR_VISIBLE_TRANSFERS,
                Q(current_location__in=self.locations) | Q(transferred_location__in=self.locations),
                employee__employee_company__id=company_id,
            ).order_by('-created_at')
            if status_:
                queryset = queryset.filter(status=status_)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if current_location:
                queryset = queryset.filter(current_location__id=current_location)
            if transferred_location:
                queryset = queryset.filter(transferred_location__id=transferred_location)
            if transfer_applied in ('true','false'):
                queryset = queryset.filter(transfer_applied=transfer_applied == 'true')
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search)|
                    Q(employee__employee_id__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeWorkingLocationTransferRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            transfer_request = self._get_transfer_request(pk)
            return self._serialize(transfer_request)
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._get_employee(self.request.data.get('employee'))
            initiated_by = self._current_employee()

            serializer = EmployeeWorkingLocationTransferRequestCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee,'initiated_by':initiated_by,'allow_previous_dates':True}
            )
            serializer.is_valid(raise_exception=True)
            transfer_request = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id=transfer_request.id,
                changes={
                    'employee_id': employee.employee_id,
                    'created_by': self.request.user.username,
                    **_audit_snapshot(transfer_request),
                }
            )
            return self._serialize(transfer_request)
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            transfer_request = self._get_transfer_request(pk,lock=True)
            original_data = _audit_snapshot(transfer_request)

            serializer = EmployeeWorkingLocationTransferRequestUpdateSerializer(
                transfer_request,
                data=self.request.data,
                partial=True,
                context={'request':self.request,'allow_previous_dates':True}
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            transfer_request = serializer.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id=transfer_request.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': list(serializer.validated_data.keys()),
                    'before': original_data,
                    'after': _audit_snapshot(transfer_request),
                }
            )
            return self._serialize(transfer_request)
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            transfer_request = self._get_transfer_request(pk,lock=True)
            if transfer_request.status not in CANCELLABLE_STATUSES:
                raise ValidationError(f"Request can only be cancelled in {' or '.join(CANCELLABLE_STATUSES)} status")

            snapshot = _audit_snapshot(transfer_request)
            transfer_request.status = 'Cancelled'
            transfer_request.save(update_fields=['status'])

            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id=transfer_request.id,
                changes=snapshot
            )
            return {'successful':'Working Location Transfer Request Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,pk):
        transfer_request = self._get_transfer_request(pk,lock=True)
        if transfer_request.status != 'Draft':
            raise ValidationError('Only draft status can be submitted')

        # HR files the request, so HR is the submitter, not the employee being transferred.
        # ERP rejects a submitter it has no employee snapshot for, so a non-employee
        # HR account (e.g. an admin) submits without one.
        submitter_employee_id = self.request.user.username
        if not EmployeeBasicInformation.objects.filter(employee_id=submitter_employee_id).exists():
            submitter_employee_id = None
        push_erp_signatory(transfer_request,submitter_employee_id=submitter_employee_id)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EmployeeWorkingLocationTransferRequest',
            record_id=transfer_request.id,
            changes={'action': 'submit', 'status': transfer_request.status}
        )
        return self._serialize(transfer_request)
