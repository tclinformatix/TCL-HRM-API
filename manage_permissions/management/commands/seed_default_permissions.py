"""
Keep the default employee role equal to `DEFAULT_PERMISSION_SET`, and held by
every active employee.

    python manage.py seed_default_permissions                   # dry run
    python manage.py seed_default_permissions --apply
    python manage.py seed_default_permissions --apply --skip-backfill

Idempotent: a second `--apply` reports nothing to do. Each change it makes is a
`PermissionBulkOperation`, so it can be undone from the Default Permissions page
like any other bulk change. Safe to re-run after a data restore.

Run `sync_menu_features --apply` and `sync_permissions --apply` first — a pair
that has no Permission row yet is reported as not grantable and skipped.
"""
from manage_permissions.management.base import ReportingCommand
from manage_permissions.constants import DEFAULT_EMPLOYEE_ROLE
from manage_permissions.utils.util_default_permissions import (
    active_employees,
    employees_missing_default,
    get_default_role,
    plan_default_role_sync,
    seed_default_role,
)
from manage_permissions.utils.util_permission_audit import PermissionAuditService


class Command(ReportingCommand):
    help = "Synchronise the default employee role with DEFAULT_PERMISSION_SET and back-fill it."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the changes (default is a dry run).')
        parser.add_argument('--skip-backfill', action='store_true',
                            help='Only synchronise the role; do not assign it to employees who lack it.')

    def handle(self, *args, **options):
        role = get_default_role()
        plan = plan_default_role_sync(role)
        missing = employees_missing_default(role).count() if role else active_employees().count()

        lines = [('MIGRATE_HEADING', f"Default employee role: {DEFAULT_EMPLOYEE_ROLE}")]
        if role is None:
            lines.append(('WARNING', '  Role does not exist — it will be created as a system role.'))
        elif not role.is_system_role:
            lines.append(('WARNING', '  Role is not a system role yet — it will be protected.'))
        else:
            lines.append((None, '  Role exists and is a system role.'))

        lines.append((None, f"  Unchanged permissions: {plan['unchanged']}"))
        lines += self._pairs('SUCCESS', 'To add', plan['to_add'])
        lines += self._pairs('WARNING', 'To remove', plan['to_remove'])
        lines += self._pairs('ERROR', 'Not grantable (no Permission row — run sync_permissions)',
                             plan['not_grantable'])
        if not options['skip_backfill']:
            lines.append(('SUCCESS' if missing else None,
                          f"  Active employees without the role: {missing}"))

        if not options['apply']:
            lines.append(('NOTICE', 'Dry run — nothing written. Re-run with --apply.'))
            self.write_report(lines)
            return

        result = seed_default_role(backfill=not options['skip_backfill'])
        for operation in (result['sync_operation'], result['backfill_operation']):
            if operation is not None:
                PermissionAuditService.log_bulk_operation(None, operation)
                lines.append(('SUCCESS', f"  Recorded operation #{operation.pk}: "
                                         f"{operation.get_operation_display()} {operation.summary.get('subjects', '')}"))

        if result['sync_operation'] is None and result['backfill_operation'] is None:
            lines.append(('SUCCESS', 'Nothing to do — the default role is already in sync.'))
        else:
            lines.append(('SUCCESS', 'Applied.'))
        self.write_report(lines)

    @staticmethod
    def _pairs(style, title, pairs):
        if not pairs:
            return [(None, f"  {title}: none")]
        return [(style, f"  {title}: {len(pairs)}")] + [
            (None, f"    {feature}:{action}") for feature, action in pairs
        ]
