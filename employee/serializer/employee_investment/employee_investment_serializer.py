"""
Serializers for the employee investment declaration flow.

The approval chain runs on the ERP signatory engine (task type
``employee_investment``), so the detail serializer reads signatory state from
there the same way the resignation serializers do.

The create serializer does not take ``employee`` from the payload. Pass the
employee the declaration is for in the context instead:

    EmployeeInvestmentCreateSerializer(
        data=request.data,
        context={'request': request, 'employee': employee},
    )
"""

import logging
import os
import re
from datetime import date
from decimal import Decimal

from rest_framework import serializers
from django.db import transaction
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeInvestments
from ..employee_serializer.base_serializer import (
    EmployeeSummaryMixin,
    FileURLMixin,
    WriteValidationMixin,
    blank_to_none,
)

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils_employee_investment/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = 'employee_investment'

MAX_INVESTMENT_AMOUNT = Decimal('99999999.99')

FISCAL_YEAR_REGEX = re.compile(r'^\d{4}$')

INVESTMENT_DOCUMENT_EXTENSIONS = ('pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png')
INVESTMENT_DOCUMENT_MAX_SIZE = 10 * 1024 * 1024  # 10MB


class EmployeeInvestmentListSerializer(EmployeeSummaryMixin,
                                       serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    investment_type_display = serializers.CharField(source='get_investment_type_display', read_only=True)
    declaration_status_display = serializers.CharField(source='get_declaration_status_display', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeInvestments
        fields = [
            'id',
            'employee_details',
            'fiscal_year',
            'investment_type',
            'investment_type_display',
            'investment_amount',
            'investment_date',
            'maturity_date',
            'declaration_status',
            'declaration_status_display',
            'declaration_date',
            'created_by_hr',
            'can_edit',
            'can_cancel',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_can_edit(self, obj):
        return obj.declaration_status == 'Draft'

    def get_can_cancel(self, obj):
        return obj.declaration_status == 'Draft'


class EmployeeInvestmentDetailSerializer(EmployeeSummaryMixin,
                                         FileURLMixin,
                                         serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    investment_type_display = serializers.CharField(source='get_investment_type_display', read_only=True)
    declaration_status_display = serializers.CharField(source='get_declaration_status_display', read_only=True)
    investment_document = serializers.SerializerMethodField()
    days_to_maturity = serializers.SerializerMethodField()
    is_matured = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeInvestments
        fields = [
            'id',
            'employee_details',
            'fiscal_year',
            'investment_type',
            'investment_type_display',
            'investment_amount',
            'investment_description',
            'investment_date',
            'maturity_date',
            'days_to_maturity',
            'is_matured',
            'investment_document',
            'declaration_status',
            'declaration_status_display',
            'declaration_date',
            'created_by_hr',
            'signatory_details',
            'signatory_history',
            'can_edit',
            'can_cancel',
            'can_submit',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_investment_document(self, obj):
        return self.build_file_url(obj.investment_document)

    def get_days_to_maturity(self, obj):
        if not obj.maturity_date:
            return None
        return (obj.maturity_date - date.today()).days

    def get_is_matured(self, obj):
        if not obj.maturity_date:
            return None
        return obj.maturity_date <= date.today()

    def get_can_edit(self, obj):
        return obj.declaration_status == 'Draft'

    def get_can_cancel(self, obj):
        return obj.declaration_status == 'Draft'

    def get_can_submit(self, obj):
        return obj.declaration_status == 'Draft'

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
            if employee_id and obj.declaration_status == 'Pending':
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


class EmployeeInvestmentWriteSerializer(WriteValidationMixin,
                                        serializers.ModelSerializer):
    """
    Shared validation for create/update. ``employee``, ``declaration_status``,
    ``declaration_date`` and ``created_by_hr`` are server-owned: status moves
    through submit and the signatory handler, and HR management passes
    ``created_by_hr`` to ``save()``.
    """

    class Meta:
        model = EmployeeInvestments
        fields = [
            'id',
            'fiscal_year',
            'investment_type',
            'investment_amount',
            'investment_description',
            'investment_date',
            'maturity_date',
            'investment_document',
        ]

    def validate_fiscal_year(self, value):
        value = value.strip()
        if not FISCAL_YEAR_REGEX.match(value):
            raise serializers.ValidationError(_("Fiscal year must be a four digit year, e.g. 2025."))
        return value

    def validate_investment_description(self, value):
        value = blank_to_none(value)
        return value.strip() if isinstance(value, str) else value

    def validate_investment_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError(_("Investment amount must be greater than 0."))
        if value > MAX_INVESTMENT_AMOUNT:
            raise serializers.ValidationError(_("Investment amount is too large."))
        return value

    def validate_investment_date(self, value):
        self.reject_future_date(value, 'investment_date', 'Investment date')
        return value

    def validate_investment_document(self, value):
        if not value:
            return value
        extension = os.path.splitext(value.name)[1][1:].lower()
        if extension not in INVESTMENT_DOCUMENT_EXTENSIONS:
            raise serializers.ValidationError(
                _(f"Invalid file type. Allowed: {', '.join(INVESTMENT_DOCUMENT_EXTENSIONS)}.")
            )
        if value.size > INVESTMENT_DOCUMENT_MAX_SIZE:
            raise serializers.ValidationError(_("Investment document cannot be larger than 10MB."))
        return value

    def validate(self, data):
        data = super().validate(data)
        fiscal_year = self.resolve(data, 'fiscal_year')
        investment_type = self.resolve(data, 'investment_type')
        investment_amount = self.resolve(data, 'investment_amount')
        investment_date = self.resolve(data, 'investment_date')
        maturity_date = self.resolve(data, 'maturity_date')

        if investment_date and maturity_date and maturity_date <= investment_date:
            raise serializers.ValidationError({
                'maturity_date': [_("Maturity date must be after investment date.")]
            })

        # A fiscal year starting in YYYY runs into YYYY+1, so the investment must fall in either.
        if fiscal_year and investment_date:
            start_year = int(fiscal_year)
            if not (start_year <= investment_date.year <= start_year + 1):
                raise serializers.ValidationError({
                    'fiscal_year': [_("Fiscal year should match the investment date year.")]
                })

        employee = self._investment_employee()
        if employee is not None and investment_type and investment_amount and investment_date:
            duplicates = EmployeeInvestments.objects.filter(
                employee=employee,
                investment_type=investment_type,
                investment_amount=investment_amount,
                investment_date=investment_date,
            ).exclude(declaration_status__in=('Rejected', 'Cancelled'))
            if self.instance is not None:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                raise serializers.ValidationError(
                    _("An investment with the same type, amount and date already exists for this employee.")
                )
        return data

    def _investment_employee(self):
        if self.instance is not None:
            return self.instance.employee
        return self.context.get('employee')


class EmployeeInvestmentCreateSerializer(EmployeeInvestmentWriteSerializer):

    def validate(self, data):
        self._context_employee()
        return super().validate(data)

    def create(self, validated_data):
        validated_data['employee'] = self._context_employee()
        validated_data['declaration_status'] = 'Draft'
        return super().create(validated_data)

    def _context_employee(self):
        employee = self.context.get('employee')
        if employee is None:
            raise serializers.ValidationError(_("Current user does not have an employee instance."))
        return employee


class EmployeeInvestmentUpdateSerializer(EmployeeInvestmentWriteSerializer):

    def validate(self, data):
        if self.instance is not None and self.instance.declaration_status != 'Draft':
            raise serializers.ValidationError(
                _(f"Cannot update investment declaration in {self.instance.declaration_status} status. "
                  f"Only draft declarations can be updated.")
            )
        return super().validate(data)

    def update(self, instance, validated_data):
        old_document = instance.investment_document
        old_document_name = old_document.name if old_document else None
        storage = old_document.storage

        instance = super().update(instance, validated_data)

        # Django never deletes a replaced/cleared file, so drop the old one ourselves,
        # but only once the row pointing away from it has actually committed.
        new_document_name = instance.investment_document.name if instance.investment_document else None
        if old_document_name and old_document_name != new_document_name:
            transaction.on_commit(lambda: self._delete_file(storage, old_document_name))
        return instance

    @staticmethod
    def _delete_file(storage, name):
        try:
            storage.delete(name)
        except Exception:
            logger.exception("Failed to delete replaced investment document %s", name)
