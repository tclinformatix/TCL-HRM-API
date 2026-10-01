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
from employee.models import EmployeeBasicInformation
from ...models import EncashmentRequest
from ...serializer.leave_encashment_serializer import (LeaveEncashmentListSerializer,LeaveEncashmentCreateSerializer,LeaveEncashmentUpdateSerializer,
                                                       LeaveEncashmentDetailSerializer)
from .utils_encashment_calculations import encashment_breakdown
from .leave_encashment_requests import _audit_snapshot, _parse_year, push_encashment_to_erp_signatory

# HR can withdraw a request until a signatory has approved it.
CANCELLABLE_STATUSES = ('Draft', 'Pending')

# An employee's own draft stays private to them until submitted; HR only sees drafts it created.
HR_VISIBLE_ENCASHMENTS = ~Q(status='Draft') | Q(created_by_hr=True)


class LeaveEncashmentManagementUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        encashable = self.request.query_params.get("encashable","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",EncashmentRequest.STATUS_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active'])
        data = builder.build()
        if encashable == "true":
            data["encashable"] = self._encashable_balance()
        return data

    def _get_encashment(self,pk,lock=False):
        queryset = EncashmentRequest.objects.select_related(
            'employee','employee__employee_company'
        ).filter(HR_VISIBLE_ENCASHMENTS)
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        encashment_request = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            encashment_request.employee.employee_company.pk,
            encashment_request.employee.employee_working_location_id
        )
        return encashment_request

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
        return employee

    def _encashable_balance(self):
        """How many earned leave days the selected employee can encash, and why not if none."""
        employee = self._get_employee(self.request.query_params.get("employee_id"))
        return encashment_breakdown(
            employee,
            year=_parse_year(self.request.query_params.get("year")),
            exclude_pk=self.request.query_params.get("encashment_id") or None,
        )

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company Id is required")
            PrivateUserData.can_action(self.request,company_id)

            status_ = self.request.query_params.get("status")
            employee_id = self.request.query_params.get("employee_id")
            year = _parse_year(self.request.query_params.get("year"))
            search = self.request.query_params.get("search")

            queryset = EncashmentRequest.objects.select_related(
                'employee','employee__employee_department','employee__employee_designation'
            ).filter(
                HR_VISIBLE_ENCASHMENTS,
                employee__employee_company__id=company_id,
                employee__employee_working_location__in=self.locations,
            ).order_by('-created_at')
            if status_:
                queryset = queryset.filter(status=status_)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if year:
                queryset = queryset.filter(created_at__year=year)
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
            encashment_request = self._get_encashment(pk)
            return LeaveEncashmentDetailSerializer(encashment_request,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._get_employee(self.request.data.get('employee'))

            serializer = LeaveEncashmentCreateSerializer(
                data=self.request.data,
                context={'request':self.request,'employee':employee}
            )
            serializer.is_valid(raise_exception=True)
            encashment_request = serializer.save(created_by_hr=True)

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EncashmentRequest',
                record_id=encashment_request.id,
                changes={
                    'employee_id': employee.employee_id,
                    'created_by': self.request.user.username,
                    **_audit_snapshot(encashment_request),
                }
            )
            return LeaveEncashmentDetailSerializer(encashment_request,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            encashment_request = self._get_encashment(pk,lock=True)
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
            return LeaveEncashmentDetailSerializer(encashment_request,context={'request':self.request,'all_false':False}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            encashment_request = self._get_encashment(pk,lock=True)
            if encashment_request.status not in CANCELLABLE_STATUSES:
                raise ValidationError(f"Request can only be cancelled in {' or '.join(CANCELLABLE_STATUSES)} status")

            encashment_request.status = 'Cancelled'
            encashment_request.save(update_fields=['status'])

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EncashmentRequest',
                record_id=encashment_request.id,
                changes={
                    'action': 'Cancel',
                }
            )
            return {'successful':'Encashment Request Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,encashment_id,all_false=False):
        encashment_request = self._get_encashment(encashment_id,lock=True)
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
