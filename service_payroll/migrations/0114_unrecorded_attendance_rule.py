"""Make the ``unrecorded`` attendance status a real, configurable rule.

A working day with no attendance record at all is counted as ``days_unrecorded``, and it
used to be *unpriceable* rather than merely free: it was deliberately left out of
``attendance_rules.counts_for_rules``, so no rule could reach it and a pay period the
attendance sync never covered paid a full month's salary on no evidence whatsoever — with
no way for a company to say otherwise.

This adds the status to the rule choices and seeds every company a row **at full pay**, so
nobody's payslip moves: the default reproduces exactly the behaviour the missing rule
provided. What changes is that a company requiring attendance to be recorded before it
will pay for a day can now set that row below 100%.

Seeding reuses ``default_rule_specs`` against the historical model, the way
``0110_seed_attendance_payroll_rules`` does, and skips any company that already has an
``unrecorded`` row so re-running is safe.

The ``payrollpaymentcollection.status`` AlterField below is unrelated pre-existing drift
between that model and its migration state; it is a choices-only no-op that has to be
applied for ``makemigrations`` to come back clean.
"""

from django.db import migrations, models

from service_payroll.utils.utils_payroll.attendance_rules import (
    STATUS_UNRECORDED,
    default_rule_specs,
)


def seed_unrecorded(apps, schema_editor):
    AttendancePayrollRule = apps.get_model('service_payroll', 'AttendancePayrollRule')
    PayrollSettings = apps.get_model('service_payroll', 'PayrollSettings')

    rows = []
    for settings_row in PayrollSettings.objects.all().iterator():
        if AttendancePayrollRule.objects.filter(
            company_id=settings_row.company_id, status=STATUS_UNRECORDED,
        ).exists():
            continue

        # Take the spec from the same function the live code seeds from, so the seeded row
        # cannot drift from the default a newly created company gets.
        spec = next(
            spec for spec in default_rule_specs(settings_row)
            if spec['status'] == STATUS_UNRECORDED
        )
        rows.append(AttendancePayrollRule(company_id=settings_row.company_id, **spec))

    if rows:
        AttendancePayrollRule.objects.bulk_create(rows)


def unseed_unrecorded(apps, schema_editor):
    """Remove the company-wide ``unrecorded`` rows this migration created.

    Location- and department-scoped overrides are left alone: this migration never created
    one, so reversing it must not destroy one. Same reasoning as ``0110``'s ``unseed``.
    """
    AttendancePayrollRule = apps.get_model('service_payroll', 'AttendancePayrollRule')
    AttendancePayrollRule.objects.filter(
        status=STATUS_UNRECORDED, location__isnull=True, department__isnull=True,
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0113_merge_20260909_1600'),
    ]

    operations = [
        migrations.AlterField(
            model_name='attendancepayrollrule',
            name='status',
            field=models.CharField(choices=[('present', 'Present'), ('absent', 'Absent'), ('late', 'Late'), ('half_day', 'Half Day'), ('on_leave', 'On Leave'), ('exchanged_leave', 'Exchanged Leave'), ('holiday', 'Holiday'), ('on_leave_unpaid', 'On Leave (Unpaid)'), ('unrecorded', 'Unrecorded (No Attendance Record)')], max_length=50),
        ),
        migrations.AlterField(
            model_name='payrollpaymentcollection',
            name='status',
            field=models.CharField(choices=[('DRAFT', 'Draft'), ('PENDING', 'Pending Approval'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected'), ('PAID', 'Paid')], default='DRAFT', max_length=20),
        ),
        migrations.RunPython(seed_unrecorded, unseed_unrecorded),
    ]
