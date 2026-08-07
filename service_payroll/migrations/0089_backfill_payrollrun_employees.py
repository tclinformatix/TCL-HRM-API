"""
Backfill PayrollRun.employees for pre-existing payroll runs, derived from the
employees who already have a PayrollRecord for that run — the new M2M field
didn't exist when those runs were created, so it starts out empty for them.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)


def backfill_payrollrun_employees(apps, schema_editor):
    PayrollRun = apps.get_model('service_payroll', 'PayrollRun')
    PayrollRecord = apps.get_model('service_payroll', 'PayrollRecord')

    runs = PayrollRun.objects.filter(employees__isnull=True).distinct()
    updated = 0

    for run in runs:
        employee_ids = list(
            PayrollRecord.objects.filter(payroll_run=run)
            .values_list('employee_id', flat=True)
            .distinct()
        )
        if employee_ids:
            run.employees.set(employee_ids)
            updated += 1

    logger.info("Backfilled employees for %s payroll run(s).", updated)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0088_payrollrun_employees'),
    ]

    operations = [
        migrations.RunPython(backfill_payrollrun_employees, noop_reverse),
    ]
