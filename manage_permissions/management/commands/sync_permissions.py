"""
Create Actions and Permission rows from this service's decorator registry.

Single-source entry point kept for debugging one half of the picture. For
normal operation use `reconcile_permissions`, which also pulls the menu and
every sibling service's registry and writes them in dependency order — this
command deliberately does not create Feature rows, so a decorator naming a
feature the menu has not declared is reported as an orphan rather than fixed.

    python manage.py sync_permissions                 # report drift
    python manage.py sync_permissions --apply
    python manage.py sync_permissions --report=json
"""
import json

from manage_permissions.management.base import ReportingCommand

from manage_permissions import reconcile, sources
from manage_permissions.utils.util_permission_audit import PermissionAuditService


class Command(ReportingCommand):
    help = ("Create Actions and Permission rows from the @require_permission registry. "
            "See `reconcile_permissions` for the full picture.")

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write changes. Without this the command only reports.')
        parser.add_argument('--report', choices=['text', 'json'], default='text')
        parser.add_argument('--companies', choices=['none', 'all'], default='none',
                            help="Company scope for newly created permissions. "
                                 "'none' leaves them unscoped (grant-time concern).")
        parser.add_argument('--prune-orphan-actions', action='store_true',
                            help='Not available here — needs every source. Use reconcile_permissions.')

    def handle(self, *args, **options):
        if options['prune_orphan_actions']:
            self.stderr.write(self.style.ERROR(
                "--prune-orphan-actions needs every source to be read, and this command "
                "reads only this service's decorators. Use `reconcile_permissions "
                "--prune-orphan-actions` instead."))
            raise SystemExit(2)

        # Stored snapshots come along so sibling services' verbs are not
        # mistaken for unused, even though this run does not fetch them.
        snapshots = [sources.local_registry()] + sources.stored_snapshots()
        plan = reconcile.collect(snapshots, exhaustive=False)

        # Features are the menu's and each service's business, not this
        # command's — drop them so `apply` cannot create one from a decorator.
        plan.features = {}
        drift = reconcile.analyse(plan)

        applied = None
        if options['apply']:
            applied = reconcile.apply(
                plan, drift, company_ids=self._company_ids(options),
            )
            PermissionAuditService.log_registry_sync(
                request=None,
                source='sync_permissions',
                created_actions=applied['actions_created'],
                created_permissions=applied['permissions_created'],
                orphans=drift.orphan_features,
            )

        if options['report'] == 'json':
            self.stdout.write(json.dumps({
                'orphan_features': drift.orphan_features,
                'missing_actions': drift.missing_actions,
                'not_grantable': [f"{f}:{a}" for f, a in drift.not_grantable],
                'applied': applied,
            }, indent=2, default=str))
        else:
            for style, line in reconcile.format_report(plan, drift, applied):
                self.stdout.write(self._styled(style, line))

    def _company_ids(self, options):
        if options['companies'] != 'all':
            return None
        from business_company.models import Company
        return list(Company.objects.values_list('id', flat=True))
