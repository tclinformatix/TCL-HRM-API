"""
Re-normalise attendance status values to the canonical underscore spellings.

Migrations 0050/0051 already did this once, but several writers (the BioTime sync,
the leave rollout) kept emitting the legacy space-separated spellings afterwards and
re-polluted the table. Those writers now go through ``AttendanceStatus``; this
migration cleans up what they wrote in the meantime.
"""

from django.db import migrations

LEGACY_MAP = {
    'on leave': 'on_leave',
    'half day': 'half_day',
    'exchanged leave': 'exchanged_leave',
}

REGULARIZATION_STATUS_FIELDS = (
    'requested_status',
    'approved_requested_status',
    'current_status',
)


def normalize(apps, schema_editor):
    AttendanceRecord = apps.get_model('attendance', 'AttendanceRecord')
    AttendanceRegularizationRequest = apps.get_model('attendance', 'AttendanceRegularizationRequest')

    for legacy, canonical in LEGACY_MAP.items():
        AttendanceRecord.objects.filter(status=legacy).update(status=canonical)
        for field in REGULARIZATION_STATUS_FIELDS:
            AttendanceRegularizationRequest.objects.filter(**{field: legacy}).update(**{field: canonical})


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0053_attendanceregularizationrequest_current_check_in_time_and_more'),
    ]

    operations = [
        # Irreversible by design: reintroducing the legacy spellings would recreate
        # the very inconsistency this fixes.
        migrations.RunPython(normalize, migrations.RunPython.noop),
    ]
