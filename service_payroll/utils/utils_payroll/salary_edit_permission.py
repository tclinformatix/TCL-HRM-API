"""
Who may change a payroll record's Monthly Salary (`base_salary`).

The sheet save and the bulk update both need `payroll-run-management` x `update`;
changing the salary itself needs `edit-monthly-salary` on top. The sheet sends the
whole row on every save, so the check is on a *changed* value, not a present one.

The check runs inside the view and the bulk spec rather than in a decorator, so the
pair is registered here for `manage.py sync_permissions` to create it.
"""
from decimal import Decimal, InvalidOperation

from manage_permissions.manage_permission_decorators import check_user_permission
from manage_permissions.registry import register_requirement
from service_payroll.models import PayrollRecord

FEATURE = 'payroll-run-management'
ACTION = 'edit-monthly-salary'

register_requirement(FEATURE, ACTION, source='service_payroll.payroll_record.base_salary')


def can_edit_monthly_salary(user):
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'employee_profile', None)
    company_id = getattr(getattr(profile, 'employee_company', None), 'id', None)
    return check_user_permission(user, FEATURE, ACTION, company_id)


def _amount(value):
    if value is None or value == '':
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None  # not a salary change this check can judge; the save rejects it


def salary_changed(new_value, stored_value):
    """True when `new_value` is a salary that differs from the stored one. Blank keeps it."""
    new = _amount(new_value)
    return new is not None and new != Decimal(str(stored_value or 0))


def changed_salaries(payload_rows):
    """Employee IDs of the sheet rows whose `base_salary` differs from the stored record."""
    rows = {str(row.get('id')): row for row in payload_rows if row.get('id') and 'base_salary' in row}
    if not rows:
        return []
    stored = PayrollRecord.objects.filter(id__in=rows.keys()).values_list(
        'id', 'base_salary', 'employee__employee_id')
    return [
        employee_id for pk, base_salary, employee_id in stored
        if salary_changed(rows[str(pk)].get('base_salary'), base_salary)
    ]
