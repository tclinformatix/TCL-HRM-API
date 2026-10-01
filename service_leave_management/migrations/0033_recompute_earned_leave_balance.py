"""
Recompute this year's earned leave balances.

Until EmployeeLeaveBalance.save() started charging used days to an earned leave
row, a day taken between two monthly accruals raised total_used_days but left
leave_balance untouched, so employees could book more earned leave than they had
(e.g. 9 earned, 9 used, still 9 available). This brings every current-year earned
leave row back to what the monthly accrual would compute -- carry forward plus
leave earned from attendance, less days used -- and also keeps the days already
paid out through approved encashments deducted.
"""
from datetime import date

from django.db import migrations
from django.utils import timezone


def recompute_earned_leave_balances(apps, schema_editor):
    EmployeeLeaveBalance = apps.get_model('service_leave_management', 'EmployeeLeaveBalance')
    EncashmentRequest = apps.get_model('service_leave_management', 'EncashmentRequest')
    AttendanceRecord = apps.get_model('attendance', 'AttendanceRecord')

    today = timezone.now().date()
    year = today.year
    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)

    balances = EmployeeLeaveBalance.objects.filter(
        year=year,
        leave_policy__include_earned_leave=True,
        leave_policy__is_active=True,
        employee__employee_status='Active',
    ).select_related('employee', 'leave_policy')

    for balance in balances:
        employee = balance.employee
        policy = balance.leave_policy

        join_date = employee.employee_joining_date
        if not join_date or join_date > today:
            continue

        attendance_start = max(join_date, year_start)
        attendance_end = min(today, year_end)
        if employee.employee_termination_date and employee.employee_termination_date < attendance_end:
            attendance_end = employee.employee_termination_date

        earned = 0
        if attendance_start <= attendance_end and policy.number_of_days and policy.leave_earned_for_number_of_days:
            attendance_count = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[attendance_start, attendance_end],
                status__in=['present', 'late'],
            ).count()
            earned = (attendance_count // policy.number_of_days) * policy.leave_earned_for_number_of_days

        encashed = sum(EncashmentRequest.objects.filter(
            employee=employee, status='Approved', created_at__year=year,
        ).values_list('number_of_days_requested', flat=True))

        available = balance.carry_forward_balance + earned - balance.total_used_days - encashed
        if policy.max_earned_leave_balance and policy.max_earned_leave_balance > 0:
            available = max(0, min(available, policy.max_earned_leave_balance))

        if available != balance.leave_balance:
            # update() rather than save(): the historical model has no custom save, and
            # this must not touch anything but the balance itself.
            EmployeeLeaveBalance.objects.filter(pk=balance.pk).update(leave_balance=available)


class Migration(migrations.Migration):

    dependencies = [
        ('service_leave_management', '0032_encashment_erp_signatory'),
        ('attendance', '0059_attendancerecomputerun_and_more'),
    ]

    operations = [
        migrations.RunPython(recompute_earned_leave_balances, migrations.RunPython.noop),
    ]
