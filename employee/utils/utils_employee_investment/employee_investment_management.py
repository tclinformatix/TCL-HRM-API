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

# HR can withdraw a declaration until a signatory has approved it.
CANCELLABLE_STATUSES = ('Draft', 'Pending')


def _audit_snapshot(employee_investment):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(employee_investment, field)
        snapshot[field] = str(value) if value is not None else None
    snapshot['investment_document'] = employee_investment.investment_document.name if employee_investment.investment_document else None
    return snapshot


class EmployeeInvestmentManagementUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("investment_type",EmployeeInvestments.INVESTMENT_TYPE_CHOICES)
            builder.add_choices("declaration_status",EmployeeInvestments.DECLARATION_STATUS_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active'])
        return builder.build()

    def _get_investment(self,pk,lock=False):
        queryset = EmployeeInvestments.objects.select_related('employee','employee__employee_company')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_investment = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            employee_investment.employee.employee_company.pk,
            employee_investment.employee.employee_working_location_id
        )
        return employee_investment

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
            raise ValidationError(f"Investment can only be declared for an active employee. Current status is '{employee.employee_status}'.")
        return employee

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company Id is required")
            PrivateUserData.can_action(self.request,company_id)

            status_ = self.request.query_params.get("status")
            employee_id = self.request.query_params.get("employee_id")
            investment_type = self.request.query_params.get("investment_type")
            fiscal_year = self.request.query_params.get("fiscal_year")
            search = self.request.query_params.get("search")

            queryset = EmployeeInvestments.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation'
            ).filter(
                employee__employee_company__id=company_id,
                employee__employee_working_location__in=self.locations,
            ).order_by('-declaration_date','-id')
            if status_:
                queryset = queryset.filter(declaration_status=status_)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if investment_type:
                queryset = queryset.filter(investment_type=investment_type)
            if fiscal_year:
                queryset = queryset.filter(fiscal_year=fiscal_year)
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
            employee_investment = self._get_investment(pk)
            return EmployeeInvestmentDetailSerializer(employee_investment,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._get_employee(self.request.data.get('employee'))

            serializer = EmployeeInvestmentCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee}
            )
            serializer.is_valid(raise_exception=True)
            employee_investment = serializer.save(created_by_hr=True)

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeInvestments',
                record_id=employee_investment.id,
                changes={
                    'employee_id': employee.employee_id,
                    'created_by': self.request.user.username,
                    **_audit_snapshot(employee_investment),
                }
            )
            return EmployeeInvestmentDetailSerializer(employee_investment,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_investment = self._get_investment(pk,lock=True)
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
            return EmployeeInvestmentDetailSerializer(employee_investment,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            employee_investment = self._get_investment(pk,lock=True)
            if employee_investment.declaration_status not in CANCELLABLE_STATUSES:
                raise ValidationError(f"Request can only be cancelled in {' or '.join(CANCELLABLE_STATUSES)} status")

            employee_investment.declaration_status = 'Cancelled'
            employee_investment.save(update_fields=['declaration_status'])

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeInvestments',
                record_id=employee_investment.id,
                changes={
                    'action': 'Cancel',
                }
            )
            return {'successful':'Investment Declaration Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,investment_id,all_false=False):
        employee_investment = self._get_investment(investment_id,lock=True)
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
