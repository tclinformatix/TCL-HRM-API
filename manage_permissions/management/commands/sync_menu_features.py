"""
Ingest the frontend menu tree into Feature rows.

Single-source entry point kept for debugging the menu half in isolation, and
for the offline case where the SITE cannot be reached but a JSON export can be
handed over. For normal operation use `reconcile_permissions`, which reads the
menu, this service's decorators and every sibling service's registry in one go.

`--file` is now optional: without it the tree is pulled from the SITE's
`/api/menu-initialize`, which is the same source the export script reads.

    python manage.py sync_menu_features                        # pull from the SITE, dry run
    python manage.py sync_menu_features --apply
    python manage.py sync_menu_features --file=menu.json --apply
"""
from manage_permissions.management.base import ReportingCommand

from manage_permissions import reconcile, sources
from manage_permissions.utils.util_permission_audit import PermissionAuditService


class Command(ReportingCommand):
    help = "Upsert Feature rows from the frontend menu tree. See `reconcile_permissions`."

    def add_arguments(self, parser):
        parser.add_argument('--file', help='JSON menu tree. Omit to pull from the SITE.')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--force-reparent', action='store_true',
                            help='Allow moving an existing feature to a new parent.')
        parser.add_argument('--no-relabel', action='store_true',
                            help='Leave existing feature labels alone.')
        # Opt-in, not default. Features owned by another service are absent from
        # the HRM menu by definition, so a default-on sweep would deactivate
        # them and cut off ERP access.
        parser.add_argument('--deactivate-missing', action='store_true', default=False,
                            help='Deactivate features absent from the tree. Verify the stale list first.')
        parser.add_argument('--source', default='hrm',
                            help="Value written to Feature.source for rows from this tree.")

    def handle(self, *args, **options):
        snapshot = sources.menu_tree(menu_file=options['file'], origin=options['source'])
        plan = reconcile.collect([snapshot], exhaustive=False)
        drift = reconcile.analyse(plan)

        applied = None
        if options['apply'] and snapshot.ok:
            applied = reconcile.apply(
                plan, drift,
                force_reparent=options['force_reparent'],
                relabel=not options['no_relabel'],
            )
            deactivated = self._deactivate_stale(plan, options)
            PermissionAuditService.log_registry_sync(
                request=None,
                source=f"sync_menu_features:{options['source']}",
                created_features=applied['features_created'],
                deactivated_features=deactivated,
            )

        for style, line in reconcile.format_report(plan, drift, applied):
            self.stdout.write(self._styled(style, line))

        if not snapshot.ok:
            raise SystemExit(1)

    # ------------------------------------------------------------------
    def _deactivate_stale(self, plan, options):
        """
        Retire features the menu no longer lists.

        Scoped to rows whose `source` matches this tree, so a feature declared
        by another service is never swept up — that would silently revoke live
        ERP access, since ERP features are absent from the HRM menu by design.
        """
        if not options['deactivate_missing']:
            return []

        from manage_permissions.models import Feature

        stale = sorted(
            Feature.objects.filter(is_active=True, source=options['source'])
            .exclude(name__in=plan.features.keys())
            .values_list('name', flat=True)
        )
        if not stale:
            return []

        self.stdout.write(self.style.WARNING(
            f"Deactivating {len(stale)} feature(s) absent from the menu."))
        Feature.objects.filter(name__in=stale).update(is_active=False)
        # .update() sends no signal; switched-off features change effective sets.
        from manage_permissions.cache import bump_version
        bump_version()
        return stale
