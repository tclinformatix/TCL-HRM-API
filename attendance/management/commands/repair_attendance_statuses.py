"""
Recompute stored attendance statuses over a date range.

Historic records were written by the old holiday resolver, ``Holiday.is_date_off``,
which matched ``Q(location=location)`` when given a location and ``Q(location__isnull=True)``
otherwise - making company-wide and location-scoped holidays mutually exclusive. Since
the sync always passed a location, a company-wide holiday never applied to anybody: Eid,
national holidays and the annual shutdown were all silently ignored and every employee
was marked **absent** for them. ``attendance.holiday_calendar.HolidayCalendar`` fixed the
rule, but only for records written after it landed - the wrong rows are still on disk,
and payroll counts them.

This re-runs those days through the current engine. It is a read-and-rewrite of
``AttendanceRecord.status`` (and the punch-derived fields alongside it); it does not
touch payroll. Re-generate or re-save the affected payroll runs afterwards to pick the
corrected counts up.

Locked and regularized records are never modified - ``recompute_days`` guards them twice,
once per row and once in the SQL - so a repair cannot undo a human decision.

Dry-run by default; pass --apply to write.

    python manage.py repair_attendance_statuses --company 12 --from 2026-08-01 --to 2026-08-31
    python manage.py repair_attendance_statuses --company 12 --from 2026-08-01 --to 2026-08-31 --apply
"""

import datetime as dt
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from attendance.attendance_engine import recompute_range
from attendance.models import AttendanceRecord
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation


class Command(BaseCommand):
    help = "Recompute stored attendance statuses for a company over a date range."

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Company id')
        parser.add_argument('--from', dest='start', required=True, help='Start date (YYYY-MM-DD)')
        parser.add_argument('--to', dest='end', required=True, help='End date (YYYY-MM-DD)')
        parser.add_argument('--location', help='Optional CompanyLocation id to scope the repair')
        parser.add_argument('--employee', action='append', dest='employees',
                            help='Limit to this employee id (repeatable)')
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes. Without this the command only reports.')
        parser.add_argument(
            '--mark-absent', action='store_true',
            help=('Also write absences for days with no stored punches. Only correct for a '
                  'range whose punches are fully ingested - see this module\'s docstring.'),
        )

    def handle(self, *args, **options):
        company, start, end, location, employees = self._resolve(options)

        before = self._status_counts(company, start, end, location, employees)

        # A dry run still needs the engine's real answer, so it runs the recompute and
        # rolls it back rather than trying to predict it in a second implementation
        # that could disagree with the one that actually writes.
        apply_changes = options['apply']
        mark_absent = options['mark_absent']

        if mark_absent:
            self.stdout.write(self.style.WARNING(
                '--mark-absent: days with no stored punches will be written ABSENT and their '
                'check-in/check-out times cleared. Correct only if this range is fully ingested.'
            ))

        result, after = self._recompute(
            company, start, end, location, employees,
            commit=apply_changes, mark_absent=mark_absent,
        )

        self._report(before, after, result, applied=apply_changes)

    # -- pieces -----------------------------------------------------------

    def _resolve(self, options):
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

        employees = None
        if options.get('employees'):
            employees = list(
                EmployeeBasicInformation.objects
                .filter(employee_company=company, employee_id__in=options['employees'])
                .select_related('employee_company', 'employee_working_location')
            )
            found = {e.employee_id for e in employees}
            missing = set(options['employees']) - found
            if missing:
                raise CommandError(
                    f"No employee in {company.name} with id: {', '.join(sorted(missing))}"
                )

        return company, start, end, location, employees

    def _status_counts(self, company, start, end, location, employees) -> Counter:
        rows = AttendanceRecord.objects.filter(
            employee__employee_company=company, date__range=(start, end),
        )
        if location is not None:
            rows = rows.filter(employee__employee_working_location=location)
        if employees is not None:
            rows = rows.filter(employee__in=employees)
        return Counter(rows.values_list('status', flat=True))

    def _recompute(self, company, start, end, location, employees, *, commit,
                   mark_absent=False):
        """Run the recompute, reading the resulting counts inside the same transaction.

        On a dry run the transaction is rolled back, so the counts describe what *would*
        happen without anything being written.

        ``mark_absent`` defaults to False here, unlike the engine, because this command
        exists to repair *history*. ``BiotimePunch`` only reaches back to the first
        ingest, so on any earlier range "no punches" means "never fetched", not "nobody
        came in" - and recomputing those days with mark_absent=True rewrites real
        attendance to absent and nulls the times. That is the same class of bug as the
        sync that used to reset manual records at sites with no biometric device.
        """
        class _Rollback(Exception):
            pass

        captured = {}

        try:
            with transaction.atomic():
                captured['result'] = recompute_range(
                    company, start, end, location=location, employees=employees,
                    mark_absent=mark_absent,
                )
                captured['after'] = self._status_counts(
                    company, start, end, location, employees,
                )
                if not commit:
                    raise _Rollback
        except _Rollback:
            pass

        return captured['result'], captured['after']

    def _report(self, before, after, result, *, applied):
        statuses = sorted(set(before) | set(after))
        width = max([len(s) for s in statuses] + [6])

        self.stdout.write('')
        self.stdout.write(f"{'status'.ljust(width)}  {'before':>8}  {'after':>8}  {'change':>8}")
        self.stdout.write('-' * (width + 30))
        for status in statuses:
            was, now = before[status], after[status]
            delta = now - was
            line = f"{status.ljust(width)}  {was:>8}  {now:>8}  {delta:>+8}"
            if delta:
                line = self.style.WARNING(line)
            self.stdout.write(line)

        self.stdout.write('')
        self.stdout.write(
            f"created={result.created} updated={result.updated} "
            f"unchanged={result.unchanged} skipped_protected={result.skipped_protected}"
        )

        if result.skipped_protected:
            self.stdout.write(self.style.NOTICE(
                f"{result.skipped_protected} locked or regularized record(s) left untouched."
            ))

        if applied:
            self.stdout.write(self.style.SUCCESS(
                'Applied. Re-generate or re-save the affected payroll runs to pick up the '
                'corrected counts.'
            ))
        else:
            self.stdout.write(self.style.NOTICE(
                'Dry run - nothing written. Re-run with --apply to keep these changes.'
            ))
