from celery import shared_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from django.db.models import Q, Count
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from attendance.models import AttendanceRecord
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
from employee.models import EmployeeBasicInformation
from business_company.models import Company

logger = get_task_logger(__name__)

@shared_task
def process_earned_leave_accrual(company_id):
    try:
        logger.info(f"Starting earned leave accrual processing for company {company_id}")
        company = Company.objects.get(pk=company_id)
        
        earned_leave_policies = CompanyLeavePolicy.objects.filter(
            include_earned_leave=True,
            company=company
        )
        policy = earned_leave_policies.first()
        
        if not earned_leave_policies.exists():
            logger.info("No earned leave policies found")
            return {'success': True, 'message': 'No earned leave policies found', 'processed': 0}
        
        current_date = timezone.now().date()
        current_year = current_date.year
        cycle_start_date = policy.earned_leave_start_date.replace(year=current_year)
        cycle_end_date = policy.earned_leave_end_date.replace(year=current_year)
        
        processed_count = 0

        is_cycle_end = False
        if policy.earned_leave_end_date:
            if (current_date.month == policy.earned_leave_end_date.month and 
                current_date.day >= policy.earned_leave_end_date.day):
                is_cycle_end = True
        
        employees = EmployeeBasicInformation.objects.filter(
            employee_company=policy.company,
            employee_status='Active'
        )
        
        with transaction.atomic():
            for employee in employees:
                # Get or create current year balance
                current_balance, created = EmployeeLeaveBalance.objects.get_or_create(
                    employee=employee,
                    leave_policy=policy,
                    year=current_year,
                    defaults={
                        'total_used_days': 0,
                        'leave_balance': 0,
                        'carry_forward_balance': 0
                    }
                )
                
                # Determine the start date for attendance calculation
                # If new employee (first year), start from joining date
                # Otherwise, start from cycle start date
                previous_year_balance = EmployeeLeaveBalance.objects.filter(
                    employee=employee,
                    leave_policy=policy,
                    year=current_year - 1
                ).first()
                
                if previous_year_balance:
                    # Employee has previous year record, calculate only current cycle
                    attendance_start_date = max(cycle_start_date, employee.employee_joining_date)
                else:
                    # First time employee, calculate from joining date
                    attendance_start_date = employee.employee_joining_date
                
                # Calculate attendance for the current period
                attendance_count = AttendanceRecord.objects.filter(
                    employee=employee,
                    date__gte=attendance_start_date,
                    date__lte=current_date,
                    status__in=['present', 'late']
                ).count()
                
                # Calculate earned leave for this period
                if policy.leave_earned_for_number_of_days and policy.number_of_days:
                    earned_this_period = (attendance_count // policy.number_of_days) * policy.leave_earned_for_number_of_days
                else:
                    earned_this_period = 0
                
                # Get carry forward from previous year
                carry_forward_from_previous = previous_year_balance.carry_forward_balance if previous_year_balance else 0
                
                # Calculate total available balance
                # = carry forward + earned this period - used this year
                total_available = carry_forward_from_previous + earned_this_period - current_balance.total_used_days
                
                # Apply max balance limit
                total_available = min(total_available, policy.max_earned_leave_balance)
                total_available = max(0, total_available)
                
                # Update current year balance
                current_balance.leave_balance = total_available
                if not created and previous_year_balance:
                    current_balance.carry_forward_balance = carry_forward_from_previous
                current_balance.save()
                
                # Handle cycle end - carry forward to next year
                if is_cycle_end:
                    # Unused balance from this year
                    unused_balance = total_available
                    
                    # Carry forward respecting max limit
                    carry_forward = min(unused_balance, policy.max_earned_leave_balance)
                    carry_forward = max(0, carry_forward)
                    
                    next_year = current_year + 1
                    next_year_balance, next_created = EmployeeLeaveBalance.objects.get_or_create(
                        employee=employee,
                        leave_policy=policy,
                        year=next_year,
                        defaults={
                            'carry_forward_balance': carry_forward,
                            'total_used_days': 0,
                            'leave_balance': carry_forward
                        }
                    )
                    
                    if not next_created:
                        next_year_balance.carry_forward_balance = carry_forward
                        next_year_balance.leave_balance = carry_forward - next_year_balance.total_used_days
                        next_year_balance.save()
                    
                    logger.info(f"Cycle end: Carried forward {carry_forward} days for {employee.employee_id}")
                
                processed_count += 1
                logger.info(f"Processed earned leave for {employee.employee_id}: {total_available} days available (CF: {carry_forward_from_previous}, Earned: {earned_this_period}, Used: {current_balance.total_used_days})")
        
        logger.info(f"Completed earned leave accrual processing. Processed {processed_count} employees")
        
        return {
            'success': True,
            'processed_employees': processed_count,
            'date': str(current_date),
            'company_id': company_id
        }
        
    except Exception as e:
        logger.error(f"Error processing earned leave accrual: {str(e)}")
        return {'success': False, 'error': str(e)}