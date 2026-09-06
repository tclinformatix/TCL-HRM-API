"""
Report -- and optionally fix -- reporting-hierarchy rows that violate the table's
own integrity rules.

Run with `--dry-run` before migrating a database that predates migration 0038, to
see exactly which reporting lines the 0037 data migration will deactivate. It
shares that migration's code, so the report is the plan, not an approximation
of it.

    manage.py audit_hierarchy_integrity --dry-run
    manage.py audit_hierarchy_integrity --apply
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from audit.models import CRUDLog
from employee.models import EmployeeReportingHierarchy
from employee.utils.utils_employee_hierarchy.hierarchy_repair import (
    apply_repair_plan,
    build_repair_plan,
    summarise_plan,
)

HEADINGS = {
    'company_backfill': 'Rows missing the denormalised company (will be backfilled)',
    'self_reporting': 'Employees recorded as their own manager (manager cleared, row deactivated)',
    'duplicate_level': 'Duplicate active hierarchy levels (later row deactivated)',
    'duplicate_manager': 'Duplicate active employee/manager pairs (later row deactivated)',
    'primary': 'Primary line-manager flags to set or clear',
}


class Command(BaseCommand):
    help = "Report or repair employee reporting hierarchy rows that violate the table's integrity rules."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Print what would change and exit without writing anything.',
        )
        parser.add_argument(
            '--apply', action='store_true',
            help='Apply the repair.',
        )
        parser.add_argument(
            '--verbose-rows', action='store_true',
            help='List every affected row id rather than only the counts.',
        )

    def handle(self, *args, **options):
        if options['dry_run'] == options['apply']:
            raise CommandError('Pass exactly one of --dry-run or --apply.')

        plan = build_repair_plan(EmployeeReportingHierarchy)
        summary = summarise_plan(plan)

        for key, heading in HEADINGS.items():
            count = summary[key]
            style = self.style.WARNING if count else self.style.SUCCESS
            self.stdout.write(style(f'{heading}: {count}'))
            if count and options['verbose_rows']:
                for entry in plan[key]:
                    self.stdout.write(f'    {entry}')

        if not any(summary.values()):
            self.stdout.write(self.style.SUCCESS('\nHierarchy is already consistent. Nothing to do.'))
            return

        if options['dry_run']:
            self.stdout.write(self.style.NOTICE(
                '\nDry run -- nothing written. Re-run with --apply to make these changes.'
            ))
            return

        with transaction.atomic():
            apply_repair_plan(EmployeeReportingHierarchy, plan, log_model=CRUDLog)

        self.stdout.write(self.style.SUCCESS(
            f'\nRepair applied. {sum(summary.values())} row change(s) written, '
            f'each deactivation recorded in the audit log.'
        ))
