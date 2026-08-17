"""
Repair attendance records that the BioTime sync wrongly de-regularized.

Runs as part of the same deploy that fixes the inverted guard in
``BiotimeService.process_employee_attendance``, so production is corrected by a
plain ``manage.py migrate``.

Unlike a normal data migration this calls into live application code
(``attendance.repair.regularization_repair``) rather than ``apps.get_model``
historical state, because reconstructing a clobbered record needs the workshift and
work-hours rules. That makes it a one-shot pinned to this release: it is written to
be idempotent (already-regularized rows are not candidates), but it must not be
replayed against a future, drifted schema.
"""

from django.db import migrations


def repair(apps, schema_editor):
    from attendance.repair.regularization_repair import repair_regularized_attendance

    repair_regularized_attendance()


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0054_normalize_legacy_attendance_status_values'),
        # The repair reads the live CRUDLog model, so its table must be fully migrated.
        ('audit', '0008_restore_user_display_name'),
    ]

    operations = [
        # Irreversible: the reverse would have to re-corrupt the records.
        migrations.RunPython(repair, migrations.RunPython.noop),
    ]
