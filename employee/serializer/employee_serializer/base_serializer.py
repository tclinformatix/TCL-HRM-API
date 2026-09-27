"""
Shared helpers for the employee serializer package.

Every employee sub-module exposes four serializers built on top of these
helpers:

    * ``...ListSerializer``   -> minimum fields required to render a list/grid
    * ``...DetailSerializer`` -> everything, with absolute URLs for files
    * ``...CreateSerializer`` -> write + validation
    * ``...UpdateSerializer`` -> write + validation (partial friendly)
"""

import re
from datetime import date

from rest_framework import serializers
from django.utils.translation import gettext_lazy as _

from ...models import EmployeeBasicInformation


PHONE_NUMBER_REGEX = re.compile(r'^\+?[0-9]{6,20}$')


def normalize_contact_number(value):
    """Strip the cosmetic characters people paste in with phone numbers."""
    if value in (None, ''):
        return value
    return re.sub(r'[\s\-()]', '', str(value))


def validate_contact_number(value, field_name):
    """Return the normalized number or raise a field level validation error."""
    normalized = normalize_contact_number(value)
    if normalized and not PHONE_NUMBER_REGEX.match(normalized):
        raise serializers.ValidationError({
            field_name: [_("Enter a valid contact number (6-20 digits, an optional leading '+').")]
        })
    return normalized


def blank_to_none(value):
    """Treat an empty/whitespace-only string as a cleared value."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


class FileURLMixin:
    """
    Builds absolute URLs for ``FileField``/``ImageField`` values.

    Falls back to the plain storage URL when the serializer was instantiated
    without a ``request`` in its context (management commands, tests, celery).
    """

    def build_file_url(self, file_field):
        if not file_field:
            return None
        try:
            url = file_field.url
        except ValueError:
            return None
        request = self.context.get('request')
        return request.build_absolute_uri(url) if request else url

    def file_url_of(self, obj, field_name):
        return self.build_file_url(getattr(obj, field_name, None))


class EmployeeSummaryMixin:
    """Adds the small employee blob that every detail response carries."""

    def employee_summary(self, employee):
        if not employee:
            return None
        return {
            'employee_id': employee.employee_id,
            'employee_full_name': employee.employee_full_name(),
            'employee_status': employee.employee_status,
            'employee_department_name': (
                employee.employee_department.name if employee.employee_department else None
            ),
            'employee_designation_name': (
                employee.employee_designation.title if employee.employee_designation else None
            ),
        }


class EmployeeRelatedFieldsMixin(EmployeeSummaryMixin):
    """
    For the models whose FK/O2O column is literally named ``employee_id``.
    Exposes the readable name/details next to the raw id.
    """

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee_id)

    def get_employee_full_name(self, obj):
        employee = obj.employee_id
        return employee.employee_full_name() if employee else None


class WriteValidationMixin:
    """
    Small helpers shared by the create/update serializers.

    ``resolve`` reads a value the way the final saved object will see it:
    the incoming payload wins, an existing instance fills the gaps on a
    partial update.
    """

    def resolve(self, data, field_name, default=None):
        if field_name in data:
            return data[field_name]
        if self.instance is not None:
            return getattr(self.instance, field_name, default)
        return default

    @staticmethod
    def reject_future_date(value, field_name, label):
        if value and value > date.today():
            raise serializers.ValidationError({
                field_name: [_(f"{label} cannot be a future date.")]
            })

    @staticmethod
    def require_ordered_dates(start, end, end_field_name, message):
        if start and end and end < start:
            raise serializers.ValidationError({end_field_name: [_(message)]})


def employee_queryset():
    return EmployeeBasicInformation.objects.all()
