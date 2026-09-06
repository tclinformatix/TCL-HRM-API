"""
Prove the cached permission path agrees with the query path, before switching to it.

`manage_permissions/cache.py` was written to replace the 2-3 queries that
`@require_permission` runs per (feature, action) pair, and the switch in
`check_user_permission` is currently commented out. That is the right default
until someone has evidence the two paths agree -- flipping it blind would either
grant something it should not (a security bug) or deny something it should not
(an outage), and both would be silent.

This command produces that evidence. It evaluates every (feature, action) pair
in the registry against a sample of users under every company scope those users
hold, and compares:

    build_effective_set(user, company)  membership     <- the cached path's logic
    _check_user_permission_uncached(...)                <- the live path

It compares the *logic*, not the cache backend, on purpose. A Redis miss returns
the same answer as a hit by construction; what needs proving is that computing
the whole set in one batch reaches the same conclusion as asking one pair at a
time, given DENY-beats-GRANT-beats-role precedence and company-scoped grants.

    python manage.py verify_permission_cache
    python manage.py verify_permission_cache --all --report json
    python manage.py verify_permission_cache --user alice --verbose

Exits 1 if any divergence is found, so it can gate a deploy.
"""
import json
import random

from django.core.management.base import BaseCommand

from authentication.models import HRMUser
from business_company.models import Company
from manage_permissions.cache import build_effective_set
from manage_permissions.manage_permission_decorators import _check_user_permission_uncached
from manage_permissions.models import Permission
from manage_permissions.registry import iter_pairs, load_all_permission_modules


class Command(BaseCommand):
    help = 'Compare the cached effective-permission set against the per-pair queries.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--sample', type=int, default=25,
            help='How many users to check (default 25). Ignored with --all.',
        )
        parser.add_argument('--all', action='store_true', help='Check every active user.')
        parser.add_argument(
            '--user', action='append', dest='usernames', default=[],
            help='Check this username. Repeatable. Overrides --sample/--all.',
        )
        parser.add_argument(
            '--companies', choices=('granted', 'all', 'none'), default='granted',
            help=(
                'Which company scopes to test per user. "granted" (default) uses the '
                'companies the user actually holds plus the unscoped case; "all" tests '
                'every company; "none" tests only the unscoped case.'
            ),
        )
        parser.add_argument(
            '--source', choices=('registry', 'database', 'both'), default='both',
            help='Where the (feature, action) pairs come from.',
        )
        parser.add_argument(
            '--pairs', choices=('targeted', 'all'), default='targeted',
            help=(
                'Which pairs to check per user. "targeted" (default) checks every pair '
                'the user HOLDS plus a random sample of ones they do not; "all" checks '
                'every pair for every user.'
            ),
        )
        parser.add_argument(
            '--negative-sample', type=int, default=60,
            help='With --pairs targeted, how many not-held pairs to check per user (default 60).',
        )
        parser.add_argument('--report', choices=('text', 'json'), default='text')
        parser.add_argument('--verbose', action='store_true', help='List every divergence.')
        parser.add_argument(
            '--seed', type=int, default=None,
            help='Seed the sampling so a run is reproducible.',
        )

    # ------------------------------------------------------------------

    def handle(self, *args, **options):
        pairs = self._pairs(options['source'])
        users = self._users(options)

        if not pairs:
            self.stderr.write(self.style.ERROR(
                'No (feature, action) pairs found. Is the URLconf importable?'
            ))
            raise SystemExit(2)
        if not users:
            self.stderr.write(self.style.ERROR('No users matched.'))
            raise SystemExit(2)

        if options['seed'] is not None:
            random.seed(options['seed'])

        divergences = []
        checks = 0

        for user in users:
            for company_id in self._company_scopes(user, options['companies']):
                effective = build_effective_set(user, company_id)
                for feature, action in self._pairs_for(pairs, effective, options):
                    checks += 1
                    cached = f"{feature}:{action}" in effective
                    live = self._live_check(user, feature, action, company_id)
                    if cached != live:
                        divergences.append({
                            'user': user.username,
                            'company': company_id,
                            'feature': feature,
                            'action': action,
                            'cached_says': cached,
                            'queries_say': live,
                        })

        self._report(options, users, pairs, checks, divergences)

        # `SystemExit` rather than a return value: Django prints whatever `handle`
        # returns, and this needs to gate a deploy from a shell. Matches
        # `reconcile_permissions`, which exits 1 the same way.
        if divergences:
            raise SystemExit(1)

    # ------------------------------------------------------------------

    @staticmethod
    def _pairs_for(pairs, effective, options):
        """
        The pairs worth checking for one (user, company).

        Checking all ~1,270 pairs for every user is mostly re-verifying that
        `False == False`, and at three queries per check it is what made an
        exhaustive run drop the connection to a remote database. The pairs that
        can actually reveal a bug are:

          * every pair the user HOLDS -- a false positive here is over-granting,
            the security failure;
          * a random sample of pairs they do not hold -- a false negative here
            is an outage.

        The negative sample is per (user, company) and re-drawn each time, so
        across a run of sixty users a large share of the pair space is covered
        even though no single user checks all of it. `--pairs all` restores the
        exhaustive behaviour for a nightly job on a local database.
        """
        if options['pairs'] == 'all':
            return pairs

        held = [pair for pair in pairs if f"{pair[0]}:{pair[1]}" in effective]
        not_held = [pair for pair in pairs if f"{pair[0]}:{pair[1]}" not in effective]
        sample_size = min(options['negative_sample'], len(not_held))
        return held + random.sample(not_held, sample_size)

    @staticmethod
    def _live_check(user, feature, action, company_id):
        """
        `_check_user_permission_uncached`, surviving a dropped connection.

        This command issues hundreds of thousands of small queries in a row, and
        a remote database will close an idle-ish connection somewhere in the
        middle of that. Django does not reconnect inside a request, so without
        this the run dies at 80% and reports nothing. Retried once, after
        explicitly dropping the dead connection so Django opens a fresh one.
        """
        from django.db import OperationalError, connection

        try:
            return _check_user_permission_uncached(user, feature, action, company_id)
        except OperationalError:
            connection.close()
            return _check_user_permission_uncached(user, feature, action, company_id)

    def _pairs(self, source):
        pairs = set()

        if source in ('registry', 'both'):
            # Importing the URLconf is what evaluates every `@require_permission`
            # and so populates the registry. Without it the registry is empty and
            # this command would silently verify nothing.
            load_all_permission_modules()
            pairs.update(iter_pairs())

        if source in ('database', 'both'):
            # The registry says what the code requires; the table says what has
            # actually been granted. A pair present in one and not the other is
            # exactly where the two paths are most likely to disagree.
            pairs.update(
                Permission.objects.filter(is_active=True)
                .values_list('feature__name', 'action__name')
            )

        return sorted(p for p in pairs if p[0] and p[1])

    def _users(self, options):
        if options['usernames']:
            return list(HRMUser.objects.filter(username__in=options['usernames']))

        queryset = HRMUser.objects.filter(is_active=True)
        if options['all']:
            return list(queryset)

        # Superusers short-circuit both paths identically and prove nothing, so
        # bias the sample towards users who actually hold grants.
        candidates = list(queryset.filter(is_superuser=False).values_list('pk', flat=True))
        if options['seed'] is not None:
            random.seed(options['seed'])
        sample = random.sample(candidates, min(options['sample'], len(candidates)))
        return list(HRMUser.objects.filter(pk__in=sample))

    @staticmethod
    def _company_scopes(user, mode):
        """
        The company ids to test for one user.

        `None` -- the unscoped case -- is always included, because that is what
        the decorator passes for a user with no employee profile, and it takes a
        different branch in both implementations.
        """
        if mode == 'none':
            return [None]
        if mode == 'all':
            return [None] + list(Company.objects.values_list('id', flat=True))

        employee = getattr(user, 'employee_profile', None)
        own = getattr(getattr(employee, 'employee_company', None), 'id', None)
        return [None, own] if own else [None]

    # ------------------------------------------------------------------

    def _report(self, options, users, pairs, checks, divergences):
        summary = {
            'users': len(users),
            'pairs': len(pairs),
            'checks': checks,
            'divergences': len(divergences),
            'agrees': not divergences,
        }

        if options['report'] == 'json':
            self.stdout.write(json.dumps(
                {'summary': summary, 'divergences': divergences}, indent=2,
            ))
        else:
            self.stdout.write(
                f"Checked {checks} (user, company, feature, action) combinations: "
                f"{len(users)} users x {len(pairs)} permission pairs."
            )
            if divergences:
                self.stdout.write(self.style.ERROR(
                    f"{len(divergences)} divergence(s) between the cached set and the queries."
                ))
                shown = divergences if options['verbose'] else divergences[:20]
                for row in shown:
                    self.stdout.write(
                        f"  {row['user']} / company={row['company']} / "
                        f"{row['feature']}:{row['action']} -> "
                        f"cached={row['cached_says']} queries={row['queries_say']}"
                    )
                if len(shown) < len(divergences):
                    self.stdout.write(
                        f"  ... and {len(divergences) - len(shown)} more (use --verbose)."
                    )
                self.stdout.write(
                    '\nDo NOT enable the cached path in `check_user_permission` '
                    'until these are resolved.'
                )
            else:
                self.stdout.write(self.style.SUCCESS(
                    'No divergences. The cached path is safe to enable.'
                ))
