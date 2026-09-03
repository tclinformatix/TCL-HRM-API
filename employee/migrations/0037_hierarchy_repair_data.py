"""
Step 2 of 3: make the existing rows satisfy the constraints 0038 is about to add.

Backfills the denormalised `company`, clears self-reporting rows, deactivates
duplicate active rows and marks each employee's lowest surviving level as primary.
Every deactivation writes a CRUDLog row -- a migration that quietly switches off
production reporting lines with no trace is not something anyone should have to
reconstruct later.

Run `manage.py audit_hierarchy_integrity --dry-run` first: it prints exactly what
this will do, using this same code.
"""

from django.db import migrations

from employee.utils.utils_employee_hierarchy.hierarchy_repair import (
    apply_repair_plan,
    build_repair_plan,
    summarise_plan,
)


def repair(apps, schema_editor):
    hierarchy_model = apps.get_model('employee', 'EmployeeReportingHierarchy')
    log_model = apps.get_model('audit', 'CRUDLog')

    plan = build_repair_plan(hierarchy_model)
    apply_repair_plan(hierarchy_model, plan, log_model=log_model)

    summary = summarise_plan(plan)
    if any(summary.values()):
        print(f"\n    hierarchy integrity repair: {summary}")


def unrepair(apps, schema_editor):
    """
    Deliberately a no-op.

    Rolling forward deactivated duplicate rows and set primary flags; rolling back
    cannot know which of those states was original, and guessing would corrupt the
    table in the name of reversibility. The CRUDLog rows written above are the
    record of what changed.
    """


class Migration(migrations.Migration):

    dependencies = [
        ('audit', '0001_initial'),
        ('employee', '0036_hierarchy_fields'),
    ]

    operations = [
        migrations.RunPython(repair, unrepair),
    ]
