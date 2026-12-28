"""
Salary increment requests: the employee's own (self-service) and HR's (management).

Both create a draft holding every final value, edit it while it is a draft, and submit
it to the ERP signatory engine. The signatory handler applies it once the chain approves.
"""
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from signatory_bridge.client import ERPSignatoryClient
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from ..models import SalaryIncrementRequest
from ..serializers.common import (
    current_salary_assignment,
    delete_document_on_commit,
    designation_details,
    named_details,
    salary_structure_details,
    stored_document_name,
)
from ..serializers.salary_increment_request_serializer import (
    SIGNATORY_TASK_TYPE,
    SalaryIncrementRequestCreateSerializer,
    SalaryIncrementRequestDetailSerializer,
    SalaryIncrementRequestListSerializer,
    SalaryIncrementRequestUpdateSerializer,
)
from .utils_approvers import approver_ids, requesting_employee_id
from .utils_notifications import notify_hr_of_request

MODEL_NAME = 'SalaryIncrementRequest'

# Fields recorded in the audit log's before/after snapshot.
AUDITED_FIELDS = (
    'status',
    'current_salary',
    'increment_percentage',
    'final_increment',
    'final_salary',
    'final_designation_id',
    'final_salary_structure_id',
    'final_working_location_id',
    'final_department_id',
    'effective_from',
    'effective_to',
    'remarks',
)


def _audit_snapshot(salary_increment_request):
    snapshot = {}
    for field in AUDITED_FIELDS:
        value = getattr(salary_increment_request, field)
        snapshot[field] = str(value) if value is not None else None
    snapshot['document'] = stored_document_name(salary_increment_request)
    return snapshot


class _SalaryIncrementRequestUtils(AuditLogMixin):
    """What the employee and HR sides share. Subclasses decide whose requests are visible."""

    #: Statuses ``cancel`` accepts.
    CANCELLABLE_STATUSES = ('draft',)
    #: ``all_false`` for the ERP signatory read: True hides the approve/reject buttons.
    ALL_FALSE = True
    #: HR's side sees and sets the supporting document; the employee's never does.
    HR_SIDE = False

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def _detail(self, salary_increment_request):
        return SalaryIncrementRequestDetailSerializer(salary_increment_request, context={
            'request': self.request,
            'all_false': self.ALL_FALSE,
            'cancellable_statuses': self.CANCELLABLE_STATUSES,
            'hr_side': self.HR_SIDE,
        }).data

    def _queryset(self):
        return SalaryIncrementRequest.objects.select_related(
            'employee', 'employee__employee_company', 'employee__employee_department',
            'employee__employee_designation', 'employee__employee_working_location',
            'final_designation', 'final_salary_structure', 'final_working_location', 'final_department',
        )

    def _get_request(self, pk, lock=False):
        raise NotImplementedError

    def _current_salary_data(self, employee):
        """The salary structure in force today, with what the form defaults the final_* fields to."""
        from service_payroll.serializers import EmployeeSalaryStructureDetailSerializer
        assignment = current_salary_assignment(employee)
        if assignment is None:
            raise ValidationError("No active salary structure found")
        data = EmployeeSalaryStructureDetailSerializer(assignment).data
        data['employee_department'] = (
            employee.employee_department.name if employee.employee_department else None
        )
        data['employee_designation'] = (
            employee.employee_designation.title if employee.employee_designation else None
        )
        # The salary a new request is worked out on, whether the employee is paid monthly or hourly.
        data['current_salary'] = assignment.salary_amount
        data['current_placement'] = {
            'designation': designation_details(employee.employee_designation),
            'salary_structure': salary_structure_details(assignment.salary_structure),
            'working_location': named_details(employee.employee_working_location),
            'department': named_details(employee.employee_department),
        }
        return data

    def _add_final_options(self, builder):
        """The designation/structure/location/department pickers for the final values."""
        if self.request.query_params.get("designation", "false") == "true":
            builder.add_designation()
        if self.request.query_params.get("salary_structure", "false") == "true":
            builder.add_salary_structure()
        if self.request.query_params.get("location", "false") == "true":
            builder.add_location()
        if self.request.query_params.get("department", "false") == "true":
            builder.add_department()

    def _paginate(self, queryset):
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        data = paginator.get_paginated_response(SalaryIncrementRequestListSerializer(page, many=True).data)
        self.log_action(request=self.request, action='READ', model_name=MODEL_NAME, record_id='all')
        return data

    def details(self, pk):
        try:
            return self._detail(self._get_request(pk))
        except Exception:
            raise

    def _create(self, employee, created_by_hr):
        serializer = SalaryIncrementRequestCreateSerializer(
            data=self.request.data,
            context={
                'request': self.request, 'employee': employee, 'created_by_hr': created_by_hr,
                'hr_side': self.HR_SIDE,
            },
        )
        serializer.is_valid(raise_exception=True)
        salary_increment_request = serializer.save()
        self.log_action(
            request=self.request,
            action='CREATE',
            model_name=MODEL_NAME,
            record_id=salary_increment_request.id,
            changes={
                'employee_id': employee.employee_id,
                'created_by': self.request.user.username,
                **_audit_snapshot(salary_increment_request),
            }
        )
        return self._detail(salary_increment_request)

    @transaction.atomic
    def update(self, pk):
        try:
            salary_increment_request = self._get_request(pk, lock=True)
            original_data = _audit_snapshot(salary_increment_request)
            serializer = SalaryIncrementRequestUpdateSerializer(
                salary_increment_request, data=self.request.data, partial=True,
                context={'request': self.request, 'hr_side': self.HR_SIDE},
            )
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            salary_increment_request = serializer.save()
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name=MODEL_NAME,
                record_id=salary_increment_request.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': list(serializer.validated_data.keys()),
                    'before': original_data,
                    'after': _audit_snapshot(salary_increment_request),
                }
            )
            return self._detail(salary_increment_request)
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self, pk):
        try:
            salary_increment_request = self._get_request(pk, lock=True)
            if salary_increment_request.status not in self.CANCELLABLE_STATUSES:
                raise ValidationError(
                    f"Request can only be cancelled in {' or '.join(self.CANCELLABLE_STATUSES)} status"
                )
            snapshot = _audit_snapshot(salary_increment_request)
            # A pending request's cancellation reaches ERP through the status sync, which
            # closes the chain so no signatory can approve it afterwards.
            salary_increment_request.status = 'cancelled'
            salary_increment_request.save(update_fields=['status'])
            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name=MODEL_NAME,
                record_id=salary_increment_request.id,
                changes=snapshot
            )
            return {'successful': 'Salary Increment Request Cancelled Successfully'}
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        """Only a draft can be deleted; a submitted request is on record with the signatories."""
        try:
            salary_increment_request = self._get_request(pk, lock=True)
            if salary_increment_request.status != 'draft':
                raise ValidationError('Only a draft request can be deleted.')
            changes = {
                'employee_id': salary_increment_request.employee.employee_id,
                **_audit_snapshot(salary_increment_request),
            }
            delete_document_on_commit(
                stored_document_name(salary_increment_request), salary_increment_request.document.storage,
            )
            salary_increment_request.delete()
            self.log_action(
                request=self.request, action='DELETE', model_name=MODEL_NAME, record_id=pk, changes=changes,
            )
            return {'detail': 'Salary increment request deleted successfully.'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self, pk):
        try:
            salary_increment_request = self._get_request(pk, lock=True)
            if salary_increment_request.status != 'draft':
                raise ValidationError('Only draft status can be submitted')
            self._push_erp_signatory(salary_increment_request)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name=MODEL_NAME,
                record_id=salary_increment_request.id,
                changes={'action': 'submit', **_audit_snapshot(salary_increment_request)}
            )
            submitter = self.request.user.username
            transaction.on_commit(
                lambda: notify_hr_of_request(salary_increment_request, 'submitted', actor=submitter)
            )
            return self._detail(salary_increment_request)
        except Exception:
            raise

    def _submitter_employee_id(self, salary_increment_request):
        return salary_increment_request.employee.employee_id

    def _push_erp_signatory(self, salary_increment_request):
        employee = salary_increment_request.employee
        company = employee.employee_company
        if not company:
            raise ValidationError(f"Employee {employee.employee_id} is not assigned to a company.")
        if not salary_increment_request.effective_from:
            raise ValidationError({'effective_from': 'Effective from is required before submitting.'})

        # The draft may have sat for a while; the increment is worked out on today's salary.
        assignment = current_salary_assignment(employee)
        if assignment is None:
            raise ValidationError("Employee has no active salary structure.")
        if (
            salary_increment_request.is_final_salary_fixed
            and salary_increment_request.final_salary <= assignment.salary_amount
        ):
            raise ValidationError({
                'final_salary': "The employee's current salary has changed and is no longer below the final "
                                "salary. Update the final salary before submitting."
            })
        salary_increment_request.current_salary = assignment.salary_amount
        salary_increment_request.status = 'pending'
        salary_increment_request.save(update_fields=['status', 'current_salary'])

        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type=SIGNATORY_TASK_TYPE,
            hrm_object_id=salary_increment_request.pk,
            company_id=company.id,
            submitter_employee_id=self._submitter_employee_id(salary_increment_request),
            **approver_ids(employee),
            status='pending',
            # Display-only in ERP's Approval Center. HR may be the submitter, so the
            # employee getting the increment is named in the payload.
            payload={
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'increment_percentage': str(salary_increment_request.increment_percentage),
                'current_salary': str(salary_increment_request.current_salary),
                'final_salary': str(salary_increment_request.final_salary),
                'final_designation': (
                    salary_increment_request.final_designation.title
                    if salary_increment_request.final_designation else None
                ),
                'effective_from': str(salary_increment_request.effective_from),
            },
        )


class EmployeeSalaryIncrementRequestUtils(_SalaryIncrementRequestUtils):
    """The logged-in employee's own requests."""

    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.select_related('employee_company').get(
                employee_id=self.request.user.username
            )
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError("Current user does not have employee instance")

    def _get_request(self, pk, lock=False):
        queryset = self._queryset()
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        salary_increment_request = get_object_or_404(queryset, pk=pk)
        if salary_increment_request.employee.employee_id != self.request.user.username:
            raise ValidationError("Permission Denied")
        return salary_increment_request

    def utils(self):
        builder = MetadataBuilder(self.request)
        if self.request.query_params.get("static", "false") == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("status", SalaryIncrementRequest.STATUS_CHOICES)
        self._add_final_options(builder)
        return builder.build()

    def current_salary(self):
        """The employee's salary structure today, which a new request starts from."""
        try:
            return self._current_salary_data(self._current_employee())
        except Exception:
            raise

    def fetch_all(self):
        try:
            queryset = self._queryset().filter(employee=self._current_employee()).order_by('-created_at')
            status_ = self.request.query_params.get("status")
            if status_:
                queryset = queryset.filter(status=status_)
            return self._paginate(queryset)
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._current_employee()
            PrivateUserData.can_action(self.request, employee.employee_company_id)
            return self._create(employee, created_by_hr=False)
        except Exception:
            raise


class SalaryIncrementManagementUtils(_SalaryIncrementRequestUtils):
    """HR's view: every request in the user's companies and locations, and requests HR raises."""

    # HR can withdraw a request until a signatory has approved it.
    CANCELLABLE_STATUSES = ('draft', 'pending')
    ALL_FALSE = False
    HR_SIDE = True

    def _get_request(self, pk, lock=False):
        queryset = self._queryset()
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        salary_increment_request = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(
            self.request,
            salary_increment_request.employee.employee_company_id,
            salary_increment_request.employee.employee_working_location_id,
        )
        return salary_increment_request

    def _get_employee(self, employee_id):
        if not employee_id:
            raise ValidationError({'employee': 'Employee is required.'})
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation', 'employee_working_location'
        ).filter(
            employee_id=employee_id
        ).first()
        if employee is None:
            raise ValidationError({'employee': f"Employee with ID {employee_id} not found"})
        if not employee.employee_company_id:
            raise ValidationError({'employee': f"Employee {employee_id} is not assigned to a company"})
        PrivateUserData.can_action(
            self.request, employee.employee_company_id, employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee_id}'",
        )
        return employee

    def utils(self):
        builder = MetadataBuilder(self.request)
        if self.request.query_params.get("static", "false") == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("status", SalaryIncrementRequest.STATUS_CHOICES)
        if self.request.query_params.get("employee", "false") == "true":
            builder.add_employee(status=['Active'])
        self._add_final_options(builder)
        return builder.build()

    def current_salary(self):
        """An employee's salary structure today, for the create form."""
        try:
            return self._current_salary_data(self._get_employee(self.request.query_params.get("employee_id")))
        except Exception:
            raise

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company Id is required")
            PrivateUserData.can_action(self.request, company_id)

            queryset = self._queryset().filter(
                employee__employee_company__id=company_id,
                employee__employee_working_location__in=self.locations,
            ).order_by('-created_at')

            status_ = self.request.query_params.get("status")
            employee_id = self.request.query_params.get("employee_id")
            created_by_hr = self.request.query_params.get("created_by_hr")
            is_applied = self.request.query_params.get("is_applied")
            search = self.request.query_params.get("search")
            if status_:
                queryset = queryset.filter(status=status_)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if created_by_hr in ('true', 'false'):
                queryset = queryset.filter(created_by_hr=created_by_hr == 'true')
            if is_applied in ('true', 'false'):
                queryset = queryset.filter(is_applied=is_applied == 'true')
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(NameSearch.build_q(search) | Q(employee__employee_id__icontains=search))
            return self._paginate(queryset)
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            employee = self._get_employee(self.request.data.get('employee'))
            return self._create(employee, created_by_hr=True)
        except Exception:
            raise

    def _submitter_employee_id(self, salary_increment_request):
        # HR files the request, so HR is the submitter.
        return requesting_employee_id(self.request)
