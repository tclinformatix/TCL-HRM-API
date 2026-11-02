from celery import shared_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from attendance.models import AttendanceRecord
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from datetime import date, timedelta

logger = get_task_logger(__name__)

BALANCE_FIELDS = ['leave_balance', 'carry_forward_balance', 'earned_days', 'updated_at']


def earned_in_year(employee, policy, year, upto):
    """Days earned from attendance (present or late) in `year` up to `upto`, before the cap."""
    if not (policy.number_of_days and policy.leave_earned_for_number_of_days):
        return 0
    start = max(employee.employee_joining_date, date(year, 1, 1))
    end = min(upto, date(year, 12, 31))
    # The termination date is the first day gone; the last working day is the day before.
    if employee.employee_termination_date and employee.employee_termination_date <= end:
        end = employee.employee_termination_date - timedelta(days=1)
    if start > end:
        return 0
    attendance_count = AttendanceRecord.objects.filter(
        employee=employee,
        date__range=[start, end],
        status__in=['present', 'late'],
    ).count()
    return (attendance_count // policy.number_of_days) * policy.leave_earned_for_number_of_days


def balance_cap(policy):
    cap = policy.max_earned_leave_balance
    return cap if cap and cap > 0 else None


def credit(balance, days, cap):
    """
    Move leave_balance by `days`. A gain stops at the cap -- days earned while the
    employee is at the cap are lost -- and never lowers a balance already above it.
    A loss (attendance corrected downward) comes off in full.
    """
    new_balance = balance.leave_balance + days
    if days > 0 and cap is not None:
        new_balance = max(balance.leave_balance, min(new_balance, cap))
    balance.leave_balance = new_balance


def accrue(balance, earned_total, cap):
    """Credit what was earned since the last run. earned_days is what was counted then."""
    credit(balance, earned_total - balance.earned_days, cap)
    balance.earned_days = earned_total


def carry_into(previous, balance, cap):
    """
    Carry what is left on `previous` (never below 0 or above the cap) into `balance`.
    Only the change since the last carry is applied, so this can run every day and
    picks up late corrections to the previous year (December attendance regularized
    in January, a December leave cancelled after year end).
    """
    carried = max(0, previous.leave_balance)
    if cap is not None:
        carried = min(carried, cap)
    credit(balance, carried - balance.carry_forward_balance, cap)
    balance.carry_forward_balance = carried


def locked_balance(employee, policy, year):
    # Locked so a leave approved mid-run waits, instead of being overwritten by this save.
    EmployeeLeaveBalance.objects.get_or_create(
        employee=employee, leave_policy=policy, year=year,
        defaults={'total_used_days': 0, 'carry_forward_balance': 0, 'leave_balance': 0},
    )
    return EmployeeLeaveBalance.objects.select_for_update().get(employee=employee, leave_policy=policy, year=year)


@shared_task
def process_monthly_earned_leave_accrual(company_id):
    """
    Daily earned leave accrual (the name predates the daily schedule).

    leave_balance is a running balance: approvals, cancellations, manual attendance,
    regularization and encashments move it as they happen, and this run adds only
    the days earned since the previous run, stopping at the policy cap. Rebuilding it
    from the year's totals instead would hand back days earned while at the cap as
    soon as leave was taken.
    """
    try:
        logger.info(f"Starting earned leave accrual for company {company_id}")
        company = Company.objects.get(pk=company_id)

        earned_leave_policy = CompanyLeavePolicy.objects.filter(
            company=company,
            include_earned_leave=True,
            is_active=True
        ).order_by('-updated_at', '-pk').first()

        if not earned_leave_policy:
            logger.info(f"No earned leave policy found for company {company_id}")
            return {'success': True, 'message': 'No earned leave policy found', 'processed': 0}

        # The company's calendar day (Asia/Dhaka), which is the day the 23:59 run closes.
        current_date = timezone.localdate()
        current_year = current_date.year
        is_year_end = current_date.month == 12 and current_date.day == 31
        cap = balance_cap(earned_leave_policy)

        processed_count = 0
        employees = EmployeeBasicInformation.objects.filter(employee_company=company, employee_status='Active')

        with transaction.atomic():
            for employee in employees:
                try:
                    # A savepoint per employee, so one failure does not abort the rest.
                    with transaction.atomic():
                        join_date = employee.employee_joining_date
                        if not join_date or join_date > current_date:
                            continue

                        # Last year stays open: attendance corrected after 31 December
                        # still counts, and what is left there is what carries over.
                        previous = EmployeeLeaveBalance.objects.select_for_update().filter(
                            employee=employee, leave_policy=earned_leave_policy, year=current_year - 1,
                        ).first()
                        if previous:
                            accrue(previous, earned_in_year(employee, earned_leave_policy, current_year - 1, current_date), cap)
                            previous.save(update_fields=BALANCE_FIELDS)

                        balance = locked_balance(employee, earned_leave_policy, current_year)
                        if previous:
                            carry_into(previous, balance, cap)
                        accrue(balance, earned_in_year(employee, earned_leave_policy, current_year, current_date), cap)
                        balance.save(update_fields=BALANCE_FIELDS)

                        logger.info(
                            f"Updated {employee.employee_id}: Year={current_year}, Earned={balance.earned_days}, "
                            f"CF={balance.carry_forward_balance}, Used={balance.total_used_days}, Balance={balance.leave_balance}"
                        )

                        # Open next year on 31 December so the carried days are there on
                        # 1 January. The first run of the new year carries them anyway if
                        # this one is missed.
                        if is_year_end:
                            next_balance = locked_balance(employee, earned_leave_policy, current_year + 1)
                            carry_into(balance, next_balance, cap)
                            next_balance.save(update_fields=BALANCE_FIELDS)
                            logger.info(
                                f"Carry forward {next_balance.carry_forward_balance} days from {current_year} → "
                                f"{current_year + 1} for {employee.employee_id}"
                            )

                        processed_count += 1

                except Exception as e:
                    logger.error(f"Error processing employee {employee.employee_id}: {str(e)}", exc_info=True)
                    continue

        logger.info(f"Completed earned leave accrual. Processed {processed_count} employees for company {company_id}")
        return {
            'success': True,
            'processed_employees': processed_count,
            'date': str(current_date),
            'company_id': company_id,
            'year': current_year,
            'is_year_end': is_year_end
        }

    except Company.DoesNotExist:
        logger.error(f"Company {company_id} not found")
        return {'success': False, 'error': 'Company not found'}
    except Exception as e:
        logger.error(f"Error processing earned leave accrual: {str(e)}", exc_info=True)
        return {'success': False, 'error': str(e)}
