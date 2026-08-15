import csv

from django.core.management.base import BaseCommand

from attendance.repair.regularization_repair import repair_regularized_attendance


class Command(BaseCommand):
    help = (
        "Repair attendance records that the BioTime sync wrongly de-regularized: "
        "restore what the surviving evidence allows and re-flag them as regularized. "
        "The same routine runs automatically as a data migration; this command exists "
        "to preview the blast radius (--dry-run) and to re-run the repair on demand."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Report what would change without writing anything.',
        )
        parser.add_argument(
            '--csv',
            dest='csv_path',
            help='Write the per-record report to this CSV path.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        if dry_run:
            self.stdout.write(self.style.WARNING('Dry run - no records will be modified.'))

        summary = repair_regularized_attendance(
            dry_run=dry_run,
            log=lambda message: self.stdout.write(message),
        )

        csv_path = options.get('csv_path')
        if csv_path:
            with open(csv_path, 'w', newline='') as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=['id', 'employee_id', 'date', 'tier', 'status',
                                'manually_attendance_notes'],
                )
                writer.writeheader()
                writer.writerows(summary['rows'])
            self.stdout.write(self.style.SUCCESS(f'Report written to {csv_path}'))

        if summary['flag_only']:
            self.stdout.write(self.style.WARNING(
                f"{summary['flag_only']} record(s) could not have their values restored. "
                f"They are protected from further automated changes, but HR must re-enter "
                f"the correct values."
            ))

        self.stdout.write(self.style.SUCCESS('Repair complete.'))
