"""
Serializers for the employee self-service resignation flow.

The approval chain runs on the ERP signatory engine (task type
``employee_resignation``), so the detail serializer reads signatory state from
there the same way the attendance regularization serializers do.

The create serializer does not take ``employee`` from the payload. Pass the
requesting employee in the context instead:

    EmployeeResignationCreateSerializer(
        data=request.data,
        context={'request': request, 'employee': employee},
    )
"""

import logging
import os
from datetime import date
from decimal import Decimal

from rest_framework import serializers
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from ...models import CompanyResignationPolicySettings, CompanyTermination, EmployeeResignation
from ..employee_serializer.base_serializer import (
    EmployeeSummaryMixin,
    FileURLMixin,
    WriteValidationMixin,
    blank_to_none,
)

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils_employee_resignation/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = 'employee_resignation'

# A resignation in any of these states blocks the employee from opening another one.
OPEN_RESIGNATION_STATUSES = ('draft', 'pending', 'approved')

# A termination in any of these states blocks a resignation from being created or submitted.
BLOCKING_TERMINATION_STATUSES = ('draft','pending', 'approved')


def ensure_no_active_termination(employee):
    active_termination = CompanyTermination.objects.filter(
        employee=employee,
        status__in=BLOCKING_TERMINATION_STATUSES,
    ).first()
    if active_termination:
        raise serializers.ValidationError(
            _(f"Employee has a termination request in {active_termination.get_status_display()} status. Resignation request cannot be placed.")
        )

MAX_NOTICE_PERIOD_DAYS = 365
MAX_PAYMENT_IN_LIEU_AMOUNT = Decimal('99999999.99')

RESIGNATION_LETTER_EXTENSIONS = ('pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png')
RESIGNATION_LETTER_MAX_SIZE = 10 * 1024 * 1024  # 10MB


class EmployeeResignationListSerializer(EmployeeSummaryMixin,
                                        serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    resignation_reason_display = serializers.CharField(source='get_resignation_reason_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    notice_period_type_display = serializers.CharField(source='notice_period_type.notice_period_name', read_only=True, default=None)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeResignation
        fields = [
            'id',
            'employee_details',
            'resignation_reason',
            'resignation_reason_display',
            'status',
            'status_display',
            'submission_date',
            'notice_period_type',
            'notice_period_type_display',
            'last_working_day',
            'created_by_hr',
            'created_at',
            'can_edit',
            'can_delete',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_can_edit(self, obj):
        return obj.status == 'draft'

    def get_can_delete(self, obj):
        return obj.status == 'draft'


class EmployeeResignationDetailSerializer(EmployeeSummaryMixin,
                                          FileURLMixin,
                                          serializers.ModelSerializer):

    company_id = serializers.CharField(source='employee.employee_company.pk',read_only=True)
    employee_details = serializers.SerializerMethodField()
    resignation_reason_display = serializers.CharField(source='get_resignation_reason_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    notice_period_type_display = serializers.CharField(source='notice_period_type.notice_period_name', read_only=True, default=None)
    notice_period_policy_days = serializers.IntegerField(source='notice_period_type.notice_period_days', read_only=True, default=None)
    resignation_letter = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeResignation
        fields = [
            'id',
            'company_id',
            'employee_details',
            'resignation_reason',
            'resignation_reason_display',
            'reason_details',
            'status',
            'status_display',
            'submission_date',
            'notice_period_type',
            'notice_period_type_display',
            'notice_period_policy_days',
            'standard_notice_period_days',
            'actual_notice_period_days',
            'notice_period_start_date',
            'last_working_day',
            'payment_in_lieu_amount',
            'resignation_letter',
            'employee_comments',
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

    def get_resignation_letter(self, obj):
        return self.build_file_url(obj.resignation_letter)

    def get_can_edit(self, obj):
        return obj.status == 'draft'

    def get_can_cancel(self, obj):
        return obj.status == 'draft'

    def get_can_submit(self, obj):
        return obj.status == 'draft'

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
            if employee_id and obj.status == 'pending':
                include.append('can_action')
            bulk = fetch_signatory_bulk(
                SIGNATORY_TASK_TYPE, [obj.pk], employee_id,
                self.context.get('all_false', False), include=include,
            )
            memo[obj.pk] = None if bulk is None else bulk.get(str(obj.pk), {})
        return memo[obj.pk]

    def _is_current_employee_signatory_turn(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        employee_id = self._requesting_employee_id()
        if not employee_id:
            return False
        parts = self._erp_signatory_parts(obj)
        if parts is not None and 'can_action' in parts:
            return bool((parts.get('can_action') or {}).get('can_action'))
        try:
            result = ERPSignatoryClient().can_employee_action(SIGNATORY_TASK_TYPE, obj.pk, employee_id)
        except ERPSignatoryError as e:
            logger.warning("ERP can-employee-action failed for %s %s: %s", SIGNATORY_TASK_TYPE, obj.pk, e)
            return False
        except Exception:
            logger.exception("Unexpected error checking signatory turn for %s %s", SIGNATORY_TASK_TYPE, obj.pk)
            return False
        return bool(result.get('can_action'))

    def get_signatory_details(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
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


class EmployeeResignationWriteSerializer(WriteValidationMixin,
                                         serializers.ModelSerializer):
    """
    Shared validation for create/update. ``status``, ``submission_date``,
    ``standard_notice_period_days`` and ``last_working_day`` are server-owned:
    status moves through submit and the signatory handler, and the model copies
    the standard days from the chosen company resignation policy and computes
    the last working day on save.
    """

    notice_period_type = serializers.PrimaryKeyRelatedField(
        queryset=CompanyResignationPolicySettings.objects.select_related('company'),
    )

    class Meta:
        model = EmployeeResignation
        fields = [
            'id',
            'resignation_reason',
            'reason_details',
            'notice_period_type',
            'actual_notice_period_days',
            'notice_period_start_date',
            'payment_in_lieu_amount',
            'resignation_letter',
            'employee_comments',
        ]

    def validate_reason_details(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate_employee_comments(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate_notice_period_type(self, value):
        employee = self._resignation_employee()
        if employee is not None and value.company_id != employee.employee_company_id:
            raise serializers.ValidationError(
                _("Selected resignation policy does not belong to the employee's company.")
            )
        return value

    def _resignation_employee(self):
        if self.instance is not None:
            return self.instance.employee
        return self.context.get('employee')

    def validate_actual_notice_period_days(self, value):
        return self._validate_notice_days(value)

    @staticmethod
    def _validate_notice_days(value):
        if value is not None and value < 0:
            raise serializers.ValidationError(_("Notice period days cannot be negative."))
        if value is not None and value > MAX_NOTICE_PERIOD_DAYS:
            raise serializers.ValidationError(
                _(f"Notice period cannot exceed {MAX_NOTICE_PERIOD_DAYS} days.")
            )
        return value

    def validate_notice_period_start_date(self, value):
        # Leaving an already-saved start date untouched must not fail just because time passed.
        unchanged = self.instance is not None and value == self.instance.notice_period_start_date
        allow_previous_dates = self.context.get('allow_previous_dates',False)
        if not allow_previous_dates:
            if value and value < date.today() and not unchanged:
                raise serializers.ValidationError(_("Notice period start date cannot be in the past."))
        return value

    def validate_payment_in_lieu_amount(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError(_("Payment amount cannot be negative."))
        if value is not None and value > MAX_PAYMENT_IN_LIEU_AMOUNT:
            raise serializers.ValidationError(_("Payment amount is too large."))
        return value

    def validate_resignation_letter(self, value):
        if not value:
            return value
        extension = os.path.splitext(value.name)[1][1:].lower()
        if extension not in RESIGNATION_LETTER_EXTENSIONS:
            raise serializers.ValidationError(
                _(f"Invalid file type. Allowed: {', '.join(RESIGNATION_LETTER_EXTENSIONS)}.")
            )
        if value.size > RESIGNATION_LETTER_MAX_SIZE:
            raise serializers.ValidationError(_("Resignation letter cannot be larger than 10MB."))
        return value


class EmployeeResignationCreateSerializer(EmployeeResignationWriteSerializer):

    def validate(self, data):
        data = super().validate(data)
        employee = self._context_employee()
        open_resignation = EmployeeResignation.objects.filter(
            employee=employee,
            status__in=OPEN_RESIGNATION_STATUSES,
        ).first()
        if open_resignation:
            raise serializers.ValidationError(
                _(f"You already have a resignation request in {open_resignation.get_status_display()} status.")
            )
        ensure_no_active_termination(employee)
        return data

    def create(self, validated_data):
        validated_data['employee'] = self._context_employee()
        validated_data['status'] = 'draft'
        validated_data['submission_date'] = date.today()
        return super().create(validated_data)

    def _context_employee(self):
        employee = self.context.get('employee')
        if employee is None:
            raise serializers.ValidationError(_("Current user does not have an employee instance."))
        return employee


class EmployeeResignationUpdateSerializer(EmployeeResignationWriteSerializer):

    def validate(self, data):
        if self.instance is not None and self.instance.status != 'draft':
            raise serializers.ValidationError(
                _(f"Cannot update resignation request in {self.instance.status} status. "
                  f"Only draft requests can be updated.")
            )
        return super().validate(data)

    def update(self, instance, validated_data):
        old_letter = instance.resignation_letter
        old_letter_name = old_letter.name if old_letter else None
        storage = old_letter.storage

        instance = super().update(instance, validated_data)

        # Django never deletes a replaced/cleared file, so drop the old one ourselves,
        # but only once the row pointing away from it has actually committed.
        new_letter_name = instance.resignation_letter.name if instance.resignation_letter else None
        if old_letter_name and old_letter_name != new_letter_name:
            transaction.on_commit(lambda: self._delete_file(storage, old_letter_name))
        return instance

    @staticmethod
    def _delete_file(storage, name):
        try:
            storage.delete(name)
        except Exception:
            logger.exception("Failed to delete replaced resignation letter %s", name)
