"""
Make everything the code enforces actually grantable — in one command.

This replaces a four-step sequence that spanned two repositories and had to be
run in the right order:

    npm run export:menu                                       # SITE
    manage.py sync_menu_features --file=... --apply           # HRM
    manage.py export_permission_registry --apply              # ERP
    manage.py sync_permissions --apply                        # HRM

The order mattered because a (feature, action) pair whose Feature row did not
exist yet was silently skipped, so getting it wrong produced a quietly
incomplete result. Here every source is gathered first and written in one
transaction, so ordering is no longer something anyone has to know.

    python manage.py reconcile_permissions                 # report, write nothing
    python manage.py reconcile_permissions --apply
    python manage.py reconcile_permissions --check         # exit 1 if anything is ungrantable
    python manage.py reconcile_permissions --menu-file=menu.json --skip-services
    python manage.py reconcile_permissions --retire-undeclared          # list features nothing uses
    python manage.py reconcile_permissions --retire-undeclared --apply  # and switch them off
"""
import json

from manage_permissions.management.base import ReportingCommand

from manage_permissions import reconcile, sources
from manage_permissions.utils.util_permission_audit import PermissionAuditService


class Command(ReportingCommand):
    help = ("Reconcile Feature/Action/Permission rows against the menu, this service's "
            "decorators and every sibling service's registry.")

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write changes. Without this the command only reports.')
        parser.add_argument('--check', action='store_true',
                            help='Exit 1 if anything the code enforces is not grantable. Implies a dry run.')
        parser.add_argument('--report', choices=['text', 'json'], default='text')
        parser.add_argument('--verbose', action='store_true',
                            help='Also list unused actions and undeclared features.')

        parser.add_argument('--undeclared', action='store_true',
                            help='Also list permission rows no source declares, with who holds '
                                 'them. Report only: nothing is removed.')

        parser.add_argument('--menu-file',
                            help='Read the menu tree from a file instead of the SITE.')
        parser.add_argument('--skip-menu', action='store_true')
        parser.add_argument('--skip-services', action='store_true',
                            help='Do not contact sibling services; use stored snapshots.')
        parser.add_argument('--service', action='append', dest='only_services',
                            help='Limit to these sibling services. Repeatable.')
        parser.add_argument('--max-snapshot-age', type=int, default=None, metavar='DAYS',
                            help='Warn when a stored snapshot is older than this (default 30, 0 disables).')

        parser.add_argument('--force-reparent', action='store_true',
                            help='Allow moving an existing feature to a new parent.')
        parser.add_argument('--no-relabel', action='store_true',
                            help='Leave existing feature labels alone.')
        parser.add_argument('--companies', choices=['none', 'all'], default='none',
                            help="Company scope for newly created permissions.")
        parser.add_argument('--prune-orphan-actions', action='store_true',
                            help='Deactivate actions no source requires. Safe now that every '
                                 'service is consulted, but still opt-in.')

        parser.add_argument('--retire-undeclared', action='store_true',
                            help='Switch off features no source declares any more. Nothing is '
                                 'deleted. Lists them without --apply, and refuses to run unless '
                                 'every source was read.')

    def handle(self, *args, **options):
        max_age = sources.max_age_from_days(options['max_snapshot_age'])

        snapshots = sources.collect_all(
            menu_file=options['menu_file'],
            skip_menu=options['skip_menu'],
            skip_services=options['skip_services'],
            only_services=set(options['only_services'] or []) or None,
            max_age=max_age,
        )

        # Skipping a source makes the run partial, so "nothing requires this"
        # stops being answerable and is suppressed rather than guessed at.
        partial = bool(options['skip_menu'] or options['skip_services'] or options['only_services'])
        plan = reconcile.collect(snapshots, exhaustive=not partial)
        drift = reconcile.analyse(plan, max_snapshot_age=max_age)

        if options['prune_orphan_actions'] and not plan.complete:
            self.stderr.write(self.style.ERROR(
                "Refusing to prune: not every source was read, so an action that only "
                "an unheard source requires would be deactivated. Re-run without "
                "--skip-* once every service is reachable."))
            raise SystemExit(2)

        if options['retire_undeclared'] and not plan.complete:
            unread = [name for name, _ in drift.failed_sources] + drift.stale_sources
            self.stderr.write(self.style.ERROR(
                "Refusing to retire: not every source was read"
                f"{' (missing or out of date: ' + ', '.join(unread) + ')' if unread else ''}, so a "
                "feature only that source uses would be switched off. Re-run without --skip-* or "
                "--service once every service is reachable."))
            raise SystemExit(2)

        # --check must never write, whatever else was passed.
        write = options['apply'] and not options['check']
        applied = None

        if write:
            applied = reconcile.apply(
                plan, drift,
                force_reparent=options['force_reparent'],
                relabel=not options['no_relabel'],
                company_ids=self._company_ids(options),
                prune_orphan_actions=options['prune_orphan_actions'],
                retire_undeclared=options['retire_undeclared'],
            )
            PermissionAuditService.log_registry_sync(
                request=None,
                source='reconcile_permissions',
                created_features=applied['features_created'],
                created_actions=applied['actions_created'],
                created_permissions=applied['permissions_created'],
                deactivated_features=applied['features_retired'],
                orphans=drift.orphan_features,
            )

        if options['report'] == 'json':
            self.stdout.write(json.dumps(self._as_dict(plan, drift, applied), indent=2, default=str))
        else:
            for style, line in reconcile.format_report(
                    plan, drift, applied, options['verbose'], options['undeclared'],
                    options['retire_undeclared']):
                self.stdout.write(self._styled(style, line))

        if options['check'] and drift.blocking:
            # Non-zero so CI fails on a decorator that nothing can grant.
            self.stderr.write(self.style.ERROR(
                f"FAIL: {reconcile.summarise(drift)}"))
            raise SystemExit(1)

        return None

    # ------------------------------------------------------------------
    def _company_ids(self, options):
        if options['companies'] != 'all':
            return None
        from business_company.models import Company
        return list(Company.objects.values_list('id', flat=True))

    def _as_dict(self, plan, drift, applied):
        return {
            'sources': [
                {'source': s.source, 'ok': s.ok, 'error': s.error,
                 'from_cache': s.from_cache, 'stale': s.stale,
                 'features': len(s.features), 'pairs': len(s.pairs)}
                for s in plan.snapshots
            ],
            'merged': {'features': len(plan.features), 'pairs': len(plan.pairs)},
            'drift': {
                'orphan_features': drift.orphan_features,
                'missing_features': drift.missing_features,
                'missing_actions': drift.missing_actions,
                'not_grantable': [f"{f}:{a}" for f, a in drift.not_grantable],
                'reparents': drift.reparents,
                'unused_actions': drift.unused_actions,
                'unused_features': drift.unused_features,
                'undeclared_permissions': [
                    {'feature': f, 'action': a, 'roles': r, 'users': u}
                    for f, a, r, u in drift.undeclared_permissions
                ],
                'retirable_features': [
                    {'feature': f, 'label': label, 'roles': r, 'users': u}
                    for f, label, r, u in drift.retirable_features
                ],
                'inactive_features': drift.inactive_features,
                'stale_sources': drift.stale_sources,
                'failed_sources': drift.failed_sources,
            },
            'applied': applied,
        }
