from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.shortcuts import get_object_or_404
from employee.models import EmployeeBasicInformation
from ...models import EncashmentRequest
from ...serializer.leave_encashment_serializer import (LeaveEncashmentListSerializer,LeaveEncashmentCreateSerializer,LeaveEncashmentUpdateSerializer,
                                                       LeaveEncashmentDetailSerializer,SIGNATORY_TASK_TYPE)
from .utils_encashment_calculations import encashment_breakdown, validate_requested_days
from signatory_bridge.client import ERPSignatoryClient

# Fields recorded in the audit log's before/after snapshot.
AUDITED_FIELDS = (
    'status',
    'number_of_days_requested',
    'total_amount_encashed',
    'employee_comments',
)


def _audit_snapshot(encashment_request):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(encashment_request, field)
        snapshot[field] = str(value) if value is not None else None
    return snapshot


def _parse_year(value):
    if not value:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError("Year must be a valid four digit year")


def push_encashment_to_erp_signatory(encashment_request):
    """
    Moves a draft to pending and opens its approval chain on the ERP signatory engine.
    Re-checks the policy first: the balance or the yearly limit may have changed since the draft was saved.
    """
    if encashment_request.status != 'Draft':
        return

    employee = encashment_request.employee
    company = employee.employee_company
    if not company:
        raise ValueError(
            f"Cannot route encashment request {encashment_request} to ERP signatory engine: "
            f"employee {employee.employee_id} has no company."
        )
    errors = validate_requested_days(employee, encashment_request.number_of_days_requested, exclude_pk=encashment_request.pk)
    if errors:
        raise ValidationError(errors)

    encashment_request.status = 'Pending'
    encashment_request.save(update_fields=['status'])

    line_managers = encashment_request._get_line_managers(employee) or []
    department_heads = encashment_request._get_department_heads(employee) or []
    line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
    department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
    ERPSignatoryClient().create_approvals(
        replace_stale=True,
        task_type=SIGNATORY_TASK_TYPE,
        hrm_object_id=encashment_request.pk,
        company_id=company.id,
        submitter_employee_id=employee.employee_id,
        line_manager_employee_ids=line_manager_ids,
        department_head_employee_ids=department_head_ids,
        status='pending',
        payload={
            # HR may be the submitter, so the employee is named in the payload.
            'employee_name': f"{employee.employee_full_name()}({employee.employee_id})",
            'number_of_days_requested': encashment_request.number_of_days_requested,
        },
    )


class LeaveEncashmentRequestUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        encashable = self.request.query_params.get("encashable","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",EncashmentRequest.STATUS_CHOICES)
        data = builder.build()
        if encashable == "true":
            data["encashable"] = self._encashable_balance()
        return data

    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.select_related('employee_company').get(
                employee_id=self.request.user.username
            )
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError("Current user does not have employee instance")

    def _get_own_encashment(self,pk,lock=False):
        queryset = EncashmentRequest.objects.select_related('employee','employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        encashment_request = get_object_or_404(queryset,pk=pk)
        if encashment_request.employee.employee_id != self.request.user.username:
            raise ValidationError("Permission Denied")
        PrivateUserData.can_action(self.request,encashment_request.employee.employee_company.pk)
        return encashment_request

    def _encashable_balance(self):
        """How many earned leave days the current employee can encash, and why not if none."""
        employee = self._current_employee()
        PrivateUserData.can_action(self.request,employee.employee_company.pk)
        return encashment_breakdown(
            employee,
            year=_parse_year(self.request.query_params.get("year")),
            exclude_pk=self.request.query_params.get("encashment_id") or None,
        )

    def fetch_all(self):
        try:
            employee = self._current_employee()
            status_ = self.request.query_params.get("status")
            year = _parse_year(self.request.query_params.get("year"))
            queryset = EncashmentRequest.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation'
            ).filter(employee=employee).order_by('-created_at')
            if status_:
                queryset = queryset.filter(status=status_)
            if year:
                queryset = queryset.filter(created_at__year=year)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = LeaveEncashmentListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EncashmentRequest',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            encashment_request = self._get_own_encashment(pk)
            return LeaveEncashmentDetailSerializer(encashment_request,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._current_employee()
            PrivateUserData.can_action(self.request,employee.employee_company.pk)

            serializer = LeaveEncashmentCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee}
            )
            serializer.is_valid(raise_exception=True)
            encashment_request = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EncashmentRequest',
                record_id=encashment_request.id,
                changes={
                    'employee_id': employee.employee_id,
                    **_audit_snapshot(encashment_request),
                }
            )
            return LeaveEncashmentDetailSerializer(encashment_request,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            encashment_request = self._get_own_encashment(pk,lock=True)
            original_data = _audit_snapshot(encashment_request)

            serializer = LeaveEncashmentUpdateSerializer(
                encashment_request,
                data=self.request.data,
                partial=True,
                context={'request':self.request}
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            encashment_request = serializer.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EncashmentRequest',
                record_id=encashment_request.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': list(serializer.validated_data.keys()),
                    'before': original_data,
                    'after': _audit_snapshot(encashment_request),
                }
            )
            return LeaveEncashmentDetailSerializer(encashment_request,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            encashment_request = self._get_own_encashment(pk,lock=True)
            if encashment_request.status != 'Draft':
                raise ValidationError("Request can only be cancelled in draft status")

            snapshot = _audit_snapshot(encashment_request)
            encashment_request.status = 'Cancelled'
            encashment_request.save(update_fields=['status'])

            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='EncashmentRequest',
                record_id=encashment_request.id,
                changes=snapshot
            )
            return {'successful':'Encashment Request Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,encashment_id,all_false=False):
        encashment_request = self._get_own_encashment(encashment_id,lock=True)
        if encashment_request.status != 'Draft':
            raise ValidationError('Only draft status can be submitted')
        push_encashment_to_erp_signatory(encashment_request)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EncashmentRequest',
            record_id=encashment_request.id,
            changes={'action': 'submit', 'status': encashment_request.status}
        )
        return LeaveEncashmentDetailSerializer(encashment_request,context={'request': self.request,'all_false':all_false}).data
