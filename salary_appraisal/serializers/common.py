"""Small helpers shared by the salary appraisal serializers."""

from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers

from service_payroll.models import EmployeeSalaryStructure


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
