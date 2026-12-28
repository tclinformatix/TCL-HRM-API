from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.shortcuts import get_object_or_404
from ...models import EmployeeWorkingLocationTransferRequest,EmployeeBasicInformation
from ...serializer.employee_working_location_transfer.employee_working_location_transfer_serializer import (
    EmployeeWorkingLocationTransferRequestListSerializer,EmployeeWorkingLocationTransferRequestCreateSerializer,
    EmployeeWorkingLocationTransferRequestUpdateSerializer,EmployeeWorkingLocationTransferRequestDetailSerializer,
    SIGNATORY_TASK_TYPE)
from signatory_bridge.client import ERPSignatoryClient

# Fields recorded in the audit log's before/after snapshot.
AUDITED_FIELDS = (
    'status',
    'current_location_id',
    'transferred_location_id',
    'reason',
    'transfer_date',
    'transfer_applied',
)

# An employee can only withdraw their own request before it is submitted.
CANCELLABLE_STATUSES = ('Draft',)


def _audit_snapshot(transfer_request):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(transfer_request, field)
        snapshot[field] = str(value) if value is not None else None
    return snapshot


class EmployeeWorkingLocationTransferRequestUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",EmployeeWorkingLocationTransferRequest.STATUS_CHOICES)
        if location == "true":
            builder.add_transfer_location(employee=self._current_employee())
        return builder.build()

    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.select_related('employee_company').get(
                employee_id=self.request.user.username
            )
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError("Current user does not have employee instance")

    def _serialize(self,transfer_request,all_false=True):
        return EmployeeWorkingLocationTransferRequestDetailSerializer(
            transfer_request,
            context={'request':self.request,'all_false':all_false,'cancellable_statuses':CANCELLABLE_STATUSES}
        ).data

    def _get_own_transfer_request(self,pk,lock=False):
        queryset = EmployeeWorkingLocationTransferRequest.objects.select_related(
            'employee','employee__employee_company','employee__employee_department','employee__employee_designation',
            'current_location','transferred_location','initiated_by'
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        transfer_request = get_object_or_404(queryset,pk=pk)
        if transfer_request.employee.employee_id != self.request.user.username:
            raise ValidationError("Permission Denied")
        PrivateUserData.can_action(self.request,transfer_request.employee.employee_company.pk)
        return transfer_request

    def fetch_all(self):
        try:
            employee = self._current_employee()
            status_ = self.request.query_params.get("status")
            queryset = EmployeeWorkingLocationTransferRequest.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation',
                'current_location','transferred_location','initiated_by'
            ).filter(employee=employee).order_by('-created_at')
            if status_:
                queryset = queryset.filter(status=status_)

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
            transfer_request = self._get_own_transfer_request(pk)
            return self._serialize(transfer_request)
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._current_employee()
            PrivateUserData.can_action(self.request,employee.employee_company.pk)

            serializer = EmployeeWorkingLocationTransferRequestCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee,'initiated_by':employee}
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
                    **_audit_snapshot(transfer_request),
                }
            )
            return self._serialize(transfer_request)
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            transfer_request = self._get_own_transfer_request(pk,lock=True)
            original_data = _audit_snapshot(transfer_request)

            serializer = EmployeeWorkingLocationTransferRequestUpdateSerializer(
                transfer_request,
                data=self.request.data,
                partial=True,
                context={'request':self.request}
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
            transfer_request = self._get_own_transfer_request(pk,lock=True)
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
        transfer_request = self._get_own_transfer_request(pk,lock=True)
        if transfer_request.status != 'Draft':
            raise ValidationError('Only draft status can be submitted')
        push_erp_signatory(transfer_request,submitter_employee_id=transfer_request.employee.employee_id)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EmployeeWorkingLocationTransferRequest',
            record_id=transfer_request.id,
            changes={'action': 'submit', 'status': transfer_request.status}
        )
        return self._serialize(transfer_request)


def push_erp_signatory(transfer_request,submitter_employee_id=None):
    """
    Move a draft to Pending and open its approval chain on the ERP signatory engine.
    Shared by the self-service and HR flows; only the submitter differs.
    """
    if transfer_request.status != 'Draft':
        return

    employee = transfer_request.employee
    company = employee.employee_company
    if not company:
        raise ValueError(
            f"Cannot route working location transfer request {transfer_request.pk} to ERP signatory engine: "
            f"employee {employee.employee_id} has no company."
        )
    # The employee may have moved since the draft was written.
    if not employee.employee_working_location_id:
        raise ValidationError("Employee does not have a current working location.")
    if employee.employee_working_location_id == transfer_request.transferred_location_id:
        raise ValidationError("Employee is already working at the transferred location.")

    transfer_request.current_location_id = employee.employee_working_location_id
    transfer_request.status = 'Pending'
    transfer_request.save(update_fields=['current_location','status'])

    line_managers = transfer_request._get_line_managers(employee) or []
    department_heads = transfer_request._get_department_heads(employee) or []
    line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
    department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
    ERPSignatoryClient().create_approvals(
        replace_stale=True,
        task_type=SIGNATORY_TASK_TYPE,
        hrm_object_id=transfer_request.pk,
        company_id=company.id,
        submitter_employee_id=submitter_employee_id,
        line_manager_employee_ids=line_manager_ids,
        department_head_employee_ids=department_head_ids,
        status='pending',
        # Display-only in ERP's Approval Center. HR may be the submitter, so the
        # employee being transferred has to be named in the payload.
        payload=build_erp_payload(transfer_request),
    )


def build_erp_payload(transfer_request):
    employee = transfer_request.employee
    return {
        'employee_id': employee.employee_id,
        'employee_name': employee.employee_full_name(),
        'current_location': transfer_request.current_location.name if transfer_request.current_location_id else None,
        'transferred_location': transfer_request.transferred_location.name if transfer_request.transferred_location_id else None,
        'transfer_date': str(transfer_request.transfer_date) if transfer_request.transfer_date else None,
        'reason': transfer_request.reason,
    }
