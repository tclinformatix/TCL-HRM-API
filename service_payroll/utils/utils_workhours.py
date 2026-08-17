from attendance.models import AttendanceSettings
from decimal import Decimal,ROUND_HALF_UP
from business_company.models import Holiday
from django.utils import timezone
from django.db.models import Q
from attendance.models import AttendanceRecord
from datetime import datetime
from employee.models import EmployeeSpecificHoliday

def get_employment_date_range(employee, start_date, end_date):
    """Clamp a date range to the days the employee was actually employed.

    Anything before the joining date, or after the earliest of the termination /
    resignation / retirement dates, is outside employment. Callers must treat
    those days as having no attendance record at all - not as holidays, not as
    leave - so that they fall through to absent.

    Returns (start_date, end_date). If the employee was not employed for any
    part of the range, end_date comes back earlier than start_date, which makes
    every date filter built from it match nothing.
    """
    if isinstance(start_date, datetime):
        start_date = start_date.date()
    if isinstance(end_date, datetime):
        end_date = end_date.date()

    if employee.employee_joining_date and employee.employee_joining_date > start_date:
        start_date = employee.employee_joining_date

    leaving_dates = [
        leaving_date for leaving_date in (
            employee.employee_termination_date,
            employee.employee_resigned_date,
            employee.employee_retired_date,
        ) if leaving_date
    ]
    if leaving_dates:
        employment_end_date = min(leaving_dates)
        if employment_end_date < end_date:
            end_date = employment_end_date

    return start_date, end_date


def get_working_hours_per_month(company):
    try:
        settings = company.attendance_settings
    except AttendanceSettings.DoesNotExist:
        return 0

    # Define working days and hours
    working_days_set = len(set(settings.working_days))
    daily_hours = float(settings.standard_work_hours)
    net_working_hours_in_a_month = working_days_set * 4.345 * daily_hours

    return Decimal(net_working_hours_in_a_month)


def get_employee_salary_for_the_month(employee,working_data,allow_late_penalty,payroll_run):

    from service_payroll.models import EmployeeSalaryStructure,PayrollSettings
    payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()
    employee_salary_structure = EmployeeSalaryStructure.objects.filter(employee=employee).first()
    employee_salary = employee_salary_structure.salary_amount
    line_items = []

    if payroll_settings.use_fixed_30_days:
        total_working_days_in_the_current_month = 30 #according to labor law in BD
    else:
        total_working_days_in_the_current_month = (payroll_run.pay_period.end_date - payroll_run.pay_period.start_date).days + 1

    salary_per_day_this_month = Decimal(employee_salary / total_working_days_in_the_current_month).quantize(Decimal('1'), rounding=ROUND_HALF_UP) if total_working_days_in_the_current_month > 0 else 0

    #calculation for absent dats
    absent_days = working_data['days_absent']
    salary_deducted_for_absent_days = Decimal(salary_per_day_this_month * absent_days).quantize(Decimal('1'), rounding=ROUND_HALF_UP) if absent_days > 0 else 0
    if salary_deducted_for_absent_days > 0:
        line_items.append({
            'line_item_type': f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            'description': 'Absent Deduction',
            'amount': salary_deducted_for_absent_days,
            'calculation_type': 'ABSENT_DAYS',
            'explanation': f'Employee was absent for {absent_days} days out of {total_working_days_in_the_current_month} working days',
            'formula': f'{salary_per_day_this_month:.2f} (daily salary) × {absent_days} (absent days) = {salary_deducted_for_absent_days:.2f}',
            'created_at':timezone.now()
        })

    #calculation for late days
    total_late_penalty = Decimal('0.00')
    if allow_late_penalty:
        late_days = working_data['days_late']
        if late_days > 0:
            penalty_days = int(late_days // payroll_settings.late_days_threshold)
            
            if penalty_days > 0:
                # Calculate penalty amount per day
                penalty_per_day = salary_per_day_this_month * payroll_settings.late_days_amount * (payroll_settings.late_penalty_percentage / 100)

                # Total late penalty
                total_late_penalty = Decimal(penalty_per_day * penalty_days).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

                line_items.append({
                    'line_item_type': f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                    'description': f'Late Deduction',
                    'amount': total_late_penalty,
                    'calculation_type': 'LATE_PENALTY',
                    'explanation': f'Late Days: {late_days} | Threshold: {payroll_settings.late_days_threshold} | Penalty Days: {penalty_days} | Rate: {payroll_settings.late_penalty_percentage}% | Amount: {payroll_settings.late_days_amount}x daily salary',
                    'formula': f'{salary_per_day_this_month:.2f} × {payroll_settings.late_days_amount} × {payroll_settings.late_penalty_percentage}% × {penalty_days} = {total_late_penalty:.2f}',
                    'created_at':timezone.now()
                })


    total_penalty = Decimal(salary_deducted_for_absent_days + total_late_penalty).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    return {
        'line_items': {
            'line_items': line_items,
            'total_salary_deduction_due_to_late_and_absent': total_penalty
        }
        
    }

def get_pay_period_holidays_count(employee, attendance_settings, start_date, end_date):

    # Only the days the employee was actually employed - a holiday falling before
    # joining or after leaving is not his holiday.
    start_date, end_date = get_employment_date_range(employee, start_date, end_date)

    # Get all attendance records with status='holiday' for this employee in the period
    holiday_records = AttendanceRecord.objects.filter(
        employee=employee,
        date__gte=start_date,
        date__lte=end_date,
        status='holiday'
    ).values_list('date', flat=True)
    
    # Get weekly recurring holidays for the employee's location
    weekly_holidays = Holiday.objects.filter(
        company=employee.employee_company,
        is_recurring_weekly=True,
        location=employee.employee_working_location
    )

    try:
        employee_specific_holiday = EmployeeSpecificHoliday.objects.get(employee=employee)
        employee_holiday_days = [day.strip().lower() for day in employee_specific_holiday.holiday_days]
    except EmployeeSpecificHoliday.DoesNotExist:
        employee_holiday_days = []
    
    holiday_count = 0
    
    # Check each holiday date to see if it's a weekly recurring holiday
    for holiday_date in holiday_records:
        day_name = holiday_date.strftime('%A').lower()

        is_company_holiday = False
        is_employee_holiday = False
        
        for holiday in weekly_holidays:
            if holiday.non_working_days:
                non_working_days = [d.strip().lower() for d in holiday.non_working_days.split(',')]
                if day_name in non_working_days:
                    is_company_holiday = True
                    break
        
        if day_name in employee_holiday_days:
            is_employee_holiday = True
        
        if is_company_holiday or is_employee_holiday:
            holiday_count += 1
    
    return holiday_count


def get_other_holidays_count(employee, company, start_date, end_date):
    
    start_date, end_date = get_employment_date_range(employee, start_date, end_date)

    holiday_records = AttendanceRecord.objects.filter(
        employee=employee,
        date__gte=start_date,
        date__lte=end_date,
        status='holiday'
    ).values_list('date', flat=True)
    
    weekly_holidays = Holiday.objects.filter(
        company=employee.employee_company,
        is_recurring_weekly=True,
        location=employee.employee_working_location
    )
    
    holiday_count = 0
    
    for holiday_date in holiday_records:
        day_name = holiday_date.strftime('%A').lower()
        is_weekly_holiday = False
        for holiday in weekly_holidays:
            if holiday.non_working_days:
                non_working_days = [d.strip().lower() for d in holiday.non_working_days.split(',')]
                if day_name in non_working_days:
                    is_weekly_holiday = True
                    break
        if is_weekly_holiday:
            continue
        is_other_holiday = Holiday.objects.filter(
            Q(company=company, location=employee.employee_working_location) & (
                Q(date=holiday_date, end_date__isnull=True, is_recurring_weekly=False) |
                Q(date__lte=holiday_date, end_date__gte=holiday_date, is_recurring_weekly=False) |
                Q(is_recurring_monthly=True, date__day=holiday_date.day) |
                Q(is_recurring_yearly=True, date__day=holiday_date.day, date__month=holiday_date.month)
            )
        ).exists()
        if is_other_holiday:
            holiday_count += 1
    
    return holiday_count