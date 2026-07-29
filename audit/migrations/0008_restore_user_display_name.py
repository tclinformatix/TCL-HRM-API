"""
Restore `audit_crudlog.user_display_name` after it was dropped out from under
migration 0007.

A migration named `0007_drop_orphan_user_display_name` was applied to the
true_test database on 2026-07-29 and its file no longer exists in the tree. It
removed the column that `0007_permission_audit_actions` had added the day
before, while `CRUDLog.user_display_name` stayed on the model — so every read
*and* write of the audit log raised
`ProgrammingError: column audit_crudlog.user_display_name does not exist`,
taking down every viewset that touches `AuditLogMixin`.

This is a repair, not a schema change: 0007 already owns the field in migration
state, so re-declaring it with `AddField` would make the recorded state
inconsistent. The fix is raw, idempotent SQL with no state operations — it is a
no-op on any database where 0007 is still intact (dev, prod), and restores the
column where it is not.
"""
from django.db import migrations


RESTORE_COLUMN = """
ALTER TABLE audit_crudlog
    ADD COLUMN IF NOT EXISTS user_display_name varchar(255) DEFAULT '' NOT NULL;
ALTER TABLE audit_crudlog
    ALTER COLUMN user_display_name DROP DEFAULT;
"""

# The object-history access path added by 0007. Recreated here only if the same
# incident took it with the column.
RESTORE_INDEX = """
CREATE INDEX IF NOT EXISTS audit_object_history_idx
    ON audit_crudlog (model_name, record_id, timestamp DESC);
"""

# The applied-migration row points at a file that no longer exists and records a
# change this migration undoes. Leaving it would silently skip any future
# migration that reuses the name.
CLEAR_GHOST_LEDGER_ROW = """
DELETE FROM django_migrations
    WHERE app = 'audit' AND name = '0007_drop_orphan_user_display_name';
"""


class Migration(migrations.Migration):

    dependencies = [
        ('audit', '0007_permission_audit_actions'),
    ]

    operations = [
        migrations.RunSQL(RESTORE_COLUMN, migrations.RunSQL.noop),
        migrations.RunSQL(RESTORE_INDEX, migrations.RunSQL.noop),
        migrations.RunSQL(CLEAR_GHOST_LEDGER_ROW, migrations.RunSQL.noop),
    ]
