from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from ...models import CompanyTermination,STATUS_CHOICES,EmployeeBasicInformation
from ...serializer.employee_termination.employee_termination_serializer import (EmployeeTerminationListSerializer,EmployeeTerminationCreateSerializer,EmployeeTerminationUpdateSerializer,
                                                                                EmployeeTerminationDetailSerializer,SIGNATORY_TASK_TYPE)
from signatory_bridge.client import ERPSignatoryClient

# Fields recorded in the audit log's before/after snapshot.
AUDITED_FIELDS = (
    'status',
    'termination_type',
    'termination_reason',
    'reason_details',
    'initiated_by',
    'notice_period_type',
    'standard_notice_period_days',
    'actual_notice_period_days',
    'notice_period_start_date',
    'last_working_day',
    'effective_date',
    'payment_in_lieu_amount',
    'settlement_amount',
    'employee_agreement',
    'employee_agreement_date',
    'employee_comments',
)

# HR can withdraw a request until a signatory has approved it.
CANCELLABLE_STATUSES = ('draft', 'pending')


def _audit_snapshot(employee_termination):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(employee_termination, field)
        snapshot[field] = str(value) if value is not None else None
    snapshot['termination_letter'] = employee_termination.termination_letter.name if employee_termination.termination_letter else None
    snapshot['supporting_documents'] = employee_termination.supporting_documents.name if employee_termination.supporting_documents else None
    return snapshot


class EmployeeTerminationManagementUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        termination_policy = self.request.query_params.get("termination_policy","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("termination_type",CompanyTermination.TERMINATION_TYPE_CHOICES)
            builder.add_choices("termination_reason",CompanyTermination.TERMINATION_REASONS)
            builder.add_choices("initiated_by",CompanyTermination.INITIATED_BY_CHOICES)
            builder.add_choices("status",STATUS_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active','Terminated'])
        if termination_policy == "true":
            builder.add_company_termination_policy_settings()
        return builder.build()

    def _get_termination(self,pk,lock=False):
        queryset = CompanyTermination.objects.select_related(
            'employee','employee__employee_company','notice_period_type','initiated_by_user'
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_termination = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            employee_termination.employee.employee_company.pk,
            employee_termination.employee.employee_working_location_id
        )
        return employee_termination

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
            raise ValidationError(f"Termination can only be created for an active employee. Current status is '{employee.employee_status}'.")
        return employee

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company Id is required")
            PrivateUserData.can_action(self.request,company_id)

            status_ = self.request.query_params.get("status")
            employee_id = self.request.query_params.get("employee_id")
            termination_type = self.request.query_params.get("termination_type")
            termination_reason = self.request.query_params.get("termination_reason")
            initiated_by = self.request.query_params.get("initiated_by")
            notice_period_type = self.request.query_params.get("notice_period_type")
            search = self.request.query_params.get("search")

            queryset = CompanyTermination.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation','notice_period_type'
            ).filter(
                employee__employee_company__id=company_id,
                employee__employee_working_location__in=self.locations,
            ).order_by('-created_at')
            if status_:
                queryset = queryset.filter(status=status_)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if termination_type:
                queryset = queryset.filter(termination_type=termination_type)
            if termination_reason:
                queryset = queryset.filter(termination_reason=termination_reason)
            if initiated_by:
                queryset = queryset.filter(initiated_by=initiated_by)
            if notice_period_type:
                queryset = queryset.filter(notice_period_type__id=notice_period_type)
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
            serializer = EmployeeTerminationListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyTermination',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            employee_termination = self._get_termination(pk)
            return EmployeeTerminationDetailSerializer(employee_termination,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._get_employee(self.request.data.get('employee'))

            serializer = EmployeeTerminationCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee,'allow_previous_dates':True}
            )
            serializer.is_valid(raise_exception=True)
            employee_termination = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyTermination',
                record_id=employee_termination.id,
                changes={
                    'employee_id': employee.employee_id,
                    'created_by': self.request.user.username,
                    **_audit_snapshot(employee_termination),
                }
            )
            return EmployeeTerminationDetailSerializer(employee_termination,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_termination = self._get_termination(pk,lock=True)
            original_data = _audit_snapshot(employee_termination)

            serializer = EmployeeTerminationUpdateSerializer(
                employee_termination,
                data=self.request.data,
                partial=True,
                context={'request':self.request,'allow_previous_dates':True}
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_termination = serializer.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyTermination',
                record_id=employee_termination.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': list(serializer.validated_data.keys()),
                    'before': original_data,
                    'after': _audit_snapshot(employee_termination),
                }
            )
            return EmployeeTerminationDetailSerializer(employee_termination,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            employee_termination = self._get_termination(pk,lock=True)
            if employee_termination.status not in CANCELLABLE_STATUSES:
                raise ValidationError(f"Request can only be cancelled in {' or '.join(CANCELLABLE_STATUSES)} status")

            snapshot = _audit_snapshot(employee_termination)
            employee_termination.status = 'cancelled'
            employee_termination.save(update_fields=['status'])

            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='CompanyTermination',
                record_id=employee_termination.id,
                changes=snapshot
            )
            return {'successful':'Termination Request Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,termination_id,all_false=False):
        employee_termination = self._get_termination(termination_id,lock=True)
        if employee_termination.status != 'draft':
            raise ValidationError('Only draft status can be submitted')
        self._push_erp_signatory(employee_termination)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='CompanyTermination',
            record_id=employee_termination.id,
            changes={'action': 'submit', 'status': employee_termination.status}
        )
        return EmployeeTerminationDetailSerializer(employee_termination,context={'request': self.request,'all_false':all_false}).data

    def _push_erp_signatory(self, employee_termination):
        if employee_termination.status != 'draft':
            return

        employee = employee_termination.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route termination request {employee_termination} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )
        employee_termination.status = 'pending'
        employee_termination.save(update_fields=['status'])

        # HR files the request, so HR is the submitter, not the employee being terminated.
        # ERP rejects a submitter it has no employee snapshot for, so a non-employee
        # HR account (e.g. an admin) submits without one.
        submitter_employee_id = self.request.user.username
        if not EmployeeBasicInformation.objects.filter(employee_id=submitter_employee_id).exists():
            submitter_employee_id = None
        line_managers = employee_termination._get_line_managers(employee) or []
        department_heads = employee_termination._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type=SIGNATORY_TASK_TYPE,
            hrm_object_id=employee_termination.pk,
            company_id=company.id,
            submitter_employee_id=submitter_employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            status='pending',
            # Display-only in ERP's Approval Center. The submitter there is HR, so the
            # employee being terminated has to be named in the payload.
            payload={
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'termination_type': employee_termination.get_termination_type_display(),
                'termination_reason': employee_termination.get_termination_reason_display(),
                'last_working_day': str(employee_termination.last_working_day) if employee_termination.last_working_day else None,
                'effective_date': str(employee_termination.effective_date) if employee_termination.effective_date else None,
            },
        )
