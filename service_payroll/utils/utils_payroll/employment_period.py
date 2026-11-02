"""Single source of truth for payroll employment-period eligibility.

An employee belongs in a payroll run when they were employed for at least one
day inside the pay period:

    employee_joining_date <= pay_period.end_date
    AND (exit_date IS NULL OR exit_date > pay_period.start_date)

The exit date is the earliest non-null of the four exit fields, and it is the
FIRST DAY THE EMPLOYEE IS NO LONGER EMPLOYED (exclusive): whichever exit it is -
resigned, terminated, retired or inactive - the last working (and paid) day is
the day before it. employee/tasks.py stores last_working_day + 1 for exactly
this reason.
"""

from datetime import timedelta

from django.db.models import Q
from django.db.models.functions import Least

EXIT_DATE_FIELDS = (
    'employee_termination_date',
    'employee_resigned_date',
    'employee_retired_date',
    'employee_inactive_date'
)


def annotate_exit_date(queryset):
    """Annotate `exit_date` as the earliest non-null exit date.

    Relies on PostgreSQL LEAST, which ignores NULL arguments. On a backend
    where LEAST returns NULL if any argument is NULL this would silently admit
    everyone, so it must not be ported without revisiting this.
    """
    return queryset.annotate(exit_date=Least(*EXIT_DATE_FIELDS))


def employment_overlap_filter(pay_period):
    """Employed for at least one day inside the period.

    Requires `annotate_exit_date` to have been applied to the queryset.
    """
    return (
        Q(employee_joining_date__isnull=False)
        & Q(employee_joining_date__lte=pay_period.end_date)
        & (
            Q(exit_date__isnull=True)
            | Q(exit_date__gt=pay_period.start_date)
        )
    )


def get_exit_date(employee):
    """Python-side equivalent of the `exit_date` annotation."""
    dates = [getattr(employee, field) for field in EXIT_DATE_FIELDS]
    dates = [d for d in dates if d]
    return min(dates) if dates else None


def get_last_working_day(employee):
    """The last day the employee was employed - the day before the exit date - or None."""
    exit_date = get_exit_date(employee)
    return exit_date - timedelta(days=1) if exit_date else None


def is_employed_during(employee, pay_period):
    """Python-side equivalent of `employment_overlap_filter`."""
    if not employee.employee_joining_date:
        return False
    if employee.employee_joining_date > pay_period.end_date:
        return False
    exit_date = get_exit_date(employee)
    return exit_date is None or exit_date > pay_period.start_date


def get_paid_window(employee, pay_period):
    """Return (first_paid_day, last_paid_day) clamped to the pay period.

    Both bounds are inclusive. Callers must handle start > end, which means the
    employee was not employed during the period at all.
    """
    start = pay_period.start_date
    end = pay_period.end_date

    if employee.employee_joining_date and employee.employee_joining_date > start:
        start = employee.employee_joining_date

    last_working_day = get_last_working_day(employee)
    if last_working_day and last_working_day < end:
        end = last_working_day

    return start, end


def get_salary_structure_for_period(employee, pay_period):
    """The salary assignment covering the pay period, or None.

    The date window is authoritative rather than `is_active`: HR may deactivate
    an assignment when an employee exits, and a hard is_active filter would then
    drop exactly the mid-period leavers this module exists to include.
    `is_active` is kept as an ordering preference instead.
    """
    from service_payroll.models import EmployeeSalaryStructure

    return (
        EmployeeSalaryStructure.objects
        .filter(
            employee=employee,
            effective_from__lte=pay_period.end_date,
        )
        .filter(
            Q(effective_to__isnull=True)
            | Q(effective_to__gte=pay_period.start_date)
        )
        .order_by('-is_active', '-effective_from')
        .first()
    )


def validate_employees_for_pay_period(pay_period, employees):
    """Return [(employee, reason), ...] for employees that cannot be paid.

    Reasons are phrased for direct display to a payroll operator.
    """
    ineligible = []
    for employee in employees:
        if not is_employed_during(employee, pay_period):
            ineligible.append((
                employee,
                'was not employed during this pay period',
            ))
            continue
        if not get_salary_structure_for_period(employee, pay_period):
            ineligible.append((
                employee,
                'has no salary structure covering this pay period',
            ))
    return ineligible
