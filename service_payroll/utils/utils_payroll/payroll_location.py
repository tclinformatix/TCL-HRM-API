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

There are two halves to it. The *employee* half (``payroll_location`` and friends) reads the
employee's current location, and decides where someone goes next: which run they join, which
holiday calendar and attendance rules they are calculated against. The *record* half
(``record_*``) reads the location snapshotted onto a ``PayrollRecord`` when it was calculated,
and is what every view of a run that already exists must use — reading the employee instead
meant changing someone's salary location rewrote every run they had ever been paid in. The
snapshot is only refreshed by recalculating the record.
"""

from django.db.models import Q
from django.db.models.functions import Coalesce

#: ``select_related`` paths that :func:`payroll_location` reads, for querysets of employees.
EMPLOYEE_LOCATION_SELECT = ('employee_salary_location', 'employee_working_location')

#: ``select_related`` paths the ``record_*`` helpers read, for querysets of payroll records.
RECORD_SNAPSHOT_SELECT = ('payroll_location', 'working_location', 'working_location__company',
                          'department', 'designation')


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


# ── The record half: what a calculated record was paid against ──────────────────────────


def snapshot_fields(employee):
    """The employee facts a payroll record freezes when it is calculated."""
    return {
        'payroll_location': payroll_location(employee),
        'working_location': employee.employee_working_location,
        'department': employee.employee_department,
        'designation': employee.employee_designation,
    }


def record_location(record):
    """The ``CompanyLocation`` this record was calculated against, or ``None``."""
    return record.payroll_location if record is not None else None


def record_location_name(record, default=''):
    location = record_location(record)
    return location.name if location else default


def record_location_short_name(record, default=''):
    location = record_location(record)
    if not location:
        return default
    return location.short_name or location.name


def record_working_location_name(record, default=''):
    """Where the employee worked when this record was calculated - not where they work now."""
    return getattr(getattr(record, 'working_location', None), 'name', None) or default


def record_working_location_label(record, default=''):
    """The working location as the record sheet has always printed it (``str(location)``)."""
    location = getattr(record, 'working_location', None)
    return str(location) if location else default


def record_department_name(record, default=''):
    return getattr(record.department, 'name', None) or default


def record_designation_title(record, default=''):
    return getattr(record.designation, 'title', None) or default


def record_location_q(locations, prefix=''):
    """
    ``Q`` matching payroll records calculated against any of ``locations``.

    ``prefix`` is the path from the queried model to the record — ``''`` for payroll records
    themselves, ``'payroll_record__'`` for rows hanging off one.
    """
    return Q(**{f'{prefix}payroll_location__in': locations})


def uncovered_employees(payroll_run, employees):
    """
    ``[(employee, location)]`` for the employees whose current payroll location the run does
    not cover.

    Calculating them would snapshot a location onto a record sitting in a run that is not for
    that location — the sheet's location filter, its bank advice and every per-location report
    would then disagree with the run about who belongs to it. Someone moved to another salary
    location has to be taken off this run and added to one for their new location.

    A run with no locations at all restricts nothing.
    """
    covered = set(payroll_run.location.values_list('pk', flat=True))
    if not covered:
        return []
    return [
        (employee, location)
        for employee in employees
        for location in [payroll_location(employee)]
        if getattr(location, 'pk', None) not in covered
    ]


def uncovered_message(employee, location):
    where = location.name if location else 'no salary location'
    return (
        f"{employee.employee_id} is now paid against {where}, which this payroll run does not "
        f"cover. Remove them from this run and add them to a run for {where}."
        if location else
        f"{employee.employee_id} has no salary or working location set. Set one in their basic "
        f"information before calculating."
    )



def apply_record_location_change(record, location_id, user=None):
    """
    Move ``record`` - and its employee - to the salary location ``location_id``.

    The record sheet lets an operator pick a row's Salary Location from the run's own
    locations. The record moves through ``change_record_payroll_location`` (record, its
    "as calculated" mirror, an audit row, and an ERP reclass if the run was accrued), and
    the employee's ``employee_salary_location`` follows, so a recalculation and every later
    run agree with the sheet.

    The sheet sends every row back whole, so a missing id, or the id the record already
    has, is an echo and changes nothing. Returns whether anything changed.

    ``record`` is updated in memory as well: the caller saves it afterwards, and a stale
    ``payroll_location`` on that save would undo the move.
    """
    from django.core.exceptions import ValidationError
    from business_company.models import CompanyLocation
    from .payroll_location_change import change_record_payroll_location

    if location_id in (None, ''):
        return False
    try:
        location_id = int(location_id)
    except (TypeError, ValueError):
        raise ValidationError(f"Invalid salary location: {location_id!r}.")
    if location_id == record.payroll_location_id:
        return False

    location = CompanyLocation.objects.filter(
        pk=location_id, company_id=record.payroll_run.company_id).first()
    if location is None:
        raise ValidationError(f"Location {location_id} does not belong to this company.")

    # Refuses a location outside the run's own (the sheet offers only those).
    change_record_payroll_location(
        record, location, 'Changed on the payroll record sheet', user=user)
    record.payroll_location = location

    employee = record.employee
    if employee.employee_salary_location_id != location.pk:
        employee.employee_salary_location = location
        employee.save(update_fields=['employee_salary_location'])
    return True
