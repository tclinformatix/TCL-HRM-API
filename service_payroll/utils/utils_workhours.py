from attendance.models import AttendanceSettings
from decimal import Decimal,ROUND_HALF_UP
from django.utils import timezone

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

    from service_payroll.models import PayrollSettings
    from service_payroll.utils.utils_payroll.employment_period import (
        get_salary_structure_for_period,
    )
    payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()
    # Must use the same picker as the base salary, otherwise the daily rate
    # driving absent/late deductions can come from a different assignment.
    employee_salary_structure = get_salary_structure_for_period(
        employee, payroll_run.pay_period
    )
    if not employee_salary_structure:
        return {
            'line_items': {
                'line_items': [],
                'total_salary_deduction_due_to_late_and_absent': Decimal('0.00'),
            }
        }
    employee_salary = employee_salary_structure.salary_amount
    line_items = []

    if payroll_settings.use_fixed_30_days:
        total_working_days_in_the_current_month = 30 #according to labor law in BD
    else:
        total_working_days_in_the_current_month = (payroll_run.pay_period.end_date - payroll_run.pay_period.start_date).days + 1

    salary_per_day_this_month = Decimal(employee_salary / total_working_days_in_the_current_month).quantize(Decimal('1'), rounding=ROUND_HALF_UP) if total_working_days_in_the_current_month > 0 else 0

    # Nobody can lose more than a month's pay to not having been there. There was no cap
    # at all before, so a bad absent count (77 days against a 30-day divisor) deducted
    # ~257% of salary and printed "absent for 77 days out of 30 working days".
    # Unpaid days are settled first: they are a fact of the employment dates, whereas
    # absence is a count an operator can correct.
    unpaid_days = min(working_data.get('unpaid_days', 0), total_working_days_in_the_current_month)
    absent_days = max(0, min(
        working_data['days_absent'],
        total_working_days_in_the_current_month - unpaid_days,
    ))

    # Days outside the employment period. Prorated away, not penalised - a mid-month
    # joiner is not an absentee, and the two must stay separately visible on the payslip.
    salary_deducted_for_unpaid_days = Decimal(salary_per_day_this_month * unpaid_days).quantize(Decimal('1'), rounding=ROUND_HALF_UP) if unpaid_days > 0 else 0
    if salary_deducted_for_unpaid_days > 0:
        line_items.append({
            'line_item_type': f'MONTHLY-ATTENDANCE-UNPAID-DAYS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            'description': 'Unpaid Days (Not Employed)',
            'amount': salary_deducted_for_unpaid_days,
            'calculation_type': 'UNPAID_DAYS',
            'explanation': f'Employee was not employed for {unpaid_days} of the {total_working_days_in_the_current_month} days this salary is calculated over',
            'formula': f'{salary_per_day_this_month:.2f} (daily salary) × {unpaid_days} (unpaid days) = {salary_deducted_for_unpaid_days:.2f}',
            'created_at':timezone.now()
        })

    #calculation for absent dats
    salary_deducted_for_absent_days = Decimal(salary_per_day_this_month * absent_days).quantize(Decimal('1'), rounding=ROUND_HALF_UP) if absent_days > 0 else 0
    if salary_deducted_for_absent_days > 0:
        line_items.append({
            'line_item_type': f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            'description': 'Absent Deduction',
            'amount': salary_deducted_for_absent_days,
            'calculation_type': 'ABSENT_DAYS',
            'explanation': f'Employee was absent for {absent_days} days out of the {total_working_days_in_the_current_month} days this salary is calculated over',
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


    total_penalty = Decimal(salary_deducted_for_unpaid_days + salary_deducted_for_absent_days + total_late_penalty).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    return {
        'line_items': {
            'line_items': line_items,
            'total_salary_deduction_due_to_late_and_absent': total_penalty
        }
        
    }
