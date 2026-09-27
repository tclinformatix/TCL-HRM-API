"""
Find accounts still using the password they were created with
(``{company prefix}@{employee id}``) and require them to change it.

    python manage.py flag_default_passwords            # report only
    python manage.py flag_default_passwords --apply    # set must_change_password

Each check is a full password hash, so this takes a while on a large database;
it prints progress. Accounts already flagged are skipped.
"""

from django.core.management.base import BaseCommand

from authentication.models import HRMUser
from authentication.session_security import default_password_for


class Command(BaseCommand):
    help = "Flag accounts that still have their default password for a forced change."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Set the flag (default: report only).')

    def handle(self, *args, **options):
        users = (
            HRMUser.objects
            .filter(must_change_password=False, employee_profile__isnull=False)
            .select_related('employee_profile__employee_company')
        )
        total = users.count()
        matched = []
        for index, user in enumerate(users.iterator(), start=1):
            employee = user.employee_profile
            if employee.employee_company is None:
                continue
            if user.check_password(default_password_for(employee)):
                matched.append(user.pk)
            if index % 100 == 0:
                self.stdout.write(f"  checked {index}/{total}...")

        self.stdout.write(f"{len(matched)} of {total} accounts still use their default password.")
        if not options['apply']:
            self.stdout.write("Report only. Re-run with --apply to require a password change.")
            return
        HRMUser.objects.filter(pk__in=matched).update(must_change_password=True)
        self.stdout.write(self.style.SUCCESS(f"Flagged {len(matched)} accounts."))
