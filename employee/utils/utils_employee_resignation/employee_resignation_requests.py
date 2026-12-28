from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.shortcuts import get_object_or_404
from ...models import EmployeeResignation,STATUS_CHOICES,EmployeeBasicInformation
from ...serializer.employee_resignation.employee_resignation_serializer import (EmployeeResignationListSerializer,EmployeeResignationCreateSerializer,EmployeeResignationUpdateSerializer,
                                                                                EmployeeResignationDetailSerializer,SIGNATORY_TASK_TYPE)
from signatory_bridge.client import ERPSignatoryClient

# Fields recorded in the audit log's before/after snapshot.
AUDITED_FIELDS = (
    'status',
    'resignation_reason',
    'reason_details',
    'notice_period_type',
    'standard_notice_period_days',
    'actual_notice_period_days',
    'notice_period_start_date',
    'last_working_day',
    'payment_in_lieu_amount',
    'employee_comments',
)


def _audit_snapshot(employee_resignation):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(employee_resignation, field)
        snapshot[field] = str(value) if value is not None else None
    snapshot['resignation_letter'] = employee_resignation.resignation_letter.name if employee_resignation.resignation_letter else None
    return snapshot


class EmployeeResignationRequestUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        resignation_policy = self.request.query_params.get("resignation_policy","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("resignation_reason",EmployeeResignation.RESIGNATION_REASONS)
            builder.add_choices("status",STATUS_CHOICES)
        if resignation_policy == "true":
            builder.add_company_resignation_policy_settings()

        return builder.build()

    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.select_related('employee_company').get(
                employee_id=self.request.user.username
            )
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError("Current user does not have employee instance")

    def _get_own_resignation(self,pk,lock=False):
        queryset = EmployeeResignation.objects.select_related('employee','employee__employee_company','notice_period_type')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_resignation = get_object_or_404(queryset,pk=pk)
        if employee_resignation.employee.employee_id != self.request.user.username:
            raise ValidationError("Permission Denied")
        PrivateUserData.can_action(self.request,employee_resignation.employee.employee_company.pk)
        return employee_resignation

    def fetch_all(self):
        try:
            employee = self._current_employee()
            status_ = self.request.query_params.get("status")
            queryset = EmployeeResignation.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation','notice_period_type'
            ).filter(employee=employee).order_by('-created_at')
            if status_:
                queryset = queryset.filter(status=status_)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeResignationListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeResignation',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            employee_resignation = self._get_own_resignation(pk)
            return EmployeeResignationDetailSerializer(employee_resignation,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._current_employee()
            PrivateUserData.can_action(self.request,employee.employee_company.pk)

            serializer = EmployeeResignationCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee}
            )
            serializer.is_valid(raise_exception=True)
            employee_resignation = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeResignation',
                record_id=employee_resignation.id,
                changes={
                    'employee_id': employee.employee_id,
                    'status': employee_resignation.status,
                    **_audit_snapshot(employee_resignation),
                }
            )
            return EmployeeResignationDetailSerializer(employee_resignation,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_resignation = self._get_own_resignation(pk,lock=True)
            original_data = _audit_snapshot(employee_resignation)

            serializer = EmployeeResignationUpdateSerializer(
                employee_resignation,
                data=self.request.data,
                partial=True,
                context={'request':self.request}
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_resignation = serializer.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeResignation',
                record_id=employee_resignation.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': list(serializer.validated_data.keys()),
                    'before': original_data,
                    'after': _audit_snapshot(employee_resignation),
                }
            )
            return EmployeeResignationDetailSerializer(employee_resignation,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            employee_resignation = self._get_own_resignation(pk,lock=True)
            if employee_resignation.status != 'draft':
                raise ValidationError("Request can only be cancelled in draft status")

            snapshot = _audit_snapshot(employee_resignation)
            record_id = employee_resignation.id
            employee_resignation.status = 'cancelled'
            employee_resignation.save(update_fields=['status'])

            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='EmployeeResignation',
                record_id=record_id,
                changes=snapshot
            )
            return {'successful':'Resignation Request Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,resignation_id,all_false=False):
        employee_resignation = self._get_own_resignation(resignation_id,lock=True)
        if employee_resignation.status != 'draft':
            raise ValidationError('Only draft status can be submitted')
        self._push_erp_signatory(employee_resignation)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EmployeeResignation',
            record_id=employee_resignation.id,
            changes={'action': 'submit', 'status': employee_resignation.status}
        )
        return EmployeeResignationDetailSerializer(employee_resignation,context={'request': self.request,'all_false':all_false}).data

    def _push_erp_signatory(self, employee_resignation):
        if employee_resignation.status != 'draft':
            return

        employee = employee_resignation.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route resignation request {employee_resignation} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )
        employee_resignation.status = 'pending'
        employee_resignation.save(update_fields=['status'])

        line_managers = employee_resignation._get_line_managers(employee) or []
        department_heads = employee_resignation._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type=SIGNATORY_TASK_TYPE,
            hrm_object_id=employee_resignation.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            status='pending',
            payload={
                'resignation_reason': employee_resignation.get_resignation_reason_display(),
                'last_working_day': str(employee_resignation.last_working_day) if employee_resignation.last_working_day else None,
            },
        )
