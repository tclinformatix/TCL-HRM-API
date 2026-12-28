"""Small helpers shared by the salary appraisal serializers."""

import logging
import os
from types import SimpleNamespace

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers

from service_payroll.models import EmployeeSalaryStructure
from utils.storage_helpers import delete_field_file

logger = logging.getLogger(__name__)


def current_salary_assignment(employee):
    """The employee's salary structure assignment in force today, or None."""
    today = timezone.now().date()
    return EmployeeSalaryStructure.objects.select_related('salary_structure').filter(
        employee=employee,
        is_active=True,
    ).filter(
        Q(effective_from__isnull=True) | Q(effective_from__lte=today)
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=today)
    ).first() or EmployeeSalaryStructure.objects.select_related('salary_structure').filter(
        employee=employee, is_active=True,
    ).first()


def company_details(company):
    if not company:
        return None
    return {'id': company.id, 'name': company.name}


def designation_details(designation):
    if not designation:
        return None
    return {'id': designation.id, 'title': designation.title}


def named_details(obj):
    """Locations and departments: both carry ``name``."""
    if not obj:
        return None
    return {'id': obj.id, 'name': obj.name}


def salary_structure_details(salary_structure):
    if not salary_structure:
        return None
    return {'id': salary_structure.id, 'structure_name': salary_structure.structure_name}


FINAL_FIELD_LABELS = {
    'final_designation': 'designation',
    'final_salary_structure': 'salary structure',
    'final_working_location': 'working location',
    'final_department': 'department',
}


def validate_final_fields_company(data, company_id):
    """Every final designation/structure/location/department must belong to the employee's company."""
    errors = {}
    for field, label in FINAL_FIELD_LABELS.items():
        value = data.get(field)
        if value is not None and company_id is not None and value.company_id != company_id:
            errors[field] = f"Selected {label} does not belong to the employee's company."
    if errors:
        raise serializers.ValidationError(errors)


DOCUMENT_EXTENSIONS = ('pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png')
DOCUMENT_MAX_SIZE = 10 * 1024 * 1024


def validate_supporting_document(value):
    if not value:
        return None
    extension = os.path.splitext(value.name)[1][1:].lower()
    if extension not in DOCUMENT_EXTENSIONS:
        raise serializers.ValidationError(f"Invalid file type. Allowed: {', '.join(DOCUMENT_EXTENSIONS)}.")
    if value.size > DOCUMENT_MAX_SIZE:
        raise serializers.ValidationError("Document cannot be larger than 10MB.")
    return value


def stored_document_name(obj):
    """What the audit log keeps: on object storage the URL is signed and differs on every read."""
    return obj.document.name if obj.document else None


def delete_document_on_commit(name, storage):
    """Django never deletes a replaced file; drop it once no committed row points to it."""
    if name:
        transaction.on_commit(lambda: delete_field_file(SimpleNamespace(name=name, storage=storage)))


class SignatoryReadMixin:
    """
    ``signatory_details`` / ``signatory_history`` read from the ERP signatory engine.
    The serializer sets ``signatory_task_type``. Nothing is asked of ERP for a record that
    was never submitted.
    """

    signatory_task_type = None

    def signatory_status(self, obj):
        return obj.status

    def _requesting_employee_id(self):
        request = self.context.get('request')
        return request.user.username if request and request.user.is_authenticated else None

    def _erp_signatory_parts(self, obj):
        """
        This record's signatory details and history in one ERP call instead of two.
        None if the bulk read failed, in which case each field makes its own call.
        """
        memo = getattr(self, '_erp_signatory_memo', None)
        if memo is None:
            memo = self._erp_signatory_memo = {}
        if obj.pk not in memo:
            from signatory_bridge.client import fetch_signatory_bulk
            bulk = fetch_signatory_bulk(
                self.signatory_task_type, [obj.pk], self._requesting_employee_id(),
                self.context.get('all_false', False), include=['details', 'history'],
            )
            memo[obj.pk] = None if bulk is None else bulk.get(str(obj.pk), {})
        return memo[obj.pk]

    def get_signatory_details(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        if self.signatory_status(obj) in (None, 'draft'):
            return None
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get('details')
        try:
            return ERPSignatoryClient().get_signatory_details(
                self.signatory_task_type, obj.pk, self._requesting_employee_id(),
                self.context.get('all_false', False),
            )
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-details failed for %s %s: %s", self.signatory_task_type, obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-details for %s %s", self.signatory_task_type, obj.pk)
            return None

    def get_signatory_history(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        if self.signatory_status(obj) in (None, 'draft'):
            return None
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get('history')
        try:
            return ERPSignatoryClient().get_signatory_history(self.signatory_task_type, obj.pk)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-history failed for %s %s: %s", self.signatory_task_type, obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-history for %s %s", self.signatory_task_type, obj.pk)
            return None
