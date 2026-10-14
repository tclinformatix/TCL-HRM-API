"""
An advance against a salary that has already been paid.

A salary advance is money handed over ahead of the employee's pay for a period. Once their
payroll for that period has been disbursed, the advance has nothing left to be ahead of:
approving it, or paying it out, would put the same month's money in their hands twice.

The period is the advance's ``recovery_start_period`` and, for an advance imported from
Emergency Advance & Early Payouts, the pay period that record was raised for. "Paid" is the
employee's own record — runs are cut per location — read the way
``utils_emergency_advance_payout.resolution.employee_record_for_period`` reads it, so both screens agree.
"""


def salary_paid_reason(advance):
    """Why ``advance`` can no longer be approved or disbursed, or ``None`` if it still can."""
    from service_payroll.models import EmergencyAdvancePayout
    from service_payroll.utils.utils_emergency_advance_payout.resolution import (
        employee_record_for_period,
    )

    periods = [advance.recovery_start_period]
    source = (
        EmergencyAdvancePayout.objects.select_related('pay_period')
        .filter(salary_advance=advance).first()
    )
    if source and source.pay_period_id != advance.recovery_start_period_id:
        periods.append(source.pay_period)

    for period in periods:
        record = employee_record_for_period(advance.employee, period)
        if record and (record.is_paid or record.payroll_run.status == 'PAID'):
            return (
                f"{advance.employee.employee_full_name()}'s salary for {period.period_name} "
                f"has already been disbursed, so this salary advance can no longer be "
                f"approved or disbursed."
            )
    return None
