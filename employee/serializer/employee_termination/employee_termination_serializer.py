"""
Serializers for the HR-managed employee termination flow.

Terminations are only filed by HR through termination management; there is no
employee self-service side. The approval chain runs on the ERP signatory
engine (task type ``employee_termination``), so the detail serializer reads
signatory state from there the same way the resignation serializers do.

The create serializer does not take ``employee`` from the payload. Pass the
employee being terminated in the context instead:

    EmployeeTerminationCreateSerializer(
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
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from ...models import CompanyTermination, CompanyTerminationPolicySettings, EmployeeResignation
from ..employee_serializer.base_serializer import (
    EmployeeSummaryMixin,
    FileURLMixin,
    WriteValidationMixin,
    blank_to_none,
)

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils_employee_termination/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = 'employee_termination'

# A termination in any of these states blocks HR from opening another one for the same employee.
OPEN_TERMINATION_STATUSES = ('draft', 'pending', 'approved')

# A resignation in any of these states blocks a termination from being created or submitted.
BLOCKING_RESIGNATION_STATUSES = ('draft','pending', 'approved')


def ensure_no_active_resignation(employee):
    active_resignation = EmployeeResignation.objects.filter(
        employee=employee,
        status__in=BLOCKING_RESIGNATION_STATUSES,
    ).first()
    if active_resignation:
        raise serializers.ValidationError(
            _(f"Employee has a resignation request in {active_resignation.get_status_display()} status. Termination request cannot be placed.")
        )

# Termination types that need a settlement and the employee's agreement.
MUTUAL_AGREEMENT_TYPES = ('mutual_agreement', 'early_retirement', 'voluntary_redundancy')

MAX_NOTICE_PERIOD_DAYS = 365
MAX_AMOUNT = Decimal('99999999.99')

TERMINATION_DOCUMENT_EXTENSIONS = ('pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png')
TERMINATION_DOCUMENT_MAX_SIZE = 10 * 1024 * 1024  # 10MB


class EmployeeTerminationListSerializer(EmployeeSummaryMixin,
                                        serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    termination_type_display = serializers.CharField(source='get_termination_type_display', read_only=True)
    termination_reason_display = serializers.CharField(source='get_termination_reason_display', read_only=True)
    initiated_by_display = serializers.CharField(source='get_initiated_by_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    notice_period_type_display = serializers.CharField(source='notice_period_type.notice_period_name', read_only=True, default=None)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = CompanyTermination
        fields = [
            'id',
            'employee_details',
            'termination_type',
            'termination_type_display',
            'termination_reason',
            'termination_reason_display',
            'initiated_by',
            'initiated_by_display',
            'status',
            'status_display',
            'initiation_date',
            'notice_period_type',
            'notice_period_type_display',
            'last_working_day',
            'effective_date',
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


class EmployeeTerminationDetailSerializer(EmployeeSummaryMixin,
                                          FileURLMixin,
                                          serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    termination_type_display = serializers.CharField(source='get_termination_type_display', read_only=True)
    termination_reason_display = serializers.CharField(source='get_termination_reason_display', read_only=True)
    initiated_by_display = serializers.CharField(source='get_initiated_by_display', read_only=True)
    initiated_by_user = serializers.CharField(source='initiated_by_user.username', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    notice_period_type_display = serializers.CharField(source='notice_period_type.notice_period_name', read_only=True, default=None)
    notice_period_policy_days = serializers.IntegerField(source='notice_period_type.notice_period_days', read_only=True, default=None)
    termination_letter = serializers.SerializerMethodField()
    supporting_documents = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = CompanyTermination
        fields = [
            'id',
            'employee_details',
            'termination_type',
            'termination_type_display',
            'termination_reason',
            'termination_reason_display',
            'reason_details',
            'initiated_by',
            'initiated_by_display',
            'initiated_by_user',
            'status',
            'status_display',
            'initiation_date',
            'notice_period_type',
            'notice_period_type_display',
            'notice_period_policy_days',
            'standard_notice_period_days',
            'actual_notice_period_days',
            'notice_period_start_date',
            'last_working_day',
            'effective_date',
            'payment_in_lieu_amount',
            'termination_letter',
            'supporting_documents',
            'settlement_amount',
            'employee_agreement',
            'employee_agreement_date',
            'employee_comments',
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

    def get_termination_letter(self, obj):
        return self.build_file_url(obj.termination_letter)

    def get_supporting_documents(self, obj):
        return self.build_file_url(obj.supporting_documents)

    def get_can_edit(self, obj):
        return obj.status == 'draft'

    def get_can_cancel(self, obj):
        return obj.status in ('draft', 'pending')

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


class EmployeeTerminationWriteSerializer(WriteValidationMixin,
                                         serializers.ModelSerializer):
    """
    Shared validation for create/update. ``status``, ``initiation_date``,
    ``initiated_by_user``, ``standard_notice_period_days``, ``last_working_day``,
    ``effective_date`` and ``employee_agreement_date`` are server-owned: status
    moves through submit and the signatory handler, the model copies the standard
    days from the chosen company termination policy and computes the dates on
    save, and the agreement date is stamped when the agreement is recorded.
    """

    notice_period_type = serializers.PrimaryKeyRelatedField(
        queryset=CompanyTerminationPolicySettings.objects.select_related('company'),
    )

    class Meta:
        model = CompanyTermination
        fields = [
            'id',
            'termination_type',
            'termination_reason',
            'reason_details',
            'initiated_by',
            'notice_period_type',
            'actual_notice_period_days',
            'notice_period_start_date',
            'payment_in_lieu_amount',
            'termination_letter',
            'supporting_documents',
            'settlement_amount',
            'employee_agreement',
            'employee_comments',
        ]

    def validate_reason_details(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate_employee_comments(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate_notice_period_type(self, value):
        employee = self._termination_employee()
        if employee is not None and value.company_id != employee.employee_company_id:
            raise serializers.ValidationError(
                _("Selected termination policy does not belong to the employee's company.")
            )
        return value

    def _termination_employee(self):
        if self.instance is not None:
            return self.instance.employee
        return self.context.get('employee')

    def validate_actual_notice_period_days(self, value):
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
        allow_previous_dates = self.context.get('allow_previous_dates', False)
        if not allow_previous_dates:
            if value and value < date.today() and not unchanged:
                raise serializers.ValidationError(_("Notice period start date cannot be in the past."))
        return value

    def validate_payment_in_lieu_amount(self, value):
        return self._validate_amount(value, _("Payment amount"))

    def validate_settlement_amount(self, value):
        return self._validate_amount(value, _("Settlement amount"))

    @staticmethod
    def _validate_amount(value, label):
        if value is not None and value < 0:
            raise serializers.ValidationError(_(f"{label} cannot be negative."))
        if value is not None and value > MAX_AMOUNT:
            raise serializers.ValidationError(_(f"{label} is too large."))
        return value

    def validate_termination_letter(self, value):
        return self._validate_document(value, _("Termination letter"))

    def validate_supporting_documents(self, value):
        return self._validate_document(value, _("Supporting document"))

    @staticmethod
    def _validate_document(value, label):
        if not value:
            return value
        extension = os.path.splitext(value.name)[1][1:].lower()
        if extension not in TERMINATION_DOCUMENT_EXTENSIONS:
            raise serializers.ValidationError(
                _(f"Invalid file type. Allowed: {', '.join(TERMINATION_DOCUMENT_EXTENSIONS)}.")
            )
        if value.size > TERMINATION_DOCUMENT_MAX_SIZE:
            raise serializers.ValidationError(_(f"{label} cannot be larger than 10MB."))
        return value

    def validate(self, data):
        self._validate_mutual_agreement(data)
        self._stamp_employee_agreement(data)
        return data

    def _validate_mutual_agreement(self, data):
        if self.resolve(data, 'termination_type') not in MUTUAL_AGREEMENT_TYPES:
            return
        errors = {}
        if self.resolve(data, 'settlement_amount') is None:
            errors['settlement_amount'] = [_("Settlement amount is required for mutual agreement types.")]
        if not self.resolve(data, 'employee_agreement'):
            errors['employee_agreement'] = [_("Employee agreement is required for mutual agreement types.")]
        if errors:
            raise serializers.ValidationError(errors)

    def _stamp_employee_agreement(self, data):
        if 'employee_agreement' not in data:
            return
        already_agreed = self.instance is not None and self.instance.employee_agreement
        if data['employee_agreement'] and not already_agreed:
            data['employee_agreement_date'] = timezone.now()
        elif not data['employee_agreement']:
            data['employee_agreement_date'] = None


class EmployeeTerminationCreateSerializer(EmployeeTerminationWriteSerializer):

    def validate(self, data):
        data = super().validate(data)
        employee = self._context_employee()
        open_termination = CompanyTermination.objects.filter(
            employee=employee,
            status__in=OPEN_TERMINATION_STATUSES,
        ).first()
        if open_termination:
            raise serializers.ValidationError(
                _(f"Employee already has a termination request in {open_termination.get_status_display()} status.")
            )
        ensure_no_active_resignation(employee)
        return data

    def create(self, validated_data):
        request = self.context.get('request')
        validated_data['employee'] = self._context_employee()
        validated_data['initiated_by_user'] = request.user if request and request.user.is_authenticated else None
        validated_data['status'] = 'draft'
        validated_data['initiation_date'] = date.today()
        return super().create(validated_data)

    def _context_employee(self):
        employee = self.context.get('employee')
        if employee is None:
            raise serializers.ValidationError(_("Employee is required."))
        return employee


class EmployeeTerminationUpdateSerializer(EmployeeTerminationWriteSerializer):

    FILE_FIELDS = ('termination_letter', 'supporting_documents')

    def validate(self, data):
        if self.instance is not None and self.instance.status != 'draft':
            raise serializers.ValidationError(
                _(f"Cannot update termination request in {self.instance.status} status. "
                  f"Only draft requests can be updated.")
            )
        return super().validate(data)

    def update(self, instance, validated_data):
        old_files = {}
        for field in self.FILE_FIELDS:
            file = getattr(instance, field)
            old_files[field] = (file.name if file else None, file.storage)

        instance = super().update(instance, validated_data)

        # Django never deletes a replaced/cleared file, so drop the old one ourselves,
        # but only once the row pointing away from it has actually committed.
        for field, (old_name, storage) in old_files.items():
            new_file = getattr(instance, field)
            new_name = new_file.name if new_file else None
            if old_name and old_name != new_name:
                transaction.on_commit(lambda storage=storage, name=old_name: self._delete_file(storage, name))
        return instance

    @staticmethod
    def _delete_file(storage, name):
        try:
            storage.delete(name)
        except Exception:
            logger.exception("Failed to delete replaced termination document %s", name)
