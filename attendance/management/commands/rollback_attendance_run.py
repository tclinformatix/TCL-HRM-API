"""
Undo one recompute run, putting every record it changed back as it was.

Attendance drives pay, so a mass rewrite needs to be reversible rather than merely
regrettable. Repairing one company's August rewrote 7,203 records from a single command;
before runs and revisions existed, the only way back from a bad one was a database
restore.

What this does **not** do is roll back a record that something else has touched since.
If a later run, a regularization, or a manual edit changed a field after this run wrote
it, reverting would silently discard that newer decision - so those rows are reported and
skipped, not forced. Protected rows (locked or regularized) are skipped by the same rule
that governs every other write path.

Dry-run by default; pass --apply to write.

    python manage.py rollback_attendance_run --run <run-id>
    python manage.py rollback_attendance_run --run <run-id> --apply
"""

import datetime as dt
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from attendance.attendance_engine import SYNC_WRITABLE_FIELDS
from attendance.models import (
    AttendanceRecomputeRun,
    AttendanceRecord,
    AttendanceRecordRevision,
)

#: Fields whose stored form differs from the JSON the revision holds.
DATETIME_FIELDS = {'check_in_time', 'check_out_time'}
DECIMAL_FIELDS = {'workhours', 'overtime_hours'}


def _restore(field: str, value):
    """Turn a JSON-stored delta value back into what the model column expects."""
    if value is None:
        return None
    if field in DATETIME_FIELDS:
        return parse_datetime(value) if isinstance(value, str) else value
    if field in DECIMAL_FIELDS:
        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError):
            return None
    return value


class Command(BaseCommand):
    help = "Revert the attendance changes made by one recompute run."

    def add_arguments(self, parser):
        parser.add_argument('--run', required=True, help='run_id of the run to undo')
        parser.add_argument('--apply', action='store_true',
                            help='Write the reversal. Without this the command only reports.')
        parser.add_argument(
            '--force', action='store_true',
            help=('Revert even records changed by a later run. This discards those newer '
                  'values - only use it when you know the later run was also wrong.'),
        )
        parser.add_argument(
            '--delete-created', action='store_true',
            help=('Also delete records this run created. Off by default: a created record '
                  'has no previous state to restore, and deleting it loses the punches it '
                  'was derived from being represented at all.'),
        )

    def handle(self, *args, **options):
        try:
            run = AttendanceRecomputeRun.objects.get(run_id=options['run'])
        except (AttendanceRecomputeRun.DoesNotExist, ValueError, TypeError):
            raise CommandError(f"No recompute run with id {options['run']!r}")

        if run.rolled_back_at and not options['force']:
            raise CommandError(
                f"Run {run.run_id} was already rolled back at {run.rolled_back_at}. "
                f"Pass --force to do it again."
            )

        revisions = list(
            AttendanceRecordRevision.objects
            .filter(run=run)
            .select_related('record')
            .order_by('id')
        )
        if not revisions:
            self.stdout.write(self.style.WARNING(
                f"Run {run.run_id} has no recorded revisions - nothing to undo. "
                f"(Runs made before revision logging existed cannot be reversed.)"
            ))
            return

        self.stdout.write(
            f"Run {run.run_id}: {run.get_trigger_display()} on {run.company.name}, "
            f"{run.range_start} .. {run.range_end}, build {run.code_version or 'unknown'}"
        )
        self.stdout.write(
            f"  created={run.created_count} updated={run.updated_count} "
            f"unchanged={run.unchanged_count} protected={run.skipped_protected_count}"
        )

        plan = self._build_plan(run, revisions, force=options['force'])

        self.stdout.write('')
        self.stdout.write(f"  revertable       : {len(plan['revert'])}")
        self.stdout.write(f"  created by run   : {len(plan['created'])}"
                          f"{' (will delete)' if options['delete_created'] else ' (left in place)'}")
        self.stdout.write(f"  changed since    : {len(plan['superseded'])} (skipped)")
        self.stdout.write(f"  now protected    : {len(plan['protected'])} (skipped)")

        for record, field, mine, current in plan['superseded'][:10]:
            self.stdout.write(
                f"    {record.employee_id} {record.date} {field}: "
                f"run wrote {mine!r}, now {current!r}"
            )
        if len(plan['superseded']) > 10:
            self.stdout.write(f"    ... and {len(plan['superseded']) - 10} more")

        if not options['apply']:
            self.stdout.write(self.style.NOTICE(
                '\n  Dry run - nothing written. Re-run with --apply to revert.'
            ))
            return

        reverted, deleted = self._apply(plan, delete_created=options['delete_created'])

        run.rolled_back_at = timezone.now()
        run.save(update_fields=['rolled_back_at'])

        self.stdout.write(self.style.SUCCESS(
            f"\n  Reverted {reverted} record(s)"
            + (f", deleted {deleted} created record(s)" if deleted else '')
            + '.'
        ))

    # -- pieces -----------------------------------------------------------

    def _build_plan(self, run, revisions, *, force: bool) -> dict:
        """
        Decide what can be safely reverted.

        A field is revertable only if the record still holds the value this run wrote.
        Anything else means somebody or something has since made a different decision,
        and quietly overwriting it would be the same class of mistake this whole command
        exists to undo.
        """
        plan = {'revert': [], 'created': [], 'superseded': [], 'protected': []}

        for revision in revisions:
            record = revision.record

            if revision.created_record:
                plan['created'].append(record)
                continue

            if record.is_protected:
                plan['protected'].append(record)
                continue

            restorable = {}
            for field, pair in (revision.deltas or {}).items():
                if field not in SYNC_WRITABLE_FIELDS or not isinstance(pair, (list, tuple)):
                    continue
                before, after = pair[0], pair[1]
                current = getattr(record, field, None)

                if not force and not self._matches(field, current, after):
                    plan['superseded'].append((record, field, after, current))
                    continue

                restorable[field] = _restore(field, before)

            if restorable:
                plan['revert'].append((record, restorable))

        return plan

    @staticmethod
    def _matches(field: str, current, expected) -> bool:
        """Whether the record still holds what the run wrote, comparing like for like."""
        if current is None and expected is None:
            return True
        if field in DECIMAL_FIELDS:
            try:
                return current is not None and abs(Decimal(str(current)) - Decimal(str(expected))) <= Decimal('0.005')
            except (InvalidOperation, TypeError):
                return False
        if field in DATETIME_FIELDS:
            if current is None or expected is None:
                return False
            parsed = parse_datetime(expected) if isinstance(expected, str) else expected
            return parsed is not None and current == parsed
        if isinstance(current, (dt.date, dt.datetime)):
            return current.isoformat() == expected
        return current == expected

    def _apply(self, plan, *, delete_created: bool):
        touched_fields = set()
        records = []
        for record, restorable in plan['revert']:
            for field, value in restorable.items():
                setattr(record, field, value)
                touched_fields.add(field)
            records.append(record)

        deleted = 0
        with transaction.atomic():
            if records:
                AttendanceRecord.objects.bulk_update(
                    records, sorted(touched_fields), batch_size=500,
                )
            if delete_created and plan['created']:
                unprotected = [r.pk for r in plan['created'] if not r.is_protected]
                deleted, _ = AttendanceRecord.objects.filter(pk__in=unprotected).delete()

        # Deletes fire signals; bulk_update does not. Restoring pay fields makes any
        # calculated run over these days stale.
        from service_payroll.payroll_sync.tracking import ATTENDANCE_PAY_FIELDS, flag_attendance
        if ATTENDANCE_PAY_FIELDS & touched_fields:
            flag_attendance(records)

        return len(records), deleted
