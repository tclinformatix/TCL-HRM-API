"""
Backfill ``working_location`` on payroll records calculated before it was snapshotted.

Nothing recorded where an employee worked at the time, so - as ``0122`` did for the
department and designation - this takes the employee's current working location: the value
every screen was already showing for these records, so nothing on screen changes today.
From here on a record keeps it, and only a recalculation refreshes it.

One UPDATE per table; no record is saved, so nothing else about a record moves.
"""

from django.db import migrations
from django.db.models import OuterRef, Subquery

RECORD_MODELS = ('PayrollRecord', 'PayrollRecordSystemGenerated')


def backfill(apps, schema_editor):
    Employee = apps.get_model('employee', 'EmployeeBasicInformation')
    current = Subquery(
        Employee.objects.filter(pk=OuterRef('employee_id'))
        .values('employee_working_location_id')[:1]
    )
    for model_name in RECORD_MODELS:
        Record = apps.get_model('service_payroll', model_name)
        Record.objects.filter(working_location__isnull=True).update(working_location_id=current)


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0127_payroll_record_working_location'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
