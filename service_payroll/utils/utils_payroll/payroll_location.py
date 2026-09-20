"""
The location an employee's payroll belongs to — the one rule, in one place.

Payroll resolves an employee's location as ``employee_salary_location``, falling back to
``employee_working_location`` only when no salary location is set. That rule decides which
run someone belongs to, which holiday calendar and attendance rules apply, which bank
advice they are grouped under, and — through the ``salary_location_id`` synced to ERP —
which cost centre their salary is charged to.

It used to be restated wherever it was needed, and a handful of places restated it wrong:
the records sheet and its export filtered on the working location while the advice picker
grouped by the salary location, so the same run showed two different head counts for the
same site. Every payroll surface now reads the location from here.
"""

from django.db.models import Q
from django.db.models.functions import Coalesce

#: ``select_related`` paths that :func:`payroll_location` reads, for querysets of employees.
EMPLOYEE_LOCATION_SELECT = ('employee_salary_location', 'employee_working_location')

#: The same, for querysets of rows that point at an employee (``PayrollRecord`` and friends).
RECORD_LOCATION_SELECT = tuple(f'employee__{path}' for path in EMPLOYEE_LOCATION_SELECT)


def payroll_location(employee):
    """The ``CompanyLocation`` this employee is paid against, or ``None``."""
    if employee is None:
        return None
    return employee.employee_salary_location or employee.employee_working_location


def payroll_location_name(employee, default=''):
    location = payroll_location(employee)
    return location.name if location else default


def payroll_location_short_name(employee, default=''):
    location = payroll_location(employee)
    if not location:
        return default
    return location.short_name or location.name


def payroll_location_q(locations, prefix='employee__'):
    """
    ``Q`` matching rows whose employee is paid against any of ``locations``.

    ``locations`` may be ``CompanyLocation`` rows, a queryset of them, or primary keys.
    ``prefix`` is the path from the queried model to the employee — ``'employee__'`` for
    payroll records, ``''`` when querying employees directly.

    Salary location first: the working location is only consulted for an employee with no
    salary location at all. Matching on both unconditionally would pull in people whose pay
    belongs to another site.
    """
    return (
        Q(**{f'{prefix}employee_salary_location__in': locations})
        | Q(**{
            f'{prefix}employee_salary_location__isnull': True,
            f'{prefix}employee_working_location__in': locations,
        })
    )


def annotate_payroll_location(employee_queryset, name='effective_location'):
    """Annotate an employee queryset with the payroll location's id under ``name``."""
    return employee_queryset.annotate(**{
        name: Coalesce('employee_salary_location', 'employee_working_location'),
    })
