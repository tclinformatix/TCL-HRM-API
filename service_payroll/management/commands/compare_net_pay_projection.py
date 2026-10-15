"""
Prove the net pay projection is the payroll engine: project every employee of a calculated
run with no assumptions and compare against what the run itself produced.

    python manage.py compare_net_pay_projection --run 311
    python manage.py compare_net_pay_projection --period 24 --with-assumptions

Safe on a shared database: every projection is rolled back, and the command checks that
the payroll, attendance, leave and advance tables hold exactly as many rows (and the same
advance balances) afterwards as before. The only trace is advanced id sequences.

A mismatch is either a projection bug or the run being stale — an input (attendance, a
salary, an allowance) changed after the run was calculated. ``--recalculate-check`` tells
the two apart: it recalculates the run's employee inside a rolled-back transaction and
compares the projection against that fresh figure instead.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum

from service_payroll.models import PayrollRecordSystemGenerated, PayrollRun
from service_payroll.utils.utils_payroll.net_pay_projection import (
    FORECAST_SCENARIOS, NetPayProjection, ProjectionOptions,
)


class _Rollback(Exception):
    pass


def _table_state():
    from attendance.models import AttendanceRecord
    from service_leave_management.models import LeaveRequest
    from service_payroll.models import (
        OutstandingDeductions, PayrollLineItem, PayrollRecord, SalaryAdvance, TaxDetails,
    )

    return {
        'payroll_runs': PayrollRun.objects.count(),
        'payroll_records': PayrollRecord.objects.count(),
        'line_items': PayrollLineItem.objects.count(),
        'tax_details': TaxDetails.objects.count(),
        'outstanding': OutstandingDeductions.objects.count(),
        'attendance': AttendanceRecord.objects.count(),
        'leave_requests': LeaveRequest.objects.count(),
        'approved_leave': LeaveRequest.objects.filter(status='Approved').count(),
        'advance_balance': SalaryAdvance.objects.aggregate(t=Sum('remaining_balance'))['t'],
    }


class Command(BaseCommand):
    help = 'Compare the net pay projection against calculated payroll runs.'

    def add_arguments(self, parser):
        parser.add_argument('--run', type=int, action='append', default=[])
        parser.add_argument('--period', type=int, help='Every CALCULATED/FINALIZED run of a period.')
        parser.add_argument('--employees', help='Comma-separated employee ids to limit to.')
        parser.add_argument('--limit', type=int)
        parser.add_argument('--tolerance', type=Decimal, default=Decimal('0'))
        parser.add_argument('--with-assumptions', action='store_true',
                            help='Also show the forecast (assumptions on) next to the actual.')
        parser.add_argument('--recalculate-check', action='store_true',
                            help='On a mismatch, recalculate the employee (rolled back) to '
                                 'tell a stale run from a projection bug.')

    def handle(self, *args, **options):
        runs = PayrollRun.objects.filter(pk__in=options['run']) if options['run'] else \
            PayrollRun.objects.none()
        if options['period']:
            runs = runs | PayrollRun.objects.filter(
                pay_period_id=options['period'], status__in=('CALCULATED', 'FINALIZED'))
        runs = list(runs.select_related('pay_period').distinct())
        if not runs:
            raise CommandError('No runs selected. Pass --run or --period.')

        wanted = {e.strip() for e in (options['employees'] or '').split(',') if e.strip()}
        before = _table_state()
        tolerance = options['tolerance']
        compared = mismatched = skipped = 0

        for run in runs:
            if run.status not in ('CALCULATED', 'FINALIZED'):
                self.stdout.write(self.style.WARNING(
                    f'Run {run.pk} is {run.status}; only CALCULATED/FINALIZED runs are compared.'))
                continue
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'Run {run.pk} "{run.run_name}" — {run.pay_period.period_name}'))
            records = (PayrollRecordSystemGenerated.objects
                       .filter(payroll_run=run)
                       .select_related('employee', 'employee__employee_company')
                       .order_by('employee__employee_id'))
            if wanted:
                records = records.filter(employee__employee_id__in=wanted)
            if options['limit']:
                records = records[:options['limit']]

            for actual in records:
                employee = actual.employee
                result = NetPayProjection(employee, run.pay_period, ProjectionOptions.none()).run()
                if result['scenario'] not in FORECAST_SCENARIOS:
                    skipped += 1
                    self.stdout.write(f'  {employee.employee_id:<12} {result["scenario"]}: '
                                      f'{result.get("reason")}')
                    continue
                compared += 1
                deltas = {
                    'net': Decimal(str(result['net'])) - actual.net_salary,
                    'gross': Decimal(str(result['gross_pay'])) - actual.gross_salary,
                    'deductions': Decimal(str(result['total_deductions'])) - actual.total_deductions,
                }
                bad = {k: v for k, v in deltas.items() if abs(v) > tolerance}
                line = (f'  {employee.employee_id:<12} net {actual.net_salary:>12,.2f} '
                        f'→ {Decimal(str(result["net"])):>12,.2f}')
                if bad:
                    mismatched += 1
                    reason = ''
                    if options['recalculate_check']:
                        fresh = self._fresh_net(run, employee)
                        if fresh is not None and abs(Decimal(str(result['net'])) - fresh) <= tolerance:
                            reason = f'  (stale run: a fresh calculation gives {fresh:,.2f} too)'
                            mismatched -= 1
                    self.stdout.write((self.style.WARNING if reason else self.style.ERROR)(
                        line + '  Δ ' + ', '.join(f'{k} {v:+,.2f}' for k, v in bad.items()) + reason))
                else:
                    self.stdout.write(line + '  ✓')

                if options['with_assumptions']:
                    forecast = NetPayProjection(employee, run.pay_period,
                                                ProjectionOptions(use_cache=False)).run()
                    notes = '; '.join(a['message'] for a in forecast.get('assumptions', [])) or '—'
                    self.stdout.write(f'      forecast net {Decimal(str(forecast.get("net") or 0)):,.2f}'
                                      f'  [{notes}]')

        after = _table_state()
        changed = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
        self.stdout.write('')
        self.stdout.write(f'Compared {compared}, mismatched {mismatched}, skipped {skipped}.')
        if changed:
            raise CommandError(f'Tables changed during the comparison: {changed}')
        self.stdout.write(self.style.SUCCESS('Table state unchanged (rollback verified).'))
        if mismatched:
            raise CommandError(f'{mismatched} projection(s) did not match the run.')

    @staticmethod
    def _fresh_net(run, employee):
        """The employee recalculated on their own run now, rolled back."""
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        result = {}
        try:
            with transaction.atomic():
                records, _ = PayrollUtils.recalculate_employees_on_run(run, [employee])
                if records:
                    result['net'] = records[0].net_salary
                raise _Rollback()
        except _Rollback:
            pass
        except Exception:
            return None
        return result.get('net')
