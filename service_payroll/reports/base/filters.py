"""
The workforce filters every loan and advance report shares.

Department / designation / employee-search appear on nearly every report in the
catalogue. Applying them in one place means a filter behaves identically on all
of them, and the label a report prints for a filter is always the label that
filter actually applied.
"""

from business_company.models import CompanyDepartment, Designation

#: The relation prefix from the report's model to ``EmployeeBasicInformation``.
#: ``EmployeeLoan``/``SalaryAdvance`` reach it directly; ``LoanRepayment`` and
#: ``AdvanceRecovery`` reach it through their parent record.
DIRECT_EMPLOYEE = 'employee'


def apply_workforce_filters(queryset, params, prefix=DIRECT_EMPLOYEE, snapshot=False):
    """
    Apply department / designation / employee search, and return
    ``(queryset, labels)`` where ``labels`` is what the info section should
    print for each — resolved to the real object's name, so a stale or
    cross-company id shows as "Unknown" rather than silently reading as "All".

    ``snapshot`` is for payroll records, which freeze the employee's department and
    designation when they are calculated: filter on those rather than on what the
    employee holds today, so a report agrees with the columns it prints.
    """
    department_field = 'department_id' if snapshot else f'{prefix}__employee_department_id'
    designation_field = 'designation_id' if snapshot else f'{prefix}__employee_designation_id'
    labels = {'department': 'All departments', 'designation': 'All designations',
              'search': ''}

    department = (params.get('department') or '').strip()
    if department:
        queryset = queryset.filter(**{department_field: department})
        match = CompanyDepartment.objects.filter(pk=department).first()
        labels['department'] = match.name if match else f'Unknown ({department})'

    designation = (params.get('designation') or '').strip()
    if designation:
        queryset = queryset.filter(**{designation_field: designation})
        match = Designation.objects.filter(pk=designation).first()
        labels['designation'] = match.title if match else f'Unknown ({designation})'

    search = (params.get('search') or '').strip()
    if search:
        # ``employee_id`` is the primary key and the thing printed on a payslip,
        # so it is what people search by; the name fields are matched too since
        # the placeholder promises both.
        from django.db.models import Q
        queryset = queryset.filter(
            Q(**{f'{prefix}__employee_id__icontains': search})
            | Q(**{f'{prefix}__employee_first_name__icontains': search})
            | Q(**{f'{prefix}__employee_last_name__icontains': search}))
        labels['search'] = search

    return queryset, labels


def employee_facts(employee):
    """The employee columns every detail table repeats."""
    return {
        'employee': employee.employee_full_name(),
        'employee_code': employee.employee_id,
        'department': getattr(employee.employee_department, 'name', '') or '—',
        'designation': getattr(employee.employee_designation, 'title', '') or '—',
    }


EMPLOYEE_SELECT_RELATED = (
    'employee', 'employee__employee_department', 'employee__employee_designation',
)
