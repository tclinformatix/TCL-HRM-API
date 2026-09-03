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
    # The drift this migration's docstring warned about has since happened: later
    # migrations added columns to AttendanceRecord, so the live model selects columns
    # that do not exist yet at *this* point in the sequence. On a database being built
    # from scratch - every test run, every new environment - that is a hard failure.
    #
    # A fresh database has nothing to repair, by definition: the corruption this fixes
    # was written by a sync that never ran there. So check emptiness through the
    # historical model, which is schema-correct at this point, and only drop into live
    # code when there is real data to repair. Every database that actually held the
    # damaged rows applied this migration long ago.
    AttendanceRecord = apps.get_model('attendance', 'AttendanceRecord')
    if not AttendanceRecord.objects.exists():
        return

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
