"""
Earned-leave encashment rules, in one place, shared by the request serializers, the
self-service and HR utils, the ERP signatory handler and the leave liability report.

The rules are the ones the legacy encashment flow enforced:

* only the company's active earned-leave policy (``include_earned_leave=True``) is encashable;
* the employee must have completed ``employee_eligibilty`` months since joining — the same
  gate that decides whether they may take earned leave at all;
* at most ``encashment_requests_per_year`` requests (pending or approved) per year;
* one open request at a time;
* a request may encash at most ``encashment_policy`` percent of the balance.

The one change: pending earned-leave requests are reserved against the balance first, as
``LeaveRequest.clean()`` already does, so leave and encashment can never both spend the same days.
"""

import calendar
import logging
import math
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

logger = logging.getLogger(__name__)

# A request in any of these states blocks the employee from opening another one.
OPEN_ENCASHMENT_STATUSES = ('Draft', 'Pending')

# Requests in these states count towards the yearly request limit.
COUNTED_ENCASHMENT_STATUSES = ('Pending', 'Approved')


def get_earned_leave_policy(employee):
    from ...models import CompanyLeavePolicy
    if not employee.employee_company_id:
        return None
    return CompanyLeavePolicy.objects.filter(
        company_id=employee.employee_company_id, include_earned_leave=True, is_active=True,
    ).first()


def months_since_joining(employee, on_date=None):
    joining_date = employee.employee_joining_date
    if not joining_date:
        return None
    on_date = on_date or timezone.localdate()
    return (on_date.year - joining_date.year) * 12 + (on_date.month - joining_date.month)


def eligibility_errors(employee, policy):
    """Why the employee cannot encash right now — an empty list means they can."""
    errors = []
    if employee.employee_status != 'Active':
        errors.append(f"Encashment is only available to active employees. Current status is '{employee.employee_status}'.")
    if policy is None:
        errors.append("The company has no active earned leave policy.")
        return errors

    required_months = policy.employee_eligibilty or 0
    completed_months = months_since_joining(employee)
    if completed_months is None:
        errors.append("Employee joining date is not set, so earned leave eligibility cannot be determined.")
    elif completed_months < required_months:
        errors.append(
            f"Earned leave becomes available after {required_months} months of service; "
            f"{completed_months} months completed."
        )
    return errors


def get_earned_leave_balance(employee, policy, year, lock=False):
    from ...models import EmployeeLeaveBalance
    if policy is None:
        return None
    queryset = EmployeeLeaveBalance.objects.filter(employee=employee, year=year, leave_policy=policy)
    if lock:
        queryset = queryset.select_for_update()
    return queryset.first()


def encashment_breakdown(employee, year=None, exclude_pk=None):
    """
    How much the employee can encash in ``year`` (default: this year) and why.

    ``exclude_pk`` leaves a request out of the open/yearly counts, so editing or submitting a
    request is not blocked by itself.
    """
    from ...models import EncashmentRequest, LeaveRequest

    year = year or timezone.now().year
    policy = get_earned_leave_policy(employee)
    errors = eligibility_errors(employee, policy)

    balance = get_earned_leave_balance(employee, policy, year)
    earned_leave_balance = balance.get_available_balance() if balance else 0
    pending_leave_days = LeaveRequest.get_pending_days(employee, policy, year) if policy else 0
    usable_balance = max(0, earned_leave_balance - pending_leave_days)

    encashment_percentage = policy.encashment_policy if policy else Decimal('0')
    max_encashable_days = math.floor(Decimal(usable_balance) * encashment_percentage / 100) if policy else 0

    requests = EncashmentRequest.objects.filter(employee=employee, created_at__year=year)
    if exclude_pk is not None:
        requests = requests.exclude(pk=exclude_pk)
    requests_allowed = policy.encashment_requests_per_year if policy else 0
    requests_used = requests.filter(status__in=COUNTED_ENCASHMENT_STATUSES).count()
    open_request = requests.filter(status__in=OPEN_ENCASHMENT_STATUSES).order_by('-pk').first()

    if policy is not None:
        if requests_used >= requests_allowed:
            errors.append(f"Encashment request limit of {requests_allowed} per year has been reached.")
        if open_request:
            errors.append(f"An encashment request is already in {open_request.status} status.")
        if max_encashable_days < 1:
            if encashment_percentage <= 0:
                errors.append("The company policy does not allow earned leave encashment (encashment percentage is 0%).")
            else:
                # Smallest usable balance whose policy share floors to a whole day.
                required_balance = math.ceil(Decimal(100) / encashment_percentage)
                errors.append(
                    f"Not enough earned leave balance to encash under the company policy. "
                    f"The policy allows encashing {encashment_percentage:g}% of the usable balance, "
                    f"so at least {required_balance} days are required to encash 1 day; "
                    f"usable balance is {usable_balance} days."
                )

    salary_per_day = salary_per_day_for(employee)
    return {
        'year': year,
        'earned_leave_policy': {'id': policy.pk, 'leave_type': policy.leave_type} if policy else None,
        'eligibility_months_required': policy.employee_eligibilty if policy else None,
        'months_of_service': months_since_joining(employee),
        'earned_leave_balance': earned_leave_balance,
        'pending_leave_days': pending_leave_days,
        'usable_balance': usable_balance,
        'encashment_percentage': encashment_percentage,
        'max_encashable_days': max_encashable_days,
        'requests_allowed_per_year': requests_allowed,
        'requests_used_this_year': requests_used,
        'requests_remaining': max(0, requests_allowed - requests_used),
        'open_request_id': open_request.pk if open_request else None,
        'salary_per_day': salary_per_day,
        'estimated_max_amount': salary_per_day * max_encashable_days if salary_per_day is not None else None,
        'can_encash': not errors,
        'reasons': errors,
    }


def validate_requested_days(employee, number_of_days, year=None, exclude_pk=None):
    """The errors that stop ``employee`` encashing ``number_of_days`` — empty if it is allowed."""
    breakdown = encashment_breakdown(employee, year=year, exclude_pk=exclude_pk)
    errors = list(breakdown['reasons'])
    if errors:
        return errors
    if number_of_days < 1:
        return ["Number of days must be at least 1."]
    if number_of_days > breakdown['usable_balance']:
        return [f"Not enough earned leave balance. Usable balance: {breakdown['usable_balance']} days."]
    if number_of_days > breakdown['max_encashable_days']:
        return [
            f"Cannot encash {number_of_days} days. Maximum eligible: {breakdown['max_encashable_days']} days "
            f"({breakdown['encashment_percentage']:g}% of the usable balance), as per policy."
        ]
    return []


def salary_per_day_for(employee):
    """
    The per-day rate an approved encashment pays, or None when it cannot be priced.

    Salary amount over 30 where ``PayrollSettings.use_fixed_30_days`` is set (BD labour law),
    otherwise over the days in the current calendar month, rounded half-up to a whole unit.
    """
    from service_payroll.models import EmployeeSalaryStructure, PayrollSettings

    salary_structure = EmployeeSalaryStructure.objects.filter(employee=employee, is_active=True).first()
    payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()
    if not salary_structure or salary_structure.salary_amount is None or not payroll_settings:
        return None

    if payroll_settings.use_fixed_30_days:
        working_days = 30  # according to labor law in BD
    else:
        today = timezone.localdate()
        working_days = calendar.monthrange(today.year, today.month)[1]

    return (Decimal(salary_structure.salary_amount) / working_days).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
