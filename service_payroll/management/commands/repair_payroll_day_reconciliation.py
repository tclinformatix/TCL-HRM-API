"""
Find and repair payroll records whose day counts do not reconcile.

Every day of a pay period belongs to exactly one bucket, and
``PayrollUtils._calculate_working_data`` guarantees three identities over them::

    present + late + half + on_leave + absent + unrecorded == total_working_days
    total_working_days + weekly + special + unpaid         == total_days_in_the_month
    sum(leave_breakdown.values())                          == days_on_leave

``unrecorded`` — working days no attendance record covers — is part of the first identity
and is the term records written before it existed are missing: they folded those days into
``days_present``, so the five remaining terms overshoot ``total_working_days``. That is the
signature this command repairs most often.

The record sheet validates a row against the first two before it will save it, so a record
that violates any of them is not merely cosmetically wrong — it cannot be edited. Two
historical defects put records into that state:

* ``leave_breakdown`` was built by summing ``LeaveRequest.leave_days`` over requests
  *contained* by the pay period. A leave straddling a month boundary was dropped from both
  months, the whole request was counted for whichever month kept it (weekends and other
  months included), leave on a weekly off was counted twice, and nothing was clamped to the
  employment window. The third identity therefore almost never held.
* The record-edit path recomputed every calendar field except ``leave_breakdown``, so a
  record could never be corrected by re-saving it.

Both are fixed at the source. This command is what brings the records already in the
database back into line.

    # look first — this writes nothing
    python manage.py repair_payroll_day_reconciliation --run=301

    # a whole company, one pay period at a time
    python manage.py repair_payroll_day_reconciliation --company=3 \
        --pay-period-from=2026-08-01 --pay-period-to=2026-08-31

    # the real thing
    python manage.py repair_payroll_day_reconciliation --run=301 --apply

Only day counts and ``leave_breakdown`` are rewritten. No salary, allowance, deduction or
tax figure is touched, and no voucher is posted or reversed.

Runs that have been approved or paid are **reported but never written**: their vouchers are
in the ledger and their payslips have been signed off, so a day count that changed after the
fact would contradict a document someone already approved. Use ``--include-locked`` only to
see what those runs would say, never to fix them — the flag still refuses to write.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from service_payroll.models import PayrollRecord, PayrollRun
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

# A run in one of these states has already produced documents somebody relied on.
LOCKED_STATUSES = {'FINALIZED', 'APPROVED', 'PAID'}

# The calendar half of a record: derived entirely from the pay period, the employment window
# and the attendance rows, and read-only in the UI for exactly that reason.
CALENDAR_FIELDS = (
    'total_days_in_the_month',
    'total_working_days',
    'weekly_holidays',
    'special_holidays',
    'unpaid_days',
    'days_worked',
    'days_present',
    'days_absent',
    'days_late',
    'days_half_day',
    'days_on_leave',
    # Records generated before this bucket existed folded the days the attendance sync
    # never covered into `days_present`, so they read as fully present against no records
    # at all. Including it here is what repairs them.
    'days_unrecorded',
)

# Why a record failed, most specific first. A record can have more than one; the report
# counts it under each so the totals say what has to be fixed, not how many rows are unhappy.
CAUSE_LEAVE_BREAKDOWN = 'LEAVE_BREAKDOWN'
CAUSE_UNPAID_DAYS = 'UNPAID_DAYS'
CAUSE_CALENDAR_DRIFT = 'CALENDAR_DRIFT'


class Command(BaseCommand):
    help = ('Report and repair payroll records whose day counts or leave breakdown do not '
            'reconcile. Dry run unless --apply is given.')

    def add_arguments(self, parser):
        parser.add_argument('--run', type=int, help='A single PayrollRun id.')
        parser.add_argument('--company', type=int, help='Every run of one company.')
        parser.add_argument('--pay-period-from', type=date.fromisoformat, metavar='YYYY-MM-DD',
                            help='Only runs whose pay period starts on or after this date.')
        parser.add_argument('--pay-period-to', type=date.fromisoformat, metavar='YYYY-MM-DD',
                            help='Only runs whose pay period ends on or before this date.')
        parser.add_argument('--include-locked', action='store_true',
                            help='Also report FINALIZED / APPROVED / PAID runs. They are '
                                 'never written to, with or without --apply.')
        parser.add_argument('--apply', action='store_true',
                            help='Write. Without this the command only reports.')

    def handle(self, *args, **options):
        runs = self._runs(options)
        if not runs:
            self.stdout.write(self.style.WARNING('No payroll runs matched.'))
            return

        dry_run = not options['apply']
        if dry_run:
            self.stdout.write(self.style.WARNING(
                'DRY RUN — nothing will be written. Re-run with --apply to repair.'))

        grand = {'records': 0, 'broken': 0, 'repaired': 0, 'skipped_locked': 0}
        causes = {}

        for run in runs:
            totals, run_causes = self._run_one(run, dry_run)
            for key in grand:
                grand[key] += totals[key]
            for cause, count in run_causes.items():
                causes[cause] = causes.get(cause, 0) + count

        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'Total across {len(runs)} run(s)'))
        self.stdout.write(
            f"  {grand['records']} record(s) checked, {grand['broken']} not reconciling, "
            f"{grand['repaired']} repaired, {grand['skipped_locked']} skipped (locked run)."
        )
        for cause in (CAUSE_LEAVE_BREAKDOWN, CAUSE_UNPAID_DAYS, CAUSE_CALENDAR_DRIFT):
            if causes.get(cause):
                self.stdout.write(f'    {cause}: {causes[cause]}')

        if dry_run and grand['broken']:
            self.stdout.write('')
            self.stdout.write(self.style.WARNING(
                'Re-run with --apply to repair the unlocked runs above.'))

    # ------------------------------------------------------------------ selection

    def _runs(self, options):
        if not options['run'] and not options['company']:
            raise CommandError('Give --run or --company.')

        queryset = PayrollRun.objects.select_related('pay_period', 'company')
        if options['run']:
            queryset = queryset.filter(pk=options['run'])
        if options['company']:
            queryset = queryset.filter(company_id=options['company'])
        if options['pay_period_from']:
            queryset = queryset.filter(pay_period__start_date__gte=options['pay_period_from'])
        if options['pay_period_to']:
            queryset = queryset.filter(pay_period__end_date__lte=options['pay_period_to'])
        if not options['include_locked']:
            queryset = queryset.exclude(status__in=LOCKED_STATUSES)

        return list(queryset.order_by('pay_period__start_date', 'pk'))

    # ------------------------------------------------------------------ one run

    def _run_one(self, run, dry_run):
        locked = run.status in LOCKED_STATUSES
        totals = {'records': 0, 'broken': 0, 'repaired': 0, 'skipped_locked': 0}
        causes = {}

        header = f'Run {run.pk} — {run.run_name} [{run.status}]'
        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING(header))
        if locked:
            self.stdout.write(self.style.WARNING(
                '  Locked run: reported only. Its vouchers are posted and its payslips '
                'approved, so its day counts are left exactly as they were.'))

        records = (
            PayrollRecord.objects
            .filter(payroll_run=run)
            .select_related('employee', 'payroll_run__pay_period')
            .order_by('employee__employee_id')
        )

        broken = []
        for record in records:
            totals['records'] += 1
            problem = self._diagnose(record)
            if problem is None:
                continue
            totals['broken'] += 1
            broken.append(problem)
            for cause in problem['causes']:
                causes[cause] = causes.get(cause, 0) + 1

        for problem in broken:
            self.stdout.write(
                f"  {problem['employee_id']:<12} {'/'.join(problem['causes']):<32} "
                f"{problem['detail']}"
            )

        if not broken:
            self.stdout.write(f"  {totals['records']} record(s) checked, all reconcile.")
            return totals, causes

        if locked:
            totals['skipped_locked'] = len(broken)
        elif not dry_run:
            totals['repaired'] = self._repair(run, broken)
            self.stdout.write(self.style.SUCCESS(
                f"  Repaired {totals['repaired']} record(s)."))

        return totals, causes

    # ------------------------------------------------------------------ diagnosis

    def _diagnose(self, record):
        """What is wrong with one record, or None if it reconciles.

        The recomputation is the authority: it derives every bucket from one pass over the
        period, so if the stored row disagrees with it the stored row is the stale one.
        """
        working_data = PayrollUtils._calculate_working_data(
            record.employee, record.payroll_run.pay_period,
        )
        breakdown = working_data['leave_breakdown']

        causes = []
        details = []

        stored_breakdown_total = sum((record.leave_breakdown or {}).values())
        if stored_breakdown_total != record.days_on_leave:
            causes.append(CAUSE_LEAVE_BREAKDOWN)
            details.append(
                f'breakdown {stored_breakdown_total} != on_leave {record.days_on_leave} '
                f'(-> {sum(breakdown.values())})'
            )

        drifted = [
            f'{field} {getattr(record, field)}->{working_data[field]}'
            for field in CALENDAR_FIELDS
            if getattr(record, field) != working_data[field]
        ]
        if drifted:
            # An unpaid-days difference is its own story — a joiner or leaver whose
            # employment window was not accounted for — and worth counting separately from
            # a calendar that simply predates a holiday-resolver fix.
            causes.append(
                CAUSE_UNPAID_DAYS
                if record.unpaid_days != working_data['unpaid_days']
                else CAUSE_CALENDAR_DRIFT
            )
            details.append(', '.join(drifted))

        if not causes:
            return None

        return {
            'record': record,
            'employee_id': record.employee.employee_id,
            'causes': causes,
            'detail': '; '.join(details),
            'working_data': working_data,
        }

    # ------------------------------------------------------------------ repair

    def _repair(self, run, problems):
        """Rewrite the calendar fields and the breakdown, one transaction per run.

        ``save(update_fields=...)`` rather than a plain save: the record's own ``save()``
        recalculates net salary, and this command must not move a single figure of money.
        """
        with transaction.atomic():
            for problem in problems:
                record = problem['record']
                working_data = problem['working_data']
                for field in CALENDAR_FIELDS:
                    setattr(record, field, working_data[field])
                record.leave_breakdown = working_data['leave_breakdown']
                record.save(
                    update_fields=list(CALENDAR_FIELDS) + ['leave_breakdown', 'updated_at'],
                    skip_recalculate=True,
                )
        return len(problems)
