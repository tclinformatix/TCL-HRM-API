"""
Move earned leave onto a running balance and repair last year's carry forward.

The accrual used to rebuild leave_balance from the year's totals every night, which
handed back days earned while an employee sat at the cap as soon as they took leave.
It now credits only what was earned since the previous run, measured against the new
earned_days column, so that column has to be filled in for the rows already there.

The accrual also never ran in December 2025 (see 0034), so 2025 balances stopped on
27 December and 2026 carried those short figures forward. For active employees this
rebuilds last year's and this year's rows from attendance -- carry forward + earned
(capped) - used - encashed -- and carries last year's leftover into this year. Nobody
had reached the cap when this was written, so rebuilding from totals is exact.

Employees who are not active are not processed by the accrual; their balances are
left as they are and earned_days is set to what those balances already include.
"""
from datetime import date

from django.db import migrations, models
from django.utils import timezone


def earned_in_year(AttendanceRecord, employee, policy, year, upto):
    if not (policy.number_of_days and policy.leave_earned_for_number_of_days):
        return 0
    start = max(employee.employee_joining_date, date(year, 1, 1))
    end = min(upto, date(year, 12, 31))
    if employee.employee_termination_date and employee.employee_termination_date < end:
        end = employee.employee_termination_date
    if start > end:
        return 0
    count = AttendanceRecord.objects.filter(
        employee=employee, date__range=[start, end], status__in=['present', 'late'],
    ).count()
    return (count // policy.number_of_days) * policy.leave_earned_for_number_of_days


def fix_earned_leave_balances(apps, schema_editor):
    """Returns the changes made, as (employee_id, year, field, before, after), for review."""
    CompanyLeavePolicy = apps.get_model('service_leave_management', 'CompanyLeavePolicy')
    EmployeeLeaveBalance = apps.get_model('service_leave_management', 'EmployeeLeaveBalance')
    EncashmentRequest = apps.get_model('service_leave_management', 'EncashmentRequest')
    EmployeeBasicInformation = apps.get_model('employee', 'EmployeeBasicInformation')
    AttendanceRecord = apps.get_model('attendance', 'AttendanceRecord')

    today = timezone.localdate()
    this_year, last_year = today.year, today.year - 1
    changes = []

    def encashed(employee, year):
        return sum(EncashmentRequest.objects.filter(
            employee=employee, status='Approved', created_at__year=year,
        ).values_list('number_of_days_requested', flat=True))

    def store(row, employee, **values):
        for field, value in values.items():
            before = getattr(row, field)
            if before != value:
                changes.append((employee.employee_id, row.year, field, before, value))
                setattr(row, field, value)
        # update() rather than save(): the historical model has no custom save.
        EmployeeLeaveBalance.objects.filter(pk=row.pk).update(**values)

    for policy in CompanyLeavePolicy.objects.filter(include_earned_leave=True, is_active=True):
        cap = policy.max_earned_leave_balance if policy.max_earned_leave_balance and policy.max_earned_leave_balance > 0 else None

        def capped(value):
            return min(value, cap) if cap is not None else value

        rows = EmployeeLeaveBalance.objects.filter(leave_policy=policy, year__in=[last_year, this_year])
        employee_ids = set(rows.values_list('employee_id', flat=True))

        for employee in EmployeeBasicInformation.objects.filter(pk__in=employee_ids):
            employee_rows = {row.year: row for row in rows.filter(employee=employee)}

            if employee.employee_status != 'Active' or not employee.employee_joining_date:
                for row in employee_rows.values():
                    already_in = row.leave_balance - row.carry_forward_balance + row.total_used_days + encashed(employee, row.year)
                    store(row, employee, earned_days=max(0, already_in))
                continue

            previous = employee_rows.get(last_year)
            current = employee_rows.get(this_year)

            earned_last_year = earned_in_year(AttendanceRecord, employee, policy, last_year, today)
            if previous is None and current is not None and earned_last_year:
                # Never opened, so nothing was carried. Any earned leave approved for
                # that year would have opened it, so nothing was used either.
                previous = EmployeeLeaveBalance.objects.create(
                    employee=employee, leave_policy=policy, year=last_year,
                    total_used_days=0, leave_balance=0, carry_forward_balance=0,
                )
                changes.append((employee.employee_id, last_year, 'row', None, 'created'))

            if previous is not None:
                store(previous, employee,
                      earned_days=earned_last_year,
                      leave_balance=capped(previous.carry_forward_balance + earned_last_year)
                      - previous.total_used_days - encashed(employee, last_year))

            if current is not None:
                carried = capped(max(0, previous.leave_balance)) if previous is not None else current.carry_forward_balance
                earned_this_year = earned_in_year(AttendanceRecord, employee, policy, this_year, today)
                store(current, employee,
                      carry_forward_balance=carried,
                      earned_days=earned_this_year,
                      leave_balance=capped(carried + earned_this_year)
                      - current.total_used_days - encashed(employee, this_year))

    return changes


class Migration(migrations.Migration):

    dependencies = [
        ('service_leave_management', '0034_schedule_earned_leave_accrual'),
    ]

    operations = [
        migrations.AddField(
            model_name='employeeleavebalance',
            name='earned_days',
            field=models.IntegerField(default=0, help_text='Earned leave: days earned from attendance so far this year, before the cap. The accrual credits only the increase over this.'),
        ),
        migrations.RunPython(fix_earned_leave_balances, migrations.RunPython.noop),
    ]
