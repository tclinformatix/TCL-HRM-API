import logging
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from rest_framework.exceptions import PermissionDenied, ValidationError
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from manage_permissions.manage_permission_decorators import check_user_permission
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from notification.utils.service import notification_service
from ...models import BonusRecord, BonusType, EmployeeSalaryStructure
from ..utils_workhours import get_working_hours_per_month
from ...serializers import (
    BonusRecordListSerializer,
    BonusRecordDetailSerializer,
    BonusRecordCreateSerializer,
    BonusRecordUpdateSerializer,
    BonusRecordDecisionSerializer,
    BonusRecordBulkDecisionSerializer,
    BONUS_RECORD_PERMISSION,
    BONUS_RECORD_EDITABLE_STATUSES,
    BONUS_RECORD_DELETABLE_STATUSES,
    BONUS_RECORD_MARK_AS_PAID_ACTION,
)

logger = logging.getLogger(__name__)

BONUS_RECORD_LIST_URL = 'salary/bonus-records'


def notify_bonus_permission_holders(company, actions, title, description, url=BONUS_RECORD_LIST_URL, exclude_username=None):
    """
    Notify everyone in `company` who holds any of `actions` on bonus records.

    Sent after the surrounding transaction commits, so a rolled-back change
    notifies nobody, and a notification failure is logged rather than raised:
    the bonus is already saved and must not turn into an error for the caller.
    """
    def send():
        try:
            permissions = Permission.objects.filter(
                feature__name=BONUS_RECORD_PERMISSION,
                action__name__in=actions,
            )
            users = ManagePermission.get_users_with_permission(permissions, company_id=company.pk)
            if exclude_username:
                users = {user for user in users if user.username != exclude_username}
            if not users:
                return
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=notification_service.generate_link(url),
                company=company,
            )
            notification_service.send_to_multiple_users(notification=notification, users=users)
        except Exception:
            logger.exception("Could not send bonus record notification (%s).", title)

    transaction.on_commit(send)


def notify_bonus_deciders(company, title, description, url=BONUS_RECORD_LIST_URL, exclude_username=None):
    """Tell everyone who can approve or reject bonus records in `company` that one is waiting."""
    notify_bonus_permission_holders(company, ['approve', 'reject'], title, description, url, exclude_username)


def notify_bonus_payers(company, title, description, url=BONUS_RECORD_LIST_URL, exclude_username=None):
    """Tell everyone who can mark bonus records as paid in `company` that one is ready for payment."""
    notify_bonus_permission_holders(
        company, [BONUS_RECORD_MARK_AS_PAID_ACTION], title, description, url, exclude_username
    )


class BonusRecordUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        employee = self.request.query_params.get("employee", "false")
        bonus_type = self.request.query_params.get("bonus_type", "false")
        pay_period = self.request.query_params.get("pay_period", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("status", BonusRecord.STATUS_CHOICES)
            builder.add_choices("calculation_types", BonusType.CALCULATION_TYPE_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if bonus_type == "true":
            builder.add_bonus_type()
        if pay_period == "true":
            builder.add_pay_period()
        return builder.build()

    def _detail(self, bonus_record):
        return BonusRecordDetailSerializer(bonus_record, context={'request': self.request}).data

    def _base_queryset(self):
        return BonusRecord.objects.select_related('employee', 'bonus_type', 'pay_period').filter(
            employee__employee_working_location__in=self.locations
        )

    def _get_bonus_record(self, pk, lock=False):
        queryset = BonusRecord.objects.select_related(
            'employee', 'employee__employee_company', 'employee__employee_designation',
            'employee__employee_department', 'bonus_type', 'pay_period', 'approved_by'
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        bonus_record = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(
            self.request,
            bonus_record.employee.employee_company_id,
            bonus_record.employee.employee_working_location_id
        )
        return bonus_record

    def _check_employee_access(self, employee):
        PrivateUserData.can_action(
            self.request,
            employee.employee_company_id,
            employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'"
        )

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            status_ = self.request.query_params.get("status")
            employee_id = self.request.query_params.get("employee_id")
            bonus_type_id = self.request.query_params.get("bonus_type_id")
            pay_period_id = self.request.query_params.get("pay_period_id")
            bonus_date_from = self.request.query_params.get("bonus_date_from")
            bonus_date_to = self.request.query_params.get("bonus_date_to")
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)

            queryset = self._base_queryset().filter(
                employee__employee_company__id=company_id
            ).order_by('-bonus_date', '-created_at')

            if status_:
                queryset = queryset.filter(status=status_)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if bonus_type_id:
                queryset = queryset.filter(bonus_type__id=bonus_type_id)
            if pay_period_id:
                queryset = queryset.filter(pay_period__id=pay_period_id)
            if bonus_date_from:
                queryset = queryset.filter(bonus_date__gte=bonus_date_from)
            if bonus_date_to:
                queryset = queryset.filter(bonus_date__lte=bonus_date_to)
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
                    NameSearch.build_q(search) |
                    Q(employee__employee_id__icontains=search) |
                    Q(bonus_type__bonus_name__icontains=search) |
                    Q(bonus_type__bonus_code__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = BonusRecordListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='BonusRecord',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return self._detail(self._get_bonus_record(pk))
        except Exception:
            raise

    def calculate_amount(self):
        """Preview the amount a bonus type works out to for an employee, before raising it."""
        try:
            employee_id = self.request.query_params.get("employee_id")
            bonus_type_id = self.request.query_params.get("bonus_type_id")
            if not employee_id or not bonus_type_id:
                raise ValidationError("employee_id and bonus_type_id are required")

            employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)
            self._check_employee_access(employee)
            bonus_type = get_object_or_404(BonusType, pk=bonus_type_id, is_active=True)
            if employee.employee_company_id != bonus_type.company_id:
                raise ValidationError("Employee and bonus type must belong to the same company")

            salary = self._salary_breakdown(employee)
            data = {
                'employee_id': employee.employee_id,
                'bonus_type_id': bonus_type.id,
                'bonus_type_name': bonus_type.bonus_name,
                'calculation_type': bonus_type.calculation_type,
                'breakdown': {
                    'salary': salary,
                    'bonus_type': {
                        'bonus_name': bonus_type.bonus_name,
                        'bonus_code': bonus_type.bonus_code,
                        'calculation_type': bonus_type.calculation_type,
                        'calculation_type_display': bonus_type.get_calculation_type_display(),
                        'percentage': bonus_type.percentage,
                        'default_amount': bonus_type.default_amount,
                        'is_taxable': bonus_type.is_taxable,
                    },
                },
            }
            try:
                # Pass the salary already looked up so the breakdown and the amount use the same figure.
                data['calculated_amount'] = BonusRecord(employee=employee, bonus_type=bonus_type).calculate_bonus_amount(
                    employee_salary=salary['monthly_salary'] if salary else None
                )
                data['message'] = 'Calculated from the bonus type and salary, for reference. Enter the bonus amount to pay.'
            except ValueError as e:
                data['calculated_amount'] = None
                data['message'] = f'{e}. Enter the bonus amount to pay.'
            return data
        except Exception:
            raise

    @staticmethod
    def _salary_breakdown(employee):
        """
        The employee's active salary and where it comes from, mirroring
        `EmployeeSalaryStructure.salary_amount`. None when no structure is assigned.
        """
        assignment = EmployeeSalaryStructure.objects.filter(
            employee=employee, is_active=True
        ).select_related('salary_structure').first()
        if not assignment:
            return None

        structure = assignment.salary_structure
        if assignment.custom_base_salary and assignment.custom_base_salary > 0:
            basis, rate, is_custom = 'BASE_SALARY', assignment.custom_base_salary, True
        elif assignment.custom_hourly_rate and assignment.custom_hourly_rate > 0:
            basis, rate, is_custom = 'HOURLY_RATE', assignment.custom_hourly_rate, True
        elif structure.base_salary:
            basis, rate, is_custom = 'BASE_SALARY', structure.base_salary, False
        elif structure.hourly_rate:
            basis, rate, is_custom = 'HOURLY_RATE', structure.hourly_rate, False
        else:
            basis, rate, is_custom = None, None, False

        return {
            'salary_structure_id': structure.id,
            'salary_structure_name': structure.structure_name,
            'salary_basis': basis,
            'rate': rate,
            'is_custom': is_custom,
            'working_hours_per_month': (
                get_working_hours_per_month(employee.employee_company) if basis == 'HOURLY_RATE' else None
            ),
            'monthly_salary': assignment.salary_amount,
        }

    @transaction.atomic
    def create(self):
        try:
            serializer = BonusRecordCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            self._check_employee_access(serializer.validated_data['employee'])
            bonus_record = serializer.save()
            data = self._detail(bonus_record)
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='BonusRecord',
                record_id=bonus_record.pk,
                changes=data
            )
            employee = bonus_record.employee
            notify_bonus_deciders(
                company=employee.employee_company,
                title=f"Bonus approval required - {employee.employee_id}",
                description=(
                    f"A {bonus_record.bonus_type.bonus_name} bonus for {employee.employee_full_name()} "
                    f"({bonus_record.pay_period.period_name}) is pending your approval."
                ),
                url=f'{BONUS_RECORD_LIST_URL}/{bonus_record.pk}',
                exclude_username=self.request.user.username,
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            bonus_record = self._get_bonus_record(pk, lock=True)
            if bonus_record.status not in BONUS_RECORD_EDITABLE_STATUSES:
                raise ValidationError(f"Cannot update a bonus record that is {bonus_record.get_status_display().lower()}.")
            old_data = self._detail(bonus_record)
            serializer = BonusRecordUpdateSerializer(bonus_record, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            bonus_record = serializer.save()
            new_data = self._detail(bonus_record)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='BonusRecord',
                record_id=pk,
                changes=self._get_changes(old_data, new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            bonus_record = self._get_bonus_record(pk, lock=True)
            if bonus_record.status not in BONUS_RECORD_DELETABLE_STATUSES:
                raise ValidationError(f"Cannot delete a bonus record that is {bonus_record.get_status_display().lower()}.")
            bonus_record_data = self._detail(bonus_record)
            bonus_record.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='BonusRecord',
                record_id=pk,
                changes=bonus_record_data
            )
            return {"detail": "Bonus record deleted successfully."}
        except Exception:
            raise

    def _decide(self, pk, new_status, remarks=None):
        """Approve or reject a pending bonus. No signatory chain: whoever holds the permission decides."""
        bonus_record = self._get_bonus_record(pk, lock=True)
        if bonus_record.status != 'PENDING':
            raise ValidationError(
                f"Only a pending bonus record can be {new_status.lower()}. "
                f"This one is {bonus_record.get_status_display().lower()}."
            )

        old_status = bonus_record.status
        bonus_record.status = new_status
        bonus_record.approved_by = getattr(self.request.user, 'employee_profile', None)
        bonus_record.approved_at = timezone.now()
        update_fields = ['status', 'approved_by', 'approved_at', 'updated_at']
        if remarks:
            bonus_record.remarks = remarks
            update_fields.append('remarks')
        bonus_record.save(update_fields=update_fields)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='BonusRecord',
            record_id=pk,
            changes={
                'status': {'old': old_status, 'new': new_status},
                'approved_by': bonus_record.approved_by_id,
                'approved_at': bonus_record.approved_at.isoformat(),
                'remarks': remarks,
            }
        )
        return bonus_record

    def _decision_remarks(self):
        serializer = BonusRecordDecisionSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data.get('remarks')

    def _notify_approved(self, bonus_record):
        employee = bonus_record.employee
        period = f" ({bonus_record.pay_period.period_name})" if bonus_record.pay_period_id else ""
        notify_bonus_payers(
            company=employee.employee_company,
            title=f"Bonus ready for payment - {employee.employee_id}",
            description=(
                f"The {bonus_record.bonus_type.bonus_name} bonus for {employee.employee_full_name()}{period} "
                f"has been approved and is ready to be marked as paid."
            ),
            url=f'{BONUS_RECORD_LIST_URL}/{bonus_record.pk}',
            exclude_username=self.request.user.username,
        )

    @transaction.atomic
    def approve(self, pk):
        try:
            bonus_record = self._decide(pk, 'APPROVED', self._decision_remarks())
            self._notify_approved(bonus_record)
            return self._detail(bonus_record)
        except Exception:
            raise

    @transaction.atomic
    def reject(self, pk):
        try:
            return self._detail(self._decide(pk, 'REJECTED', self._decision_remarks()))
        except Exception:
            raise

    def _can_decide(self, action):
        user = self.request.user
        if user.is_superuser:
            return True
        company_id = getattr(getattr(user, 'employee_profile', None), 'employee_company_id', None)
        return check_user_permission(user, BONUS_RECORD_PERMISSION, action, company_id)

    def bulk_decide(self):
        """
        Approve or reject many pending bonus records in one call.

        Each record is decided in its own savepoint, so one that is no longer
        pending or out of the caller's scope is reported back and skipped
        rather than failing the rest. Approvals are announced to the payers
        once per company, not once per record.
        """
        serializer = BonusRecordBulkDecisionSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data['action']
        remarks = serializer.validated_data.get('remarks')
        new_status = 'APPROVED' if action == 'approve' else 'REJECTED'
        if not self._can_decide(action):
            raise PermissionDenied(f"You do not have permission to {action} bonus records.")

        bonus_record_ids = list(dict.fromkeys(serializer.validated_data['bonus_record_ids']))
        results = []
        approved_by_company = {}
        with transaction.atomic():
            for pk in bonus_record_ids:
                try:
                    with transaction.atomic():
                        bonus_record = self._decide(pk, new_status, remarks)
                except Exception as e:
                    results.append({'bonus_record_id': pk, 'success': False, 'message': flatten_error(e)})
                    continue
                employee = bonus_record.employee
                results.append({
                    'bonus_record_id': pk,
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'status': bonus_record.get_status_display(),
                    'success': True,
                    'message': f"Bonus record {new_status.lower()}.",
                })
                if new_status == 'APPROVED':
                    company = employee.employee_company
                    approved_by_company.setdefault(company.pk, (company, []))[1].append(bonus_record)

            for company, records in approved_by_company.values():
                if len(records) == 1:
                    self._notify_approved(records[0])
                    continue
                notify_bonus_payers(
                    company=company,
                    title=f"{len(records)} bonuses ready for payment",
                    description=(
                        f"{len(records)} bonus records have been approved and are ready to be marked as paid."
                    ),
                    url=f'{BONUS_RECORD_LIST_URL}?company_id={company.pk}&status=APPROVED',
                    exclude_username=self.request.user.username,
                )

        succeeded = sum(1 for result in results if result['success'])
        return {
            'action': action,
            'total': len(results),
            'succeeded': succeeded,
            'failed': len(results) - succeeded,
            'results': results,
        }

    @transaction.atomic
    def mark_as_paid(self, pk):
        try:
            bonus_record = self._get_bonus_record(pk, lock=True)
            if bonus_record.status != 'APPROVED':
                raise ValidationError(
                    f"Only an approved bonus record can be marked as paid. "
                    f"This one is {bonus_record.get_status_display().lower()}."
                )
            bonus_record.status = 'PAID'
            bonus_record.save(update_fields=['status', 'updated_at'])
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='BonusRecord',
                record_id=pk,
                changes={'status': {'old': 'APPROVED', 'new': 'PAID'}}
            )
            return self._detail(bonus_record)
        except Exception:
            raise
