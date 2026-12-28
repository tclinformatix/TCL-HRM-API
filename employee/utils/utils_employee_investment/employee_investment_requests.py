from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.shortcuts import get_object_or_404
from ...models import EmployeeInvestments,EmployeeBasicInformation
from ...serializer.employee_investment.employee_investment_serializer import (EmployeeInvestmentListSerializer,EmployeeInvestmentCreateSerializer,EmployeeInvestmentUpdateSerializer,
                                                                              EmployeeInvestmentDetailSerializer,SIGNATORY_TASK_TYPE)
from signatory_bridge.client import ERPSignatoryClient

# Fields recorded in the audit log's before/after snapshot.
AUDITED_FIELDS = (
    'declaration_status',
    'fiscal_year',
    'investment_type',
    'investment_amount',
    'investment_description',
    'investment_date',
    'maturity_date',
)


def _audit_snapshot(employee_investment):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(employee_investment, field)
        snapshot[field] = str(value) if value is not None else None
    snapshot['investment_document'] = employee_investment.investment_document.name if employee_investment.investment_document else None
    return snapshot


class EmployeeInvestmentRequestUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("investment_type",EmployeeInvestments.INVESTMENT_TYPE_CHOICES)
            builder.add_choices("declaration_status",EmployeeInvestments.DECLARATION_STATUS_CHOICES)

        return builder.build()

    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.select_related('employee_company').get(
                employee_id=self.request.user.username
            )
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError("Current user does not have employee instance")

    def _get_own_investment(self,pk,lock=False):
        queryset = EmployeeInvestments.objects.select_related('employee','employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_investment = get_object_or_404(queryset,pk=pk)
        if employee_investment.employee.employee_id != self.request.user.username:
            raise ValidationError("Permission Denied")
        PrivateUserData.can_action(self.request,employee_investment.employee.employee_company.pk)
        return employee_investment

    def fetch_all(self):
        try:
            employee = self._current_employee()
            status_ = self.request.query_params.get("status")
            investment_type = self.request.query_params.get("investment_type")
            fiscal_year = self.request.query_params.get("fiscal_year")
            queryset = EmployeeInvestments.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation'
            ).filter(employee=employee).order_by('-declaration_date','-id')
            if status_:
                queryset = queryset.filter(declaration_status=status_)
            if investment_type:
                queryset = queryset.filter(investment_type=investment_type)
            if fiscal_year:
                queryset = queryset.filter(fiscal_year=fiscal_year)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeInvestmentListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeInvestments',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            employee_investment = self._get_own_investment(pk)
            return EmployeeInvestmentDetailSerializer(employee_investment,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._current_employee()
            PrivateUserData.can_action(self.request,employee.employee_company.pk)

            serializer = EmployeeInvestmentCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee}
            )
            serializer.is_valid(raise_exception=True)
            employee_investment = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeInvestments',
                record_id=employee_investment.id,
                changes={
                    'employee_id': employee.employee_id,
                    **_audit_snapshot(employee_investment),
                }
            )
            return EmployeeInvestmentDetailSerializer(employee_investment,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_investment = self._get_own_investment(pk,lock=True)
            original_data = _audit_snapshot(employee_investment)

            serializer = EmployeeInvestmentUpdateSerializer(
                employee_investment,
                data=self.request.data,
                partial=True,
                context={'request':self.request}
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_investment = serializer.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeInvestments',
                record_id=employee_investment.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': list(serializer.validated_data.keys()),
                    'before': original_data,
                    'after': _audit_snapshot(employee_investment),
                }
            )
            return EmployeeInvestmentDetailSerializer(employee_investment,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            employee_investment = self._get_own_investment(pk,lock=True)
            if employee_investment.declaration_status != 'Draft':
                raise ValidationError("Request can only be cancelled in draft status")

            snapshot = _audit_snapshot(employee_investment)
            record_id = employee_investment.id
            employee_investment.declaration_status = 'Cancelled'
            employee_investment.save(update_fields=['declaration_status'])

            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='EmployeeInvestments',
                record_id=record_id,
                changes=snapshot
            )
            return {'successful':'Investment Declaration Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,investment_id,all_false=False):
        employee_investment = self._get_own_investment(investment_id,lock=True)
        if employee_investment.declaration_status != 'Draft':
            raise ValidationError('Only draft status can be submitted')
        self._push_erp_signatory(employee_investment)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EmployeeInvestments',
            record_id=employee_investment.id,
            changes={'action': 'submit', 'declaration_status': employee_investment.declaration_status}
        )
        return EmployeeInvestmentDetailSerializer(employee_investment,context={'request': self.request,'all_false':all_false}).data

    def _push_erp_signatory(self, employee_investment):
        if employee_investment.declaration_status != 'Draft':
            return

        employee = employee_investment.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route investment declaration {employee_investment} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )
        employee_investment.declaration_status = 'Pending'
        employee_investment.save(update_fields=['declaration_status'])

        line_managers = employee_investment._get_line_managers(employee) or []
        department_heads = employee_investment._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type=SIGNATORY_TASK_TYPE,
            hrm_object_id=employee_investment.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            status='pending',
            payload={
                'investment_type': employee_investment.get_investment_type_display(),
                'investment_amount': str(employee_investment.investment_amount),
                'fiscal_year': employee_investment.fiscal_year,
            },
        )
