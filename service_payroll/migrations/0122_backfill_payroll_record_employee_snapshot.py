"""
Backfill the employee snapshot on payroll records calculated before it existed.

History is not recoverable in general — nothing recorded where an employee was paid at the
time — so this takes the best evidence available:

* ``payroll_location``: a run that covers exactly one location could only have held people
  paid against it (eligibility filters on the payroll location), so that location is exact.
  Otherwise the employee's current salary location, else working location — the value every
  screen was already showing for these records.
* ``department`` / ``designation``: the employee's current values, likewise what was shown.

Records calculated from now on snapshot these themselves; a recalculation refreshes them.
"""

from django.db import migrations
from django.db.models import Count, F, OuterRef, Subquery
from django.db.models.functions import Coalesce

RECORD_MODELS = ('PayrollRecord', 'PayrollRecordSystemGenerated')


def backfill(apps, schema_editor):
    Employee = apps.get_model('employee', 'EmployeeBasicInformation')
    PayrollRun = apps.get_model('service_payroll', 'PayrollRun')

    def employee_value(expression):
        return Subquery(
            Employee.objects.filter(pk=OuterRef('employee_id'))
            .annotate(value=expression).values('value')[:1]
        )

    single_location_run_ids = (
        PayrollRun.objects
        .annotate(location_count=Count('location'))
        .filter(location_count=1)
        .values_list('pk', flat=True)
    )
    single_location_runs = dict(
        PayrollRun.location.through.objects
        .filter(payrollrun_id__in=list(single_location_run_ids))
        .values_list('payrollrun_id', 'companylocation_id')
    )

    for model_name in RECORD_MODELS:
        Record = apps.get_model('service_payroll', model_name)
        Record.objects.update(
            department=employee_value(F('employee_department')),
            designation=employee_value(F('employee_designation')),
            payroll_location=employee_value(
                Coalesce('employee_salary_location', 'employee_working_location')),
        )
        by_location = {}
        for run_id, location_id in single_location_runs.items():
            by_location.setdefault(location_id, []).append(run_id)
        for location_id, run_ids in by_location.items():
            Record.objects.filter(payroll_run_id__in=run_ids).update(
                payroll_location_id=location_id)


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0121_payroll_record_employee_snapshot'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
