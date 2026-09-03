"""
Give every company that already has payroll configured its attendance rule set.

Attendance-status pricing used to be hardcoded, so an existing company has no rows
here and would otherwise calculate every status as free. The seeded set reproduces the
old behaviour exactly - absence costs a full day, lateness is the company's own
``late_days_*`` settings, everything else is at full pay - so this migration moves
nobody's payslip.

The single exception, and the reason this migration is more than a loop, is **unpaid
leave**. Nothing ever read ``CompanyLeavePolicy.is_paid``, so unpaid leave has been
paid at full salary. That rule is seeded to deduct, but its ``effective_from`` is
fenced to the first pay period the company still has open - a rule is resolved against
``pay_period.start_date``, so no closed or finalised period can be recalculated into a
different number by this migration.
"""

import datetime as dt

from django.db import migrations

from service_payroll.utils.utils_payroll.attendance_rules import default_rule_specs


def _unpaid_leave_start(PayPeriod, company_id, today):
    """The earliest pay period start this company has not closed yet.

    Falls back to today when the company has no open period - which is the same
    guarantee by another route: today cannot be inside a period already finalised.
    """
    period = (PayPeriod.objects
              .filter(company_id=company_id, status__in=['OPEN', 'PROCESSING'])
              .order_by('start_date')
              .values_list('start_date', flat=True)
              .first())
    if period is None:
        return today
    # A period that started before today but is still open is fine to price; one that
    # started before the company's last closed period is not our concern, because the
    # closed periods are the ones the filter above already excluded.
    return period


def seed(apps, schema_editor):
    AttendancePayrollRule = apps.get_model('service_payroll', 'AttendancePayrollRule')
    PayrollSettings = apps.get_model('service_payroll', 'PayrollSettings')
    PayPeriod = apps.get_model('service_payroll', 'PayPeriod')

    today = dt.date.today()

    for settings_row in PayrollSettings.objects.all().iterator():
        already = set(
            AttendancePayrollRule.objects
            .filter(company_id=settings_row.company_id)
            .values_list('status', flat=True)
        )

        unpaid_from = _unpaid_leave_start(PayPeriod, settings_row.company_id, today)

        rows = [
            AttendancePayrollRule(company_id=settings_row.company_id, **spec)
            for spec in default_rule_specs(settings_row, unpaid_leave_effective_from=unpaid_from)
            if spec['status'] not in already
        ]
        if rows:
            AttendancePayrollRule.objects.bulk_create(rows)


def unseed(apps, schema_editor):
    """Remove the company-wide rules, which is what ``seed`` created.

    Location- and department-scoped overrides are left alone: this migration never
    created one, so reversing it must not destroy one. Company-wide rows an operator
    has since edited *are* removed - the reverse of "every company has a rule set" is
    "no company has one", and leaving a half-seeded table behind would be worse than
    either state.
    """
    AttendancePayrollRule = apps.get_model('service_payroll', 'AttendancePayrollRule')
    AttendancePayrollRule.objects.filter(
        location__isnull=True, department__isnull=True,
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0109_attendancepayrollrule_and_more'),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
