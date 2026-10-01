"""
Serializers for earned-leave encashment.

The approval chain runs on the ERP signatory engine (task type ``leave_encashment``), so the
detail serializer reads signatory state from there the same way the resignation serializers do.

The create serializer does not take ``employee`` from the payload. Pass the employee the request
is for in the context instead:

    LeaveEncashmentCreateSerializer(
        data=request.data,
        context={'request': request, 'employee': employee},
    )
"""

import logging

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from employee.serializer.employee_serializer.base_serializer import EmployeeSummaryMixin, blank_to_none
from ..models import EncashmentRequest
from ..utils.utils_encashment.utils_encashment_calculations import validate_requested_days

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils/utils_encashment/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = 'leave_encashment'


class LeaveEncashmentListSerializer(EmployeeSummaryMixin,
                                    serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = EncashmentRequest
        fields = [
            'id',
            'employee_details',
            'number_of_days_requested',
            'total_amount_encashed',
            'status',
            'status_display',
            'created_by_hr',
            'created_at',
            'can_edit',
            'can_cancel',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_can_edit(self, obj):
        return obj.status == 'Draft'

    def get_can_cancel(self, obj):
        return obj.status == 'Draft'


class LeaveEncashmentDetailSerializer(EmployeeSummaryMixin,
                                      serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = EncashmentRequest
        fields = [
            'id',
            'employee_details',
            'number_of_days_requested',
            'total_amount_encashed',
            'employee_comments',
            'status',
            'status_display',
            'created_by_hr',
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

    def get_can_edit(self, obj):
        return obj.status == 'Draft'

    def get_can_cancel(self, obj):
        return obj.status == 'Draft'

    def get_can_submit(self, obj):
        return obj.status == 'Draft'

    def _requesting_employee_id(self):
        request = self.context.get('request')
        return request.user.username if request and request.user.is_authenticated else None

    def _erp_signatory_parts(self, obj):
        """
        This record's signatory details and history in one ERP call instead of two. None if
        the bulk read failed, in which case each field makes its own call.
        """
        memo = getattr(self, '_erp_signatory_memo', None)
        if memo is None:
            memo = self._erp_signatory_memo = {}
        if obj.pk not in memo:
            from signatory_bridge.client import fetch_signatory_bulk
            bulk = fetch_signatory_bulk(
                SIGNATORY_TASK_TYPE, [obj.pk], self._requesting_employee_id(),
                self.context.get('all_false', False), include=['details', 'history'],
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


class LeaveEncashmentWriteSerializer(serializers.ModelSerializer):
    """
    Shared validation for create/update. ``status``, ``total_amount_encashed`` and
    ``created_by_hr`` are server-owned: status moves through submit and the signatory
    handler, and the amount is priced on approval.
    """

    class Meta:
        model = EncashmentRequest
        fields = [
            'id',
            'number_of_days_requested',
            'employee_comments',
        ]

    def validate_employee_comments(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def _encashment_employee(self):
        if self.instance is not None:
            return self.instance.employee
        employee = self.context.get('employee')
        if employee is None:
            raise serializers.ValidationError(_("Current user does not have an employee instance."))
        return employee

    def validate(self, data):
        data = super().validate(data)
        number_of_days = data.get('number_of_days_requested')
        if number_of_days is None and self.instance is not None:
            number_of_days = self.instance.number_of_days_requested
        errors = validate_requested_days(
            self._encashment_employee(),
            number_of_days,
            exclude_pk=self.instance.pk if self.instance is not None else None,
        )
        if errors:
            raise serializers.ValidationError(errors)
        return data


class LeaveEncashmentCreateSerializer(LeaveEncashmentWriteSerializer):

    def create(self, validated_data):
        validated_data['employee'] = self._encashment_employee()
        validated_data['status'] = 'Draft'
        return super().create(validated_data)


class LeaveEncashmentUpdateSerializer(LeaveEncashmentWriteSerializer):

    def validate(self, data):
        if self.instance is not None and self.instance.status != 'Draft':
            raise serializers.ValidationError(
                _(f"Cannot update encashment request in {self.instance.status} status. "
                  f"Only draft requests can be updated.")
            )
        return super().validate(data)
