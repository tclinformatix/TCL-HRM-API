from django.db.models import Q
from django.utils import timezone

# A Resigned, Terminated or Retired employee keeps access up to the day before the
# date recorded for that exit (their last working day) and is locked out from the exit
# date itself - the exit date is the first day gone.
# Every other non-Active status is refused outright.
EXIT_DATE_FIELDS = {
    'Resigned': 'employee_resigned_date',
    'Terminated': 'employee_termination_date',
    'Retired': 'employee_retired_date',
}


def status_grants_access(status, exit_date, today=None):
    """Whether an employee with this status (and the date of that exit) may sign in."""
    if status == 'Active':
        return True
    if status in EXIT_DATE_FIELDS and exit_date is not None:
        return (today or timezone.localdate()) < exit_date
    return False


def has_access_q(today=None):
    """The EmployeeBasicInformation rows status_grants_access() lets in."""
    today = today or timezone.localdate()
    q = Q(employee_status='Active')
    for status, field in EXIT_DATE_FIELDS.items():
        q |= Q(employee_status=status, **{f'{field}__gt': today})
    return q
