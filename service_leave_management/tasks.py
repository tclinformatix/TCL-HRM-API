from celery import shared_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from attendance.models import AttendanceRecord
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance, EncashmentRequest
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from datetime import date

logger = get_task_logger(__name__)

@shared_task
def process_monthly_earned_leave_accrual(company_id):
    try:
        logger.info(f"Starting monthly earned leave accrual for company {company_id}")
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

        processed_count = 0
        employees = EmployeeBasicInformation.objects.filter(employee_company=company,employee_status='Active')

        for employee in employees:
            try:
                # One savepoint per employee: a database error for one person rolls
                # back only that person, not the whole company's run.
                with transaction.atomic():
                    join_date = employee.employee_joining_date
                    termination_date = employee.employee_termination_date

                    # Skip if not joined or joined after current date
                    if not join_date or join_date > current_date:
                        continue

                    # Determine attendance range for this year
                    year_start = date(current_year, 1, 1)
                    year_end = date(current_year, 12, 31)

                    attendance_start_date = max(join_date, year_start)
                    attendance_end_date = min(current_date, year_end)
                    if termination_date and termination_date < attendance_end_date:
                        attendance_end_date = termination_date

                    if attendance_start_date > attendance_end_date:
                        continue

                    # Count present + late days
                    attendance_count = AttendanceRecord.objects.filter(
                        employee=employee,
                        date__range=[attendance_start_date, attendance_end_date],
                        status__in=['present', 'late']
                    ).count()

                    # Calculate earned leave
                    if earned_leave_policy.number_of_days and earned_leave_policy.leave_earned_for_number_of_days:
                        total_earned_this_year = (attendance_count // earned_leave_policy.number_of_days) * earned_leave_policy.leave_earned_for_number_of_days
                    else:
                        total_earned_this_year = 0

                    # Previous year's carry forward
                    prev_year_balance = EmployeeLeaveBalance.objects.filter(
                        employee=employee,
                        leave_policy=earned_leave_policy,
                        year=current_year - 1
                    ).first()
                    # What was LEFT at the end of last year, not what had been carried
                    # into it: reading carry_forward_balance here overwrote the amount the
                    # 31 December run carried over with the year before's, every January.
                    carry_forward = max(0, prev_year_balance.leave_balance) if prev_year_balance else 0
                    if earned_leave_policy.max_earned_leave_balance:
                        carry_forward = min(carry_forward, earned_leave_policy.max_earned_leave_balance)

                    # Get or create this year's leave balance
                    balance, _ = EmployeeLeaveBalance.objects.get_or_create(
                        employee=employee,
                        leave_policy=earned_leave_policy,
                        year=current_year,
                        defaults={
                            'total_used_days': 0,
                            'carry_forward_balance': carry_forward,
                            'leave_balance': 0
                        }
                    )

                    # Days already paid out this year. The encashment approval deducts them
                    # from leave_balance, and this run rebuilds leave_balance from scratch,
                    # so without them every run handed the encashed days back.
                    encashed_days = sum(EncashmentRequest.objects.filter(
                        employee=employee, status='Approved', balance_year=current_year,
                    ).values_list('number_of_days_requested', flat=True))

                    # Recomputed from scratch on every run
                    available_balance = carry_forward + total_earned_this_year - balance.total_used_days - encashed_days

                    if earned_leave_policy.max_earned_leave_balance and earned_leave_policy.max_earned_leave_balance > 0:
                        available_balance = min(available_balance, earned_leave_policy.max_earned_leave_balance)
                        available_balance = max(0, available_balance)

                    balance.carry_forward_balance = carry_forward
                    balance.leave_balance = available_balance
                    balance.save()

                    logger.info(
                        f"Updated {employee.employee_id}: Year={current_year}, Attendance={attendance_count}, "
                        f"Earned={total_earned_this_year}, CF={carry_forward}, "
                        f"Used={balance.total_used_days}, Balance={available_balance}"
                    )

                    # Carry forward at year-end
                    if is_year_end:
                        carry_forward_amount = available_balance
                        if earned_leave_policy.max_earned_leave_balance:
                            carry_forward_amount = min(carry_forward_amount, earned_leave_policy.max_earned_leave_balance)

                        next_year = current_year + 1
                        next_balance, created_next = EmployeeLeaveBalance.objects.get_or_create(
                            employee=employee,
                            leave_policy=earned_leave_policy,
                            year=next_year,
                            defaults={
                                'carry_forward_balance': carry_forward_amount,
                                'total_used_days': 0,
                                'leave_balance': carry_forward_amount
                            }
                        )

                        if not created_next:
                            next_balance.carry_forward_balance = carry_forward_amount
                            next_balance.leave_balance = max(0, carry_forward_amount - next_balance.total_used_days)
                            next_balance.save()

                        logger.info(
                            f"Carry forward {carry_forward_amount} days from {current_year} → {next_year} for {employee.employee_id}"
                        )

                    processed_count += 1

            except Exception as e:
                logger.error(f"Error processing employee {employee.employee_id}: {str(e)}", exc_info=True)
                continue

        logger.info(f"Completed monthly earned leave accrual. Processed {processed_count} employees for company {company_id}")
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
        logger.error(f"Error processing monthly earned leave accrual: {str(e)}", exc_info=True)
        return {'success': False, 'error': str(e)}
    
def migrate_yearly_earned_leave(company_id):

    try:
        logger.info(f"Starting yearly migrations for earned leave for the company: {company_id}")
        company = Company.objects.get(pk=company_id)
        
        earned_leave_policy = CompanyLeavePolicy.objects.filter(
            company=company,
            include_earned_leave=True,
            is_active=True
        ).first()
        
        if not earned_leave_policy:
            logger.info(f"No earned leave policy found for company {company_id}")
            return {'success': True, 'message': 'No earned leave policy found', 'processed': 0}
        
        current_date = timezone.now().date()
        current_year = current_date.year
        
        processed_count = 0
        employees = EmployeeBasicInformation.objects.filter(employee_company=company,employee_status='Active')

        with transaction.atomic():
            for employee in employees:
                try:
                    join_date = employee.employee_joining_date
                    termination_date = employee.employee_termination_date

                    # Skip if not joined or joined after current date
                    if not join_date or join_date > current_date:
                        continue

                    # Determine attendance range for this year
                    year_start = date(timezone.now().year - 1, 1, 1)
                    year_end = date(timezone.now().year - 1, 12, 31)

                    attendance_start_date = max(join_date, year_start)
                    attendance_end_date = min(current_date, year_end)
                    if termination_date and termination_date < attendance_end_date:
                        attendance_end_date = termination_date

                    if attendance_start_date > attendance_end_date:
                        continue

                    # Count present + late days
                    attendance_count = AttendanceRecord.objects.filter(
                        employee=employee,
                        date__range=[attendance_start_date, attendance_end_date],
                        status__in=['present', 'late']
                    ).count()

                    # Calculate earned leave
                    if earned_leave_policy.number_of_days and earned_leave_policy.leave_earned_for_number_of_days:
                        total_earned_this_year = (attendance_count // earned_leave_policy.number_of_days) * earned_leave_policy.leave_earned_for_number_of_days
                    else:
                        total_earned_this_year = 0

                    # Previous year's carry forward
                    prev_year_balance = EmployeeLeaveBalance.objects.filter(
                        employee=employee,
                        leave_policy=earned_leave_policy,
                        year=timezone.now().year - 1
                    ).first()
                    carry_forward = prev_year_balance.carry_forward_balance if prev_year_balance else 0

                    # Get or create this year's leave balance
                    balance, _ = EmployeeLeaveBalance.objects.get_or_create(
                        employee=employee,
                        leave_policy=earned_leave_policy,
                        year=timezone.now().year
                    )

                    # Compute available balance (replace each month)
                    available_balance = carry_forward + total_earned_this_year - balance.total_used_days

                    if earned_leave_policy.max_earned_leave_balance and earned_leave_policy.max_earned_leave_balance > 0:
                        available_balance = min(available_balance, earned_leave_policy.max_earned_leave_balance)
                        available_balance = max(0, available_balance)

                    balance.carry_forward_balance = carry_forward
                    balance.leave_balance = available_balance
                    balance.save()

                    logger.info(
                        f"Updated {employee.employee_id}: Year={timezone.now().year}, Attendance={attendance_count}, "
                        f"Earned={total_earned_this_year}, CF={carry_forward}, "
                        f"Used={balance.total_used_days}, Balance={available_balance}"
                    )

                    processed_count += 1

                except Exception as e:
                    logger.error(f"Error processing employee {employee.employee_id}: {str(e)}", exc_info=True)
                    continue

        logger.info(f"Completed monthly earned leave accrual. Processed {processed_count} employees for company {company_id}")
        return {
            'success': True,
            'processed_employees': processed_count,
            'date': str(current_date),
            'company_id': company_id,
            'year': current_year
        }

    except Company.DoesNotExist:
        logger.error(f"Company {company_id} not found")
        return {'success': False, 'error': 'Company not found'}
    except Exception as e:
        logger.error(f"Error processing monthly earned leave accrual: {str(e)}", exc_info=True)
        return {'success': False, 'error': str(e)}

