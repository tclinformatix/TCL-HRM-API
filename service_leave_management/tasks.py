from celery import shared_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from attendance.models import AttendanceRecord
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from datetime import date
logger = get_task_logger(__name__)

@shared_task
def process_monthly_earned_leave_accrual(company_id):
    try:
        logger.info(f"Starting monthly earned leave accrual for company {company_id}")
        company = Company.objects.get(pk=company_id)
        
        # Get earned leave policy for this company
        earned_leave_policy = CompanyLeavePolicy.objects.filter(
            company=company,
            include_earned_leave=True,
            is_active=True
        ).first()
        
        if not earned_leave_policy:
            logger.info(f"No earned leave policy found for company {company_id}")
            return {
                'success': True,
                'message': 'No earned leave policy found',
                'processed': 0
            }
        
        current_date = timezone.now().date()
        current_date = date(2026,03,)
        
        # Get the policy cycle dates (month and day only)
        policy_start_month = earned_leave_policy.earned_leave_start_date.month
        policy_start_day = earned_leave_policy.earned_leave_start_date.day
        policy_end_month = earned_leave_policy.earned_leave_end_date.month
        policy_end_day = earned_leave_policy.earned_leave_end_date.day
        
        # Determine if cycle spans across calendar years
        cycle_spans_years = (policy_end_month < policy_start_month) or \
                           (policy_end_month == policy_start_month and policy_end_day < policy_start_day)
        
        # Determine current cycle dates and cycle year
        if cycle_spans_years:
            # Example: Nov 1, 2025 to Nov 30, 2026
            # If current date is between Nov 1 and Dec 31, cycle started this year
            # If current date is between Jan 1 and Nov 30, cycle started last year
            
            cycle_start_this_year = current_date.replace(
                month=policy_start_month, 
                day=policy_start_day
            )
            
            if current_date >= cycle_start_this_year:
                # We're in or after the start of this year's cycle
                # Cycle: Nov 1 current_year to Nov 30 next_year
                cycle_start_date = cycle_start_this_year
                cycle_end_date = current_date.replace(
                    year=current_date.year + 1,
                    month=policy_end_month,
                    day=policy_end_day
                )
                cycle_year = current_date.year
            else:
                # We're before the start of this year's cycle
                # Cycle: Nov 1 last_year to Nov 30 current_year
                cycle_start_date = current_date.replace(
                    year=current_date.year - 1,
                    month=policy_start_month,
                    day=policy_start_day
                )
                cycle_end_date = current_date.replace(
                    month=policy_end_month,
                    day=policy_end_day
                )
                cycle_year = current_date.year - 1
        else:
            # Cycle within same calendar year (e.g., Jan 1 to Dec 31)
            cycle_start_this_year = current_date.replace(
                month=policy_start_month,
                day=policy_start_day
            )
            cycle_end_this_year = current_date.replace(
                month=policy_end_month,
                day=policy_end_day
            )
            
            if current_date >= cycle_start_this_year:
                # Current cycle
                cycle_start_date = cycle_start_this_year
                cycle_end_date = cycle_end_this_year
                cycle_year = current_date.year
            else:
                # Previous cycle (we're before this year's cycle start)
                cycle_start_date = cycle_start_this_year.replace(year=current_date.year - 1)
                cycle_end_date = cycle_end_this_year.replace(year=current_date.year - 1)
                cycle_year = current_date.year - 1
        
        # Check if this is the last month of the cycle
        is_cycle_end_month = (
            current_date.month == cycle_end_date.month and
            current_date.year == cycle_end_date.year
        )
        
        logger.info(
            f"Cycle info - Start: {cycle_start_date}, End: {cycle_end_date}, "
            f"Year: {cycle_year}, Spans Years: {cycle_spans_years}, "
            f"Is End Month: {is_cycle_end_month}"
        )
        
        processed_count = 0
        
        # Get all employees for this company
        employees = EmployeeBasicInformation.objects.filter(
            employee_company=company
        )
        
        with transaction.atomic():
            for employee in employees:
                try:
                    # Skip if employee hasn't joined yet
                    if not employee.employee_joining_date:
                        logger.warning(f"Employee {employee.employee_id} has no joining date")
                        continue
                    
                    # Skip if employee joined after current date
                    if employee.employee_joining_date > current_date:
                        continue
                    
                    # Skip if employee was terminated before cycle start
                    if employee.employee_termination_date and employee.employee_termination_date < cycle_start_date:
                        continue
                    
                    # Determine attendance calculation start date for this cycle
                    attendance_start_date = cycle_start_date
                    
                    # If employee joined after cycle start, use joining date
                    if employee.employee_joining_date > cycle_start_date:
                        attendance_start_date = employee.employee_joining_date
                    
                    # Determine attendance calculation end date
                    attendance_end_date = current_date
                    
                    # If employee was terminated/resigned within the cycle, use that date
                    if employee.employee_termination_date:
                        if cycle_start_date <= employee.employee_termination_date <= current_date:
                            attendance_end_date = employee.employee_termination_date
                    
                    # Count present + late days for the cycle up to current date
                    attendance_count = AttendanceRecord.objects.filter(
                        employee=employee,
                        date__gte=attendance_start_date,
                        date__lte=attendance_end_date,
                        status__in=['present', 'late']
                    ).count()
                    
                    # Calculate total earned leave for the cycle so far
                    if earned_leave_policy.number_of_days and earned_leave_policy.leave_earned_for_number_of_days:
                        total_earned_this_cycle = (
                            attendance_count // earned_leave_policy.number_of_days
                        ) * earned_leave_policy.leave_earned_for_number_of_days
                    else:
                        total_earned_this_cycle = 0
                    
                    # Get or create leave balance for current cycle year
                    leave_balance, created = EmployeeLeaveBalance.objects.get_or_create(
                        employee=employee,
                        leave_policy=earned_leave_policy,
                        year=cycle_year,
                        defaults={
                            'total_used_days': 0,
                            'carry_forward_balance': 0,
                            'leave_balance': 0
                        }
                    )
                    
                    # Get carry forward from previous year (if exists)
                    previous_year_balance = EmployeeLeaveBalance.objects.filter(
                        employee=employee,
                        leave_policy=earned_leave_policy,
                        year=cycle_year - 1
                    ).first()
                    
                    carry_forward_from_previous = 0
                    if previous_year_balance:
                        carry_forward_from_previous = previous_year_balance.carry_forward_balance
                        # Set carry forward in current year record if not already set
                        if leave_balance.carry_forward_balance != carry_forward_from_previous:
                            leave_balance.carry_forward_balance = carry_forward_from_previous
                    
                    # Calculate available balance
                    # = carry forward + earned this cycle - used this cycle
                    available_balance = (
                        carry_forward_from_previous + 
                        total_earned_this_cycle - 
                        leave_balance.total_used_days
                    )
                    
                    # Apply max balance limit - balance cannot exceed max
                    available_balance = min(
                        available_balance,
                        earned_leave_policy.max_earned_leave_balance
                    )
                    available_balance = max(0, available_balance)
                    
                    # Update leave balance
                    leave_balance.leave_balance = available_balance
                    leave_balance.save()
                    
                    logger.info(
                        f"Updated {employee.employee_id}: "
                        f"Attendance={attendance_count} (from {attendance_start_date} to {attendance_end_date}), "
                        f"Earned={total_earned_this_cycle}, "
                        f"CF={carry_forward_from_previous}, "
                        f"Used={leave_balance.total_used_days}, "
                        f"Balance={available_balance}"
                    )
                    
                    # Handle carry forward to next year (only in cycle end month)
                    if is_cycle_end_month:
                        # Calculate what can be carried forward
                        # This is the remaining balance after this month's calculation
                        remaining_balance = available_balance
                        
                        # Apply max carry forward limit
                        carry_forward_amount = min(
                            remaining_balance,
                            earned_leave_policy.max_earned_leave_balance
                        )
                        carry_forward_amount = max(0, carry_forward_amount)
                        
                        # Create or update next year's balance
                        next_cycle_year = cycle_year + 1
                        next_year_balance, next_created = EmployeeLeaveBalance.objects.get_or_create(
                            employee=employee,
                            leave_policy=earned_leave_policy,
                            year=next_cycle_year,
                            defaults={
                                'carry_forward_balance': carry_forward_amount,
                                'total_used_days': 0,
                                'leave_balance': carry_forward_amount
                            }
                        )
                        
                        if not next_created:
                            next_year_balance.carry_forward_balance = carry_forward_amount
                            # Preserve any leaves already used in next year
                            next_year_balance.leave_balance = carry_forward_amount - next_year_balance.total_used_days
                            next_year_balance.save()
                        
                        logger.info(
                            f"Cycle end: Carried forward {carry_forward_amount} days "
                            f"for {employee.employee_id} to cycle year {next_cycle_year}"
                        )
                    
                    processed_count += 1
                    
                except Exception as e:
                    logger.error(f"Error processing employee {employee.employee_id}: {str(e)}", exc_info=True)
                    continue
        
        logger.info(
            f"Completed monthly earned leave accrual. "
            f"Processed {processed_count} employees for company {company_id}"
        )
        
        return {
            'success': True,
            'processed_employees': processed_count,
            'date': str(current_date),
            'company_id': company_id,
            'cycle_year': cycle_year,
            'cycle_start': str(cycle_start_date),
            'cycle_end': str(cycle_end_date),
            'is_cycle_end': is_cycle_end_month,
            'spans_years': cycle_spans_years
        }
        
    except Company.DoesNotExist:
        logger.error(f"Company {company_id} not found")
        return {'success': False, 'error': 'Company not found'}
    except Exception as e:
        logger.error(f"Error processing monthly earned leave accrual: {str(e)}", exc_info=True)
        return {'success': False, 'error': str(e)}