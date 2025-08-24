
from attendance.models import AttendanceSettings
from decimal import Decimal


def get_working_hours_per_month(company, payroll_run=None):
    try:
        settings = company.attendance_settings
    except AttendanceSettings.DoesNotExist:
        return 0

    daily_hours = float(settings.standard_work_hours)
    
    # If no payroll_run provided, use old calculation
    if not payroll_run:
        working_days_set = len(set(settings.working_days))
        net_working_hours_in_a_month = working_days_set * 4.345 * daily_hours
        return Decimal(net_working_hours_in_a_month)
    
    # Use actual dates from payroll_run pay period
    from datetime import timedelta
    from business_company.models import Holiday
    
    start_date = payroll_run.pay_period.start_date
    end_date = payroll_run.pay_period.end_date
    
    working_days = set(settings.working_days)
    total_working_hours = 0
    current_date = start_date
    
    while current_date <= end_date:
        day_name = current_date.strftime('%A').lower()
        
        # Check if it's a working day and not a holiday
        if day_name in working_days and not Holiday.is_date_off(company, current_date):
            total_working_hours += daily_hours
            
        current_date += timedelta(days=1)
    
    return Decimal(total_working_hours)