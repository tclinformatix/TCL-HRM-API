from attendance.models import AttendanceSettings, AttendanceStatus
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


def get_employee_salary_for_the_month(employee,working_data,allow_late_penalty,payroll_run,
                                      rule_cache=None, salary_override=None):
    """
    What this employee's attendance costs them this pay period, as line items.

    Two things happen here, and they are different in kind:

    * **Proration.** ``unpaid_days`` are the working days in the period the employee
      was not employed for. They are not a penalty and never were - a mid-month
      joiner is not an absentee - so they are settled first and stay a line item of
      their own.
    * **Attendance rules.** Everything else is priced by
      :mod:`service_payroll.utils.utils_payroll.attendance_rules` from the company's
      configured ``AttendancePayrollRule`` rows. Until those existed this function
      knew three things: absence cost a full day, lateness read four columns off
      ``PayrollSettings``, and every other status - half day included - was free,
      because ``days_present`` is a remainder and anything without an explicit
      deduction fell into it.

    The signature is unchanged, deliberately: both callers in ``utils_payroll`` and
    the regression tests pass positionally, and ``allow_late_penalty`` is still
    honoured as a kill switch over the resolved late rule. ``rule_cache`` is an
    optional dict a caller looping over many employees can pass to collapse the rule
    lookup to one query per distinct company/location/department.

    ``working_data`` is read defensively throughout - the record-update path and the
    tests both call this with partial dicts.

    ``salary_override`` is the monthly salary to price against instead of the salary
    structure's - the record-update path passes the base salary an operator may have
    edited on the sheet, so the daily rate follows it.

    The result also carries ``earned``: :func:`attendance_rules.earned_pay` - the salary
    the attendance earned, the unpaid days for display, and the penalties to deduct. That
    is what payroll uses now; ``line_items`` keeps its old shape (every shortfall as a
    deduction from the full salary) for the callers that still read it.
    """

    from service_payroll.models import PayrollSettings
    from service_payroll.utils.utils_payroll import attendance_rules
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
    employee_salary = (Decimal(str(salary_override)) if salary_override is not None
                       else employee_salary_structure.salary_amount)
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
    #
    # The cap now covers the *combined* attendance deduction rather than absence alone.
    # It never did before, so a company running a late penalty alongside near-total
    # absence could still deduct more than a month's salary - the absence was clamped
    # and the penalty was then added on top of the clamp.
    unpaid_days = min(working_data.get('unpaid_days', 0), total_working_days_in_the_current_month)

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

    # Whatever the month's divisor has left after proration is all the attendance rules
    # may take between them. Expressed as days x the daily rate rather than as the
    # salary itself, so it stays identical to the old day-count clamp
    # (`min(days_absent, total_days - unpaid_days)`) under a salary that does not
    # divide evenly.
    #
    # ...but never more than the salary actually being paid. `salary_per_day_this_month` is
    # rounded to whole taka, so days x rate overshoots the real salary by up to half the
    # divisor - 767 x 30 = 23,010 against a salary of 23,000. That was unreachable in
    # practice while only absence and lateness could fill the budget; once the `unrecorded`
    # rule can bill an entire month at once it is the *normal* case for a period with no
    # attendance imported, and a payslip is not allowed to show a deduction larger than the
    # pay it is deducted from. Net salary was already clamped at zero, so this changes no
    # take-home figure - it stops the total from claiming more than it took.
    remaining_budget = max(
        Decimal('0.00'),
        min(
            Decimal(salary_per_day_this_month)
            * (total_working_days_in_the_current_month - unpaid_days),
            Decimal(employee_salary) - Decimal(salary_deducted_for_unpaid_days),
        ),
    )

    location, department = attendance_rules.scope_for_employee(employee)
    rules = attendance_rules.resolve_rules(
        employee.employee_company, location, department,
        payroll_run.pay_period.start_date, cache=rule_cache,
    )

    # The legacy kill switch. `allow_late_penalty` used to gate the late branch of this
    # function outright, and both callers still pass it, so it keeps that meaning: off
    # means no late penalty regardless of what the rule says.
    if not allow_late_penalty:
        rules = {status: rule for status, rule in rules.items()
                 if status != AttendanceStatus.LATE}

    rule_line_items = attendance_rules.build_attendance_line_items(
        salary_per_day_this_month, working_data, rules, payroll_run.pay_period,
        budget=remaining_budget,
    )
    line_items.extend(rule_line_items)

    total_penalty = Decimal(
        salary_deducted_for_unpaid_days
        + sum((item['amount'] for item in rule_line_items), Decimal('0.00'))
    ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    return {
        'line_items': {
            'line_items': line_items,
            'total_salary_deduction_due_to_late_and_absent': total_penalty
        },
        'earned': attendance_rules.earned_pay(
            employee_salary, salary_per_day_this_month, working_data, rules,
            payroll_run.pay_period, unpaid_days=unpaid_days,
        ),
    }
