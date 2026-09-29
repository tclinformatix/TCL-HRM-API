"""
Serializers for the employee working location transfer flow.

The approval chain runs on the ERP signatory engine (task type
``employee_working_location_transfer``), so the detail serializer reads
signatory state from there the same way the resignation serializers do.

The create serializer does not take ``employee`` or ``initiated_by`` from the
payload. Pass both in the context instead:

    EmployeeWorkingLocationTransferRequestCreateSerializer(
        data=request.data,
        context={'request': request, 'employee': employee, 'initiated_by': initiator},
    )
"""

import logging
from datetime import date

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from business_company.models import CompanyLocation
from ...models import EmployeeWorkingLocationTransferRequest
from ..employee_serializer.base_serializer import (
    EmployeeSummaryMixin,
    WriteValidationMixin,
)

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils_employee_working_location_transfer/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = 'employee_working_location_transfer'

# A transfer in any of these states blocks the employee from opening another one.
# An approved transfer stops blocking once it has been applied.
OPEN_TRANSFER_STATUSES = ('Draft', 'Pending')

MAX_REASON_LENGTH = 2000


def _location_summary(location):
    if not location:
        return None
    return {
        'id': location.id,
        'name': location.name,
        'location_code': getattr(location, 'location_code', None),
    }


class EmployeeWorkingLocationTransferRequestListSerializer(EmployeeSummaryMixin,
                                                          serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    initiated_by_details = serializers.SerializerMethodField()
    current_location_details = serializers.SerializerMethodField()
    transferred_location_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeWorkingLocationTransferRequest
        fields = [
            'id',
            'employee_details',
            'initiated_by_details',
            'current_location_details',
            'transferred_location_details',
            'transfer_date',
            'status',
            'status_display',
            'transfer_applied',
            'created_at',
            'can_edit',
            'can_delete',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_initiated_by_details(self, obj):
        return self.employee_summary(obj.initiated_by)

    def get_current_location_details(self, obj):
        return _location_summary(obj.current_location)

    def get_transferred_location_details(self, obj):
        return _location_summary(obj.transferred_location)

    def get_can_edit(self, obj):
        return obj.status == 'Draft'

    def get_can_delete(self, obj):
        return obj.status == 'Draft'


class EmployeeWorkingLocationTransferRequestDetailSerializer(EmployeeSummaryMixin,
                                                            serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    initiated_by_details = serializers.SerializerMethodField()
    current_location_details = serializers.SerializerMethodField()
    transferred_location_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeWorkingLocationTransferRequest
        fields = [
            'id',
            'employee_details',
            'initiated_by_details',
            'current_location',
            'current_location_details',
            'transferred_location',
            'transferred_location_details',
            'reason',
            'transfer_date',
            'status',
            'status_display',
            'transfer_applied',
            'created_at',
            'updated_at',
            'signatory_details',
            'signatory_history',
            'can_edit',
            'can_cancel',
            'can_submit',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_initiated_by_details(self, obj):
        return self.employee_summary(obj.initiated_by)

    def get_current_location_details(self, obj):
        return _location_summary(obj.current_location)

    def get_transferred_location_details(self, obj):
        return _location_summary(obj.transferred_location)

    def get_can_edit(self, obj):
        return obj.status == 'Draft'

    def get_can_cancel(self, obj):
        return obj.status in self.context.get('cancellable_statuses', ('Draft',))

    def get_can_submit(self, obj):
        return obj.status == 'Draft'

    def _requesting_employee_id(self):
        request = self.context.get('request')
        return request.user.username if request and request.user.is_authenticated else None

    def _erp_signatory_parts(self, obj):
        """
        This record's signatory details, history and (for a pending request) the
        caller's turn, in one ERP call instead of three. None if the bulk read failed,
        in which case each field makes its own call.
        """
        memo = getattr(self, '_erp_signatory_memo', None)
        if memo is None:
            memo = self._erp_signatory_memo = {}
        if obj.pk not in memo:
            from signatory_bridge.client import fetch_signatory_bulk
            employee_id = self._requesting_employee_id()
            include = ['details', 'history']
            if employee_id and obj.status == 'Pending':
                include.append('can_action')
            bulk = fetch_signatory_bulk(
                SIGNATORY_TASK_TYPE, [obj.pk], employee_id,
                self.context.get('all_false', False), include=include,
            )
            memo[obj.pk] = None if bulk is None else bulk.get(str(obj.pk), {})
        return memo[obj.pk]

    def get_signatory_details(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        if obj.status == 'Draft':
            return None
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get('details')
        try:
            return ERPSignatoryClient().get_signatory_details(
                SIGNATORY_TASK_TYPE, obj.pk, self._requesting_employee_id(),
                self.context.get('all_false', False),
            )
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-details failed for %s %s: %s", SIGNATORY_TASK_TYPE, obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-details for %s %s", SIGNATORY_TASK_TYPE, obj.pk)
            return None

    def get_signatory_history(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        if obj.status == 'Draft':
            return None
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get('history')
        try:
            return ERPSignatoryClient().get_signatory_history(SIGNATORY_TASK_TYPE, obj.pk)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-history failed for %s %s: %s", SIGNATORY_TASK_TYPE, obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-history for %s %s", SIGNATORY_TASK_TYPE, obj.pk)
            return None


class EmployeeWorkingLocationTransferRequestWriteSerializer(WriteValidationMixin,
                                                           serializers.ModelSerializer):
    """
    Shared validation for create/update. ``employee``, ``initiated_by``,
    ``current_location``, ``status`` and ``transfer_applied`` are server-owned:
    the current location is always the employee's own working location, and
    status moves through submit and the signatory handler.
    """

    transferred_location = serializers.PrimaryKeyRelatedField(
        queryset=CompanyLocation.objects.select_related('company'),
    )

    class Meta:
        model = EmployeeWorkingLocationTransferRequest
        fields = [
            'id',
            'transferred_location',
            'reason',
            'transfer_date',
        ]

    def _transfer_employee(self):
        if self.instance is not None:
            return self.instance.employee
        return self.context.get('employee')

    def validate_reason(self, value):
        value = (value or '').strip()
        if not value:
            raise serializers.ValidationError(_("Reason is required."))
        if len(value) > MAX_REASON_LENGTH:
            raise serializers.ValidationError(_(f"Reason cannot exceed {MAX_REASON_LENGTH} characters."))
        return value

    def validate_transferred_location(self, value):
        employee = self._transfer_employee()
        if employee is None:
            return value
        if value.company_id != employee.employee_company_id:
            raise serializers.ValidationError(
                _("Transferred location does not belong to the employee's company.")
            )
        if value.pk == employee.employee_working_location_id:
            raise serializers.ValidationError(
                _("Employee is already working at the selected location.")
            )
        return value

    def validate_transfer_date(self, value):
        # Leaving an already-saved date untouched must not fail just because time passed.
        unchanged = self.instance is not None and value == self.instance.transfer_date
        allow_previous_dates = self.context.get('allow_previous_dates', False)
        if not allow_previous_dates and value and value < date.today() and not unchanged:
            raise serializers.ValidationError(_("Transfer date cannot be in the past."))
        return value


class EmployeeWorkingLocationTransferRequestCreateSerializer(EmployeeWorkingLocationTransferRequestWriteSerializer):

    def validate(self, data):
        data = super().validate(data)
        employee = self._context_employee()
        if not employee.employee_working_location_id:
            raise serializers.ValidationError(_("Employee does not have a current working location."))
        open_transfer = EmployeeWorkingLocationTransferRequest.objects.filter(
            employee=employee,
            status__in=OPEN_TRANSFER_STATUSES,
        ).first()
        if open_transfer:
            raise serializers.ValidationError(
                _(f"A working location transfer request already exists in {open_transfer.get_status_display()} status.")
            )
        return data

    def create(self, validated_data):
        employee = self._context_employee()
        initiated_by = self.context.get('initiated_by')
        if initiated_by is None:
            raise serializers.ValidationError(_("Current user does not have an employee instance."))
        validated_data['employee'] = employee
        validated_data['initiated_by'] = initiated_by
        validated_data['current_location_id'] = employee.employee_working_location_id
        validated_data['status'] = 'Draft'
        return super().create(validated_data)

    def _context_employee(self):
        employee = self.context.get('employee')
        if employee is None:
            raise serializers.ValidationError(_("Current user does not have an employee instance."))
        return employee


class EmployeeWorkingLocationTransferRequestUpdateSerializer(EmployeeWorkingLocationTransferRequestWriteSerializer):

    def validate(self, data):
        if self.instance is not None and self.instance.status != 'Draft':
            raise serializers.ValidationError(
                _(f"Cannot update working location transfer request in {self.instance.status} status. "
                  f"Only draft requests can be updated.")
            )
        return super().validate(data)

    def update(self, instance, validated_data):
        # The employee may have moved since the draft was written.
        validated_data['current_location_id'] = instance.employee.employee_working_location_id
        return super().update(instance, validated_data)
