"""
End logins by bumping ``auth_version``: every token issued before the bump
(access and refresh) stops working here and, through validate-token, in ERP.

    python manage.py revoke_sessions --users TCL10095 TCL10001
    python manage.py revoke_sessions --all --apply

Use it after a token leak (e.g. tokens found in logs) or a credential rotation.
Without --apply it only reports what it would do.
"""

from django.core.management.base import BaseCommand, CommandError

from authentication.models import HRMUser
from authentication.session_security import bump_auth_version


class Command(BaseCommand):
    help = "Revoke every existing login of the given users (or of everyone)."

    def add_arguments(self, parser):
        parser.add_argument('--users', nargs='*', default=[], help='Usernames / employee ids.')
        parser.add_argument('--all', action='store_true', help='Every user.')
        parser.add_argument('--apply', action='store_true', help='Actually revoke (default: report only).')

    def handle(self, *args, **options):
        if options['all'] == bool(options['users']):
            raise CommandError("Pass either --users ... or --all.")

        users = HRMUser.objects.all() if options['all'] else HRMUser.objects.filter(username__in=options['users'])
        if options['users']:
            missing = set(options['users']) - set(users.values_list('username', flat=True))
            if missing:
                self.stderr.write(f"Unknown users: {', '.join(sorted(missing))}")

        count = users.count()
        if not options['apply']:
            self.stdout.write(f"Would revoke every login of {count} user(s). Re-run with --apply.")
            return
        for user in users.iterator():
            bump_auth_version(user)
        self.stdout.write(self.style.SUCCESS(f"Revoked every login of {count} user(s)."))
