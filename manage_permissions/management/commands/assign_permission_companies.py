"""
Attach (or detach) companies across every permission grant in one step.

Company scope lives on the grant — `UserPermission.companies` and
`RolePermission.companies` — and an empty set means "applies in every company".
So this command is a *tightening* tool, not a prerequisite: nothing breaks if it
is never run. That property is deliberate. The previous design scoped the
Permission *definition* instead, which meant every row had to be backfilled
before it worked at all; 589 of 997 never were, and the entire ERP tree quietly
vanished from company-filtered listings.

    # see what would change, write nothing
    python manage.py assign_permission_companies --company 1

    # actually write it
    python manage.py assign_permission_companies --company 1 --apply

    # only touch grants that have no company yet (safe first run)
    python manage.py assign_permission_companies --all-companies --only-missing --apply

    # undo: back to "applies everywhere"
    python manage.py assign_permission_companies --clear --apply

`--target` selects what is written: the grants (the live authorization path),
the legacy `Permission.company` field (kept only so existing reports reading it
stay consistent), or both.
"""
from django.db import transaction

from business_company.models import Company
from manage_permissions.management.base import ReportingCommand
from manage_permissions.models import Permission, RolePermission, UserPermission
from manage_permissions.utils.util_permission_audit import PermissionAuditService


class Command(ReportingCommand):
    help = ("Attach or clear companies on permission grants (and optionally the legacy "
            "Permission.company field). Dry run unless --apply is passed.")

    def add_arguments(self, parser):
        parser.add_argument('--company', action='append', dest='companies', default=[],
                            metavar='ID_OR_NAME',
                            help='Company id or name. Repeatable.')
        parser.add_argument('--all-companies', action='store_true',
                            help='Use every company in the system.')
        parser.add_argument('--clear', action='store_true',
                            help='Remove all company links instead of adding them, '
                                 'restoring "applies in every company".')
        parser.add_argument('--only-missing', action='store_true',
                            help='Only touch rows that currently have no company.')
        parser.add_argument('--target', choices=['grants', 'permissions', 'both'],
                            default='both',
                            help="'grants' = UserPermission/RolePermission (the live "
                                 "authorization path); 'permissions' = the legacy "
                                 "Permission.company field. Default: both.")
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes. Without this the command only reports.')

    # ------------------------------------------------------------------
    def handle(self, *args, **options):
        clear = options['clear']

        try:
            companies = self._resolve_companies(options)
        except ValueError as exc:
            self.stderr.write(self.style.ERROR(str(exc)))
            raise SystemExit(2)

        targets = options['target']
        do_grants = targets in ('grants', 'both')
        do_permissions = targets in ('permissions', 'both')

        plan = {}
        if do_grants:
            plan['UserPermission'] = self._collect(UserPermission, 'companies', options)
            plan['RolePermission'] = self._collect(RolePermission, 'companies', options)
        if do_permissions:
            # The legacy field is named `company`, not `companies`.
            plan['Permission'] = self._collect(Permission, 'company', options)

        self.write_report(self._format(plan, companies, clear, options))

        if not options['apply']:
            self.stdout.write(self.style.NOTICE('Dry run — nothing written. Re-run with --apply.'))
            return

        if not any(rows for rows, _field in plan.values()):
            self.stdout.write(self.style.SUCCESS('Nothing to do.'))
            return

        with transaction.atomic():
            total = 0
            for rows, field in plan.values():
                for row in rows:
                    manager = getattr(row, field)
                    if clear:
                        manager.clear()
                    else:
                        # set() rather than add() so a re-run converges on the
                        # requested set instead of accumulating.
                        manager.set(companies)
                    total += 1

            PermissionAuditService.log_registry_sync(
                request=None,
                source=(
                    f"assign_permission_companies:{'clear' if clear else 'set'}"
                    f"({','.join(str(c.id) for c in companies) or 'none'})"
                ),
                created_permissions=[f"{total} grant row(s) rescoped"],
            )

        self.stdout.write(self.style.SUCCESS(
            f"Updated {total} row(s) across {len(plan)} model(s)."))

    # ------------------------------------------------------------------
    def _resolve_companies(self, options):
        """Turn --company/--all-companies into Company rows."""
        if options['clear']:
            return []

        if options['all_companies']:
            companies = list(Company.objects.all())
            if not companies:
                raise ValueError('No companies exist in this database.')
            return companies

        tokens = options['companies']
        if not tokens:
            raise ValueError(
                'Nothing to assign: pass --company <id|name>, --all-companies, or --clear.')

        resolved, missing = [], []
        for token in tokens:
            company = None
            if str(token).isdigit():
                company = Company.objects.filter(id=int(token)).first()
            if company is None:
                company = Company.objects.filter(name__iexact=str(token)).first()
            if company is None:
                missing.append(token)
            else:
                resolved.append(company)

        if missing:
            known = ', '.join(f"{c.id}={c.name}" for c in Company.objects.all())
            raise ValueError(f"Unknown company: {', '.join(map(str, missing))}. Known: {known}")

        return resolved

    def _collect(self, model, field, options):
        """(rows_to_touch, field_name) for one model."""
        queryset = model.objects.all()
        if options['only_missing']:
            queryset = queryset.filter(**{f"{field}__isnull": True})
        return list(queryset.distinct()), field

    def _format(self, plan, companies, clear, options):
        lines = [('MIGRATE_HEADING', 'Permission company assignment')]

        if clear:
            lines.append((None, '  mode           clear (grants apply in every company)'))
        else:
            names = ', '.join(f"{c.id}:{c.name}" for c in companies)
            lines.append((None, f"  mode           set -> {names}"))

        lines.append((None, f"  target         {options['target']}"))
        lines.append((None, f"  only-missing   {bool(options['only_missing'])}"))
        lines.append((None, ''))

        for model_name, (rows, field) in plan.items():
            style = 'WARNING' if rows else None
            lines.append((style, f"  {model_name:<16} {len(rows):>5} row(s) via .{field}"))

        return lines
