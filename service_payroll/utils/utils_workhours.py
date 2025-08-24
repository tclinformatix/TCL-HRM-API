from attendance.models import AttendanceSettings
from decimal import Decimal,ROUND_HALF_UP
from datetime import timedelta
from business_company.models import Holiday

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

def get_working_days_per_month(company, payroll_run):
    try:
        settings = company.attendance_settings
    except AttendanceSettings.DoesNotExist:
        return 0

    start_date = payroll_run.pay_period.start_date
    end_date = payroll_run.pay_period.end_date
    
    working_days = set(settings.working_days)
    total_working_days = 0
    current_date = start_date
    
    while current_date <= end_date:
        day_name = current_date.strftime('%A').lower()
        
        # Check if it's a working day and not a holiday
        if day_name in working_days and not Holiday.is_date_off(company, current_date):
            total_working_days += 1

        current_date += timedelta(days=1)

    return Decimal(total_working_days)

def get_employee_salary_for_the_month(employee,working_data,allow_late_penalty):

    from service_payroll.models import EmployeeSalaryStructure,PayrollSettings
    payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()
    employee_salary_structure = EmployeeSalaryStructure.objects.filter(employee=employee).first()
    employee_salary = employee_salary_structure.salary_amount
    salary_for_the_month = Decimal('0.00')
    line_items = []

    total_working_days_in_the_current_month = working_data['total_working_days']

    salary_per_day_this_month = Decimal(employee_salary / total_working_days_in_the_current_month).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if total_working_days_in_the_current_month > 0 else 0

    #calculation for absent dats
    absent_days = working_data['days_absent']
    salary_deducted_for_absent_days = Decimal(salary_per_day_this_month * absent_days).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if absent_days > 0 else 0
    line_items.append({
        'line_item_type': 'DEDUCTION',
        'description': 'Salary Deduction for Absent Days',
        'amount': salary_deducted_for_absent_days,
        'calculation_type': 'ABSENT_DAYS'
    })

    #calculation for late days
    total_late_penalty = Decimal('0.00')
    if allow_late_penalty:
        late_days = working_data['days_late']
        if late_days > 0:
            penalty_days = int(late_days // payroll_settings.late_days_threshold)
            
            if penalty_days > 0:
                # Calculate penalty amount per day
                penalty_per_day = salary_per_day_this_month * (payroll_settings.late_penalty_percentage / 100)

                # Total late penalty
                total_late_penalty = Decimal(penalty_per_day * penalty_days).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

                line_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': f'Late Penalty: {late_days} late days → {penalty_days} day(s) × {payroll_settings.late_penalty_percentage}% deduction',
                    'amount': total_late_penalty,
                    'calculation_type': 'LATE_PENALTY',
                    'calculation_details': {
                        'total_late_days': late_days,
                        'threshold': payroll_settings.late_days_threshold,
                        'penalty_days': penalty_days,
                        'penalty_percentage': Decimal(payroll_settings.late_penalty_percentage),
                        'daily_salary': Decimal(salary_per_day_this_month),
                        'penalty_per_day': Decimal(penalty_per_day)
                    }
                })

    salary_for_the_month = Decimal(employee_salary - salary_deducted_for_absent_days - total_late_penalty).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    return {
        'salary_for_the_month': salary_for_the_month,
        'line_items': {
            'line_items': line_items,
            'total_salary_deduction_due_to_late_and_absent': Decimal(salary_deducted_for_absent_days + total_late_penalty).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        }
        
    }
