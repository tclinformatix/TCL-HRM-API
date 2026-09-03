"""
Pull historical BioTime punches into local storage.

Run on demand, for whatever range you care about - typically the current payroll
period. Nothing runs this automatically, so there is no surprise load on BioTime at
deploy time.

Once a range is backfilled, re-syncing it costs *zero* BioTime API calls: the recompute
reads punches from the database. Measured against the live instance, a month is roughly
46,000 punches and about two minutes of fetching.

    python manage.py backfill_biotime_punches --company 12 --from 2026-08-01 --to 2026-08-31 --recompute
"""

import datetime as dt

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from attendance.attendance_engine import recompute_range
from attendance.models import BiotimePunch
from attendance.tasks import ingest_range
from business_company.models import Company, CompanyLocation


class Command(BaseCommand):
    help = "Backfill raw BioTime punches for a company over a date range."

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Company id')
        parser.add_argument('--from', dest='start', required=True, help='Start date (YYYY-MM-DD)')
        parser.add_argument('--to', dest='end', required=True, help='End date (YYYY-MM-DD)')
        parser.add_argument('--location', help='Optional CompanyLocation id to scope the recompute')
        parser.add_argument('--recompute', action='store_true',
                            help='Rebuild attendance records after ingesting')
        parser.add_argument('--chunk-days', type=int, default=31,
                            help='Fetch this many days per BioTime crawl (default 31)')

    def handle(self, *args, **options):
        try:
            company = Company.objects.get(pk=options['company'])
        except Company.DoesNotExist:
            raise CommandError(f"No company with id {options['company']}")

        try:
            start = dt.datetime.strptime(options['start'], '%Y-%m-%d').date()
            end = dt.datetime.strptime(options['end'], '%Y-%m-%d').date()
        except ValueError as exc:
            raise CommandError(f"Bad date: {exc}")

        if start > end:
            raise CommandError('--from must not be after --to')

        location = None
        if options.get('location'):
            try:
                location = CompanyLocation.objects.get(pk=options['location'], company=company)
            except CompanyLocation.DoesNotExist:
                raise CommandError(f"No location {options['location']} for {company.name}")

        chunk_days = max(1, options['chunk_days'])
        started = timezone.now()
        total = 0

        cursor = start
        while cursor <= end:
            chunk_end = min(cursor + dt.timedelta(days=chunk_days - 1), end)
            self.stdout.write(f"Fetching {cursor} .. {chunk_end} ...", ending=' ')
            self.stdout.flush()
            stored = ingest_range(company, cursor, chunk_end, source=BiotimePunch.SOURCE_BACKFILL)
            total += stored
            self.stdout.write(self.style.SUCCESS(f"{stored} new punch(es)"))
            cursor = chunk_end + dt.timedelta(days=1)

        elapsed = (timezone.now() - started).total_seconds()
        self.stdout.write(self.style.SUCCESS(
            f"Ingested {total} punch(es) for {company.name} in {elapsed:.1f}s"
        ))

        if options['recompute']:
            self.stdout.write('Recomputing attendance from stored punches ...')
            result = recompute_range(company, start, end, location=location)
            summary = result.as_dict()
            self.stdout.write(self.style.SUCCESS(
                f"created={summary['created']} updated={summary['updated']} "
                f"unchanged={summary['unchanged']} "
                f"left-untouched(locked/regularized)={summary['skipped_protected']}"
            ))
            if summary['error_count']:
                self.stdout.write(self.style.WARNING(
                    f"{summary['error_count']} record(s) reported an issue; first few:"
                ))
                for error in summary['errors'][:10]:
                    self.stdout.write(f"  {error}")
