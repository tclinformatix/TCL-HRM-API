"""Who signs and who submits: the employee ids HRM hands the ERP signatory engine."""
from django.db.models import Max

from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy


def _line_managers(employee):
    relations = EmployeeReportingHierarchy.objects.filter(
        employee=employee, is_active=True, manager__isnull=False, manager__employee_status='Active',
    ).exclude(manager=employee).select_related('manager').order_by('hierarchy_level')
    return [relation.manager for relation in relations]


def _department_heads(employee):
    """The managers holding the heaviest management designation in the employee's department."""
    if not employee.employee_department_id:
        return []
    management = EmployeeBasicInformation.objects.filter(
        employee_status='Active',
        employee_department_id=employee.employee_department_id,
        employee_designation__is_management=True,
    )
    highest = management.aggregate(weight=Max('employee_designation__designation_weight'))['weight']
    if highest is None:
        return []
    return list(management.filter(employee_designation__designation_weight=highest).exclude(pk=employee.pk))


def approver_ids(employee):
    """The approver arguments of ``ERPSignatoryClient.create_approvals``."""
    return {
        'line_manager_employee_ids': [manager.employee_id for manager in _line_managers(employee)],
        'department_head_employee_ids': [head.employee_id for head in _department_heads(employee)],
    }


def requesting_employee_id(request):
    """
    The logged-in user's employee id. ERP rejects a submitter it has no employee snapshot
    for, so a non-employee HR account gets None and submits without one.
    """
    employee_id = request.user.username
    return employee_id if EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists() else None
