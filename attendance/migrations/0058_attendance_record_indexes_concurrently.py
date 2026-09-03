"""
Restore the AttendanceRecord indexes that 0048 removed.

Migration 0047 added four indexes; 0048 removed all four the same day with no stated
reason, leaving the table with nothing but the ``(employee, date)`` unique constraint.
That constraint's index is leading-column ``employee``, so it cannot serve the query
every listing, report and sync actually issues - scoped by ``date`` alone, or by
``date`` plus company. Those became sequential scans over the whole table.

Three of the four are restored here. ``(employee, status)`` is deliberately not: it is
redundant with the unique constraint's index for any query that also knows the
employee, and no current query filters on status without a date.

Built with CREATE INDEX CONCURRENTLY, which is why this migration is ``atomic = False``
- Postgres refuses to build concurrently inside a transaction. The trade-off is that a
failure leaves an INVALID index behind that must be dropped by hand before retrying;
the alternative is an ACCESS EXCLUSIVE lock on the largest table in the schema for the
duration of the build, which would stall the sync and every attendance page with it.
"""

from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ('attendance', '0057_attendancerecomputequeue_biotimepunch_and_more'),
    ]

    operations = [
        AddIndexConcurrently(
            model_name='attendancerecord',
            index=models.Index(fields=['date'], name='attendance_date_idx'),
        ),
        AddIndexConcurrently(
            model_name='attendancerecord',
            index=models.Index(fields=['date', 'status'], name='attendance_date_status_idx'),
        ),
        AddIndexConcurrently(
            model_name='attendancerecord',
            index=models.Index(fields=['is_locked', 'date'], name='attendance_locked_date_idx'),
        ),
    ]
