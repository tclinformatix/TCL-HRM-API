"""
What one employee's salary for one pay period is on course to be — before the run exists.

Two things ask that question: the salary-advance cap (an advance is repaid in full from one
period's salary, so it may not exceed what that salary will be) and the workspace "My pay"
forecast. Both get their answer from here, and this gets it from the payroll engine.

Why the real engine and not a copy
----------------------------------
``PayrollUtils._calculate_employee_payroll`` is not a pure function. It writes the record and
its mirror, line items and ``TaxDetails``, raises carried-forward arrears and pays down
earlier ones in place. A read-only twin would have to restate every step of the deduction
waterfall and would drift from the run the first time either changed — and the advance cap
is only as good as its agreement with the run that will recover the advance.

So, like :mod:`.simulation`, this runs the real calculation on a throwaway DRAFT run inside a
transaction and rolls it back by raising out of it. Nothing it writes is committed or visible
to another connection; ``on_commit`` hooks registered inside are discarded with it. The only
lasting trace is that Postgres sequences advance.

What a forecast knows that a run does not
-----------------------------------------
A run prices the period as recorded. A forecast is asked mid-period, so before calculating it
writes — inside the same rolled-back transaction — what the period is expected to look like:

* **Pending leave is treated as approved.** An absent day the employee has applied for leave
  on is priced as leave, because that is how it will be priced once the leave is approved.
  The leave policy still decides what the day is worth: a paid policy within the remaining
  balance is a paid day; an unpaid policy, or days beyond the balance, are unpaid leave
  (absent, when the company has no unpaid policy to book them against). A day the employee
  actually punched in on is left alone.
* **The rest of the period is worked.** Working days from today on with no record yet are
  written as present. Past days nobody recorded stay with the engine's ``unrecorded`` rule —
  that is a statement about the past the company has already made a policy for.
* **Mess fooding is estimated.** The engine charges only FINALIZED/COLLECTED sheets, which
  mid-period usually means nothing. The draft sheet's running total is used instead, and
  with no sheet at all, the employee's last charged period. Under-estimating it would let an
  advance push the real salary below zero.
* **Earlier periods payroll has not reached yet recover their own advances.** An advance due
  in September is not owed again in October just because September has not been run.

Every assumption made is returned in ``assumptions`` so the screen can say what the figure
rests on. :meth:`ProjectionOptions.none` turns all of them off, which is what the
``compare_net_pay_projection`` command uses to prove the projection equals a real run.
"""

import copy
import dataclasses
import datetime as dt
import hashlib
import json
import logging
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.core.cache import cache
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.db.models import F, Sum
from django.utils import timezone

from service_payroll import payroll_sync
from service_payroll.models import (
    OutstandingDeductions, PayrollRecord, PayrollRun, PayrollSettings, SalaryAdvance,
)

from .deductions import mess_fooding, ordering
from .employment_period import get_paid_window, get_salary_structure_for_period
from .payroll_location import payroll_location

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')

# ── Scenarios ────────────────────────────────────────────────────────────────────────────
#: A forecast was produced.
NORMAL = 'NORMAL'
#: A forecast was produced for an hourly-paid employee (hours are projected from the shift).
HOURLY = 'HOURLY'
#: The employee's payroll for the period is approved: the salary is known, and the route to
#: money before payday is an early payout, not an advance.
EARLY_PAYOUT = 'EARLY_PAYOUT'
#: The salary is paid, or on hold. Nothing more can come out of it.
BLOCKED = 'BLOCKED'
NO_PERIOD = 'NO_PERIOD'
NO_SETTINGS = 'NO_SETTINGS'
NO_STRUCTURE = 'NO_STRUCTURE'
#: The engine could not calculate the employee at all.
ERROR = 'ERROR'

FORECAST_SCENARIOS = (NORMAL, HOURLY)

# ── Assumption codes ─────────────────────────────────────────────────────────────────────
PENDING_LEAVE_PAID = 'PENDING_LEAVE_PAID'
PENDING_LEAVE_UNPAID = 'PENDING_LEAVE_UNPAID'
PENDING_LEAVE_OVER_BALANCE = 'PENDING_LEAVE_OVER_BALANCE'
FUTURE_DAYS_PRESENT = 'FUTURE_DAYS_PRESENT'
MESS_ESTIMATED_DRAFT_SHEET = 'MESS_ESTIMATED_DRAFT_SHEET'
MESS_ESTIMATED_LAST_PERIOD = 'MESS_ESTIMATED_LAST_PERIOD'
PRIOR_PERIODS_RECOVERED = 'PRIOR_PERIODS_RECOVERED'

# ── Warning codes ────────────────────────────────────────────────────────────────────────
TAX_UNAVAILABLE = 'TAX_UNAVAILABLE'
IN_CALCULATED_RUN = 'IN_CALCULATED_RUN'
MESS_SHEET_NOT_FINAL = 'MESS_SHEET_NOT_FINAL'

#: Runs whose records a projection rebuilds from scratch inside its savepoint. APPROVED and
#: PAID runs are never touched: they are routed to EARLY_PAYOUT / BLOCKED first.
_REBUILDABLE_RUN_STATUSES = ('DRAFT', 'CALCULATED', 'FINALIZED')

#: How many unprocessed earlier periods are pre-aged at most. Pay periods are generated a
#: year ahead, but only *past* unprocessed ones lie between the cutoff and the target.
_MAX_PRIOR_PERIODS = 24

CACHE_PREFIX = 'netpay:v1'
CACHE_TTL = 120
_CACHE_DOMAINS = ('attendance', 'employee', 'leave', 'payroll')


@dataclasses.dataclass(frozen=True)
class ProjectionOptions:
    pending_leave: bool = True
    future_present: bool = True
    mess_estimate: bool = True
    prior_periods: bool = True
    use_cache: bool = True

    @classmethod
    def none(cls):
        """No assumptions at all: exactly what a run calculated now would produce."""
        return cls(pending_leave=False, future_present=False, mess_estimate=False,
                   prior_periods=False, use_cache=False)

    def fingerprint(self):
        return ''.join('1' if value else '0' for value in dataclasses.astuple(self)[:4])


class _Discard(Exception):
    """Raised out of the projection's atomic block to roll it back, carrying the result."""

    def __init__(self, result):
        super().__init__('net pay projection rolled back')
        self.result = result


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _json_safe(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def _period_payload(pay_period):
    if pay_period is None:
        return None
    return {
        'id': pay_period.pk,
        'name': pay_period.period_name,
        'from': pay_period.start_date,
        'to': pay_period.end_date,
        'payment_date': pay_period.payment_date,
        'status': pay_period.status,
    }


def _date_range(start, end):
    cursor = start
    while cursor <= end:
        yield cursor
        cursor += dt.timedelta(days=1)


class NetPayProjection:
    """``NetPayProjection(employee, pay_period).run()`` → a JSON-safe dict. Never raises for
    a business state (no structure, already approved…); those come back as ``scenario``."""

    def __init__(self, employee, pay_period, options=None, today=None):
        self.employee = employee
        self.pay_period = pay_period
        self.options = options or ProjectionOptions()
        self.today = today or timezone.localdate()
        self.company = employee.employee_company
        self.assumptions = []
        self.warnings = []
        self.arrears_items = []

    # ── Entry point ──────────────────────────────────────────────────────────────────────

    def run(self):
        early = self._resolve_scenario()
        if early is not None:
            return _json_safe(early)

        key = self._cache_key() if self.options.use_cache else None
        if key:
            cached = cache.get(key)
            if cached is not None:
                return {**cached, 'cached': True}

        result = _json_safe(self._compute())
        if key and result.get('scenario') in FORECAST_SCENARIOS:
            try:
                cache.set(key, result, CACHE_TTL)
            except Exception:
                logger.exception('Could not cache the net pay projection')
        return {**result, 'cached': False}

    # ── Scenario ─────────────────────────────────────────────────────────────────────────

    def _base(self, scenario, reason=None, **extra):
        return {
            'scenario': scenario,
            'reason': reason,
            'employee_id': self.employee.employee_id,
            'pay_period': _period_payload(self.pay_period),
            'assumptions': self.assumptions,
            'warnings': self.warnings,
            'computed_at': timezone.now(),
            **extra,
        }

    def _resolve_scenario(self):
        """The states in which there is nothing to project, or ``None`` to go ahead."""
        from service_payroll.utils.utils_emergency_advance_payout.resolution import (
            employee_record_for_period,
        )
        from .utils_payroll_hold import PayrollHoldUtils

        if self.pay_period is None:
            return self._base(NO_PERIOD, 'No pay period covers this date yet.')

        self.settings = PayrollSettings.objects.filter(company=self.company).first() \
            if self.company else None
        if self.settings is None:
            return self._base(NO_SETTINGS, 'Payroll is not configured for this company yet.')

        self.structure = get_salary_structure_for_period(self.employee, self.pay_period)
        if self.structure is None:
            return self._base(
                NO_STRUCTURE,
                f'No salary structure covers {self.pay_period.period_name}, so there is no '
                'salary to project.',
            )

        record = employee_record_for_period(self.employee, self.pay_period)
        run = record.payroll_run if record else None
        self.real_record = record
        self.real_run = run if run is not None and run.status in _REBUILDABLE_RUN_STATUSES else None

        if run is not None and (run.status == 'PAID' or record.is_paid):
            return self._base(
                BLOCKED, f'The salary for {self.pay_period.period_name} has already been paid.',
                payroll_run=self._run_payload(run, record),
            )
        if run is not None and run.status == 'APPROVED':
            if self.employee.pk in PayrollHoldUtils.active_hold_employee_ids(run):
                return self._base(
                    BLOCKED,
                    f'Your salary for {self.pay_period.period_name} is on hold until HR '
                    'releases it.',
                    payroll_run=self._run_payload(run, record),
                )
            if _money(record.outstanding) <= ZERO:
                # Approved, and nothing is owing: paid out already, or a salary of nil.
                return self._base(
                    BLOCKED, 'Nothing is left to pay on this salary.',
                    payroll_run=self._run_payload(run, record),
                )
            return self._base(
                EARLY_PAYOUT,
                f'The payroll for {self.pay_period.period_name} is already approved, so the '
                'salary is known. Request an early payout to receive it before payday.',
                payroll_run=self._run_payload(run, record),
                net=_money(record.net_salary),
                gross_pay=_money(record.gross_salary),
                outstanding=_money(record.outstanding),
                early_payout_link=f'/salary/my-early-payouts?early_payout_run={run.pk}',
            )
        return None

    @staticmethod
    def _run_payload(run, record=None):
        return {
            'id': run.pk,
            'name': run.run_name,
            'status': run.status,
            'net_salary': _money(record.net_salary) if record is not None else None,
        }

    # ── Cache ────────────────────────────────────────────────────────────────────────────

    def _cache_key(self):
        try:
            from dashboard.core.cache import _domain_fingerprint
            fingerprint = _domain_fingerprint(_CACHE_DOMAINS)
        except Exception:
            return None
        from service_payroll.utils.utils_salary_advance.loan_adjustments import LOAN_OVERRIDES
        from service_payroll.utils.utils_salary_advance.outstanding_skips import SKIP_OVERRIDES

        # HR's loan adjustments for an advance being raised change the salary; saved ones
        # are already in the domain fingerprint.
        overrides = (LOAN_OVERRIDES.get() or {}).get((self.employee.pk, self.pay_period.pk))
        loans = ','.join(f'{pk}={amount}' for pk, (amount, _) in sorted((overrides or {}).items()))
        skips = ','.join(sorted(
            f'{run}|{source}|{key}' for run, key, source
            in (SKIP_OVERRIDES.get() or {}).get((self.employee.pk, self.pay_period.pk), ())
        ))
        raw = (f'{self.employee.pk}:{self.pay_period.pk}:{self.today.isoformat()}:'
               f'{self.options.fingerprint()}:{fingerprint}:{loans}:{skips}')
        return f'{CACHE_PREFIX}:{hashlib.sha1(raw.encode()).hexdigest()}'

    # ── Computation ──────────────────────────────────────────────────────────────────────

    def _compute(self):
        salary_type, _ = self.structure.salary_type
        scenario = HOURLY if salary_type == 'HOURLY_RATE' else NORMAL
        self.paid_start, self.paid_end = get_paid_window(self.employee, self.pay_period)

        token = None
        try:
            with payroll_sync.suppressed():
                with transaction.atomic():
                    # A projection must never stall behind a payroll calculation holding the
                    # same rows. SET LOCAL is undone with the savepoint.
                    if connection.vendor == 'postgresql':
                        with connection.cursor() as cursor:
                            cursor.execute("SET LOCAL lock_timeout = '3s'")

                    flags = self._run_flags()
                    if self.real_run is not None:
                        from .utils_payroll import PayrollUtils
                        # Hand back what this employee's record in the real run consumed,
                        # so the projection starts from the period's opening position.
                        PayrollUtils._reset_calculation_state(self.real_run, employees=[self.employee])
                        if self.real_run.status != 'DRAFT':
                            self.warnings.append({
                                'code': IN_CALCULATED_RUN,
                                'message': (
                                    f'Your payroll is already calculated in "{self.real_run.run_name}". '
                                    'Anything that changes now is picked up when HR recalculates it.'
                                ),
                            })

                    if self.options.prior_periods:
                        self._pre_age_prior_periods()
                    if self.options.pending_leave:
                        self._apply_pending_leave()
                    if self.options.future_present and self.paid_start <= self.paid_end:
                        self._fill_future_days(scenario == HOURLY)
                    if self.options.mess_estimate:
                        token = self._estimate_mess_fooding()

                    record = self._calculate(flags)
                    raise _Discard(self._serialize(record, scenario))
        except _Discard as discarded:
            return discarded.result
        except Exception as error:  # noqa: BLE001 - reported, never raised to the caller
            # The cause is in the log; a database or engine message is no use to the person
            # looking at an advance form, and can expose internals.
            logger.exception('Net pay projection failed for %s', self.employee.employee_id)
            return self._base(
                ERROR,
                'The projected salary could not be worked out right now. Please try again '
                'in a moment.',
            )
        finally:
            if token is not None:
                mess_fooding.PERIOD_OVERRIDES.reset(token)

    def _run_flags(self):
        """The ``include_*`` / rebate / skip-loan options the real run will use.

        A calculated run fixed them at calculation time; anything newer is the Calculate
        modal's defaults, which include everything.
        """
        run = self.real_run
        if run is None or run.status == 'DRAFT':
            return {
                'include_overtime': True, 'include_bonuses': True,
                'include_loans': True, 'include_advances': True,
                'override_rebate': False, 'skip_loan': False,
            }
        return {
            'include_overtime': run.include_overtime,
            'include_bonuses': run.include_bonuses,
            'include_loans': run.include_loans,
            'include_advances': run.include_advances,
            'override_rebate': bool(
                run.override_rebate_requirement
                and run.apply_rebate_for_employees.filter(pk=self.employee.pk).exists()
            ),
            'skip_loan': run.skip_loan_for_employees.filter(pk=self.employee.pk).exists(),
        }

    def _calculate(self, flags):
        """The engine, on a throwaway run. Tax that cannot be computed is reported, not fatal."""
        from .calculation import outstanding as outstanding_recovery
        from .utils_payroll import PayrollUtils

        run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='[projection]',
            status='DRAFT',
        )
        location = payroll_location(self.employee)
        if location is not None:
            run.location.set([location])
        run.employees.set([self.employee])
        # Before calculating, which draws the same rows down.
        self.arrears_items = outstanding_recovery.ArrearsLedger(
            OutstandingDeductions, self.employee, run,
        ).owed_items()

        def attempt(settings):
            with transaction.atomic():
                return PayrollUtils._calculate_employee_payroll(
                    settings, run, self.employee,
                    flags['include_overtime'], flags['include_bonuses'],
                    flags['include_loans'], flags['include_advances'],
                    # A real run's defaults (calculate_payroll_run): taxable.
                    True, True, True,
                    override_rebate=flags['override_rebate'],
                    skip_loan=flags['skip_loan'],
                )

        try:
            record = attempt(self.settings)
        except Exception as error:
            if not self.settings.tax_calculation_enabled:
                raise
            # The usual cause is a company with no tax brackets configured. Retry without
            # tax rather than show nothing; if tax was not the cause this fails again.
            without_tax = copy.copy(self.settings)
            without_tax.tax_calculation_enabled = False
            record = attempt(without_tax)
            self.tax_unavailable = True
            self.warnings.append({
                'code': TAX_UNAVAILABLE,
                'message': ('Tax could not be calculated, so it is not included in this '
                            f'estimate: {error}'),
            })
        if record is None:
            raise RuntimeError('No salary structure covers this pay period.')

        warning = mess_fooding.unready_header_warning(run)
        if warning and not any(a['code'].startswith('MESS_ESTIMATED') for a in self.assumptions):
            self.warnings.append({'code': MESS_SHEET_NOT_FINAL, 'message': warning})
        return record

    # ── (a0) earlier periods payroll has not reached ─────────────────────────────────────

    def _pre_age_prior_periods(self):
        """Recover, in place, the advances that earlier unprocessed periods will recover.

        Only advances: a loan instalment is the same every month until its tail, and loan
        schedules (interest) are not something to re-derive here. The engine's own
        ``_calculate_monthly_advance_deduction`` decides each period's amount.
        """
        from service_payroll.models import PayPeriod
        from service_payroll.utils.utils_salary_advance.utils_advance_recovery_period import (
            employee_recovery_cutoff,
        )
        from .utils_payroll import PayrollUtils

        advances = list(
            SalaryAdvance.objects
            .filter(employee=self.employee, status__in=SalaryAdvance.RECOVERABLE_STATUSES,
                    remaining_balance__gt=0,
                    recovery_start_period__start_date__lt=self.pay_period.start_date)
            .select_related('recovery_start_period', 'employee__employee_company__payroll_settings')
            .order_by('advance_date')
        )
        if not advances:
            return

        earliest = min(advance.recovery_start_period.start_date for advance in advances)
        periods = PayPeriod.objects.filter(
            company=self.company,
            start_date__gte=earliest,
            end_date__lt=self.pay_period.start_date,
        )
        cutoff = employee_recovery_cutoff(self.employee)
        if cutoff:
            periods = periods.filter(start_date__gt=cutoff)
        periods = list(periods.order_by('start_date')[:_MAX_PRIOR_PERIODS])
        if not periods:
            return

        recovered = defaultdict(lambda: ZERO)
        for period in periods:
            for advance in advances:
                amount = PayrollUtils._calculate_monthly_advance_deduction(advance, period)
                if amount > ZERO:
                    amount = min(amount, advance.remaining_balance)
                    advance.remaining_balance -= amount
                    recovered[advance.pk] += amount

        touched = [pk for pk, amount in recovered.items() if amount > ZERO]
        for pk in touched:
            SalaryAdvance.objects.filter(pk=pk).update(
                remaining_balance=F('remaining_balance') - recovered[pk],
                total_recovered=F('total_recovered') + recovered[pk],
            )
        if touched:
            self.assumptions.append({
                'code': PRIOR_PERIODS_RECOVERED,
                'message': (
                    'Advance recoveries due in earlier periods payroll has not reached yet ('
                    + ', '.join(period.period_name for period in periods)
                    + ') are assumed collected there, not here.'
                ),
                'periods': [period.period_name for period in periods],
                'amount': sum(recovered.values(), ZERO),
            })

    # ── (a) pending leave ────────────────────────────────────────────────────────────────

    def _apply_pending_leave(self):
        from attendance.models import AttendanceRecord, AttendanceStatus
        from business_company.models import Holiday
        from service_leave_management.models import (
            CompanyLeavePolicy, EmployeeLeaveBalance, LeaveRequest,
        )
        from service_leave_management.utils.utils_service_leavel_management import (
            approved_attendance_status,
        )

        if self.paid_start > self.paid_end:
            return

        pending = list(
            LeaveRequest.objects
            .filter(employee=self.employee, status='Pending',
                    leave_start_date__lte=self.paid_end,
                    leave_end_date__gte=self.paid_start)
            .select_related('leave_policy')
            .order_by('leave_start_date', 'pk')
        )
        if not pending:
            return

        employee = self.employee
        location = employee.employee_working_location

        # What each (policy, year) can still pay for. Read without the row lock the model's
        # own clean() takes: a forecast must not hold a leave balance hostage.
        budget = {}

        def remaining(policy, year):
            key = (policy.pk, year)
            if key not in budget:
                balance = EmployeeLeaveBalance.objects.filter(
                    employee=employee, leave_policy=policy, year=year,
                ).first()
                budget[key] = (Decimal(str(balance.get_available_balance()))
                               if balance is not None
                               else Decimal(str(policy.leave_days_per_year or 0)))
            return budget[key]

        unpaid_policy = (CompanyLeavePolicy.objects
                         .filter(company=self.company, is_paid=False, is_active=True)
                         .order_by('pk').first())

        existing = {
            record.date: record
            for record in AttendanceRecord.objects.filter(
                employee=employee, date__range=(self.paid_start, self.paid_end),
            )
        }
        worked_statuses = {AttendanceStatus.PRESENT, AttendanceStatus.LATE,
                           AttendanceStatus.HALF_DAY}

        writes = {}            # date -> attendance status
        approved_rows = []     # temporary Approved requests, one per day
        by_code = defaultdict(list)

        for request in pending:
            policy = request.leave_policy
            for day in _date_range(request.leave_start_date, request.leave_end_date):
                chargeable = (policy.include_holidays
                              or not Holiday.is_date_off(self.company, day, location))
                is_paid_day = False
                if chargeable and policy.is_paid:
                    left = remaining(policy, day.year)
                    if left >= 1:
                        budget[(policy.pk, day.year)] = left - 1
                        is_paid_day = True

                if not (self.paid_start <= day <= self.paid_end):
                    continue  # consumed balance, but outside this period
                record = existing.get(day)
                if record is not None and (record.is_locked or record.is_regularized):
                    continue
                if record is not None and record.status in worked_statuses and record.check_in_time:
                    continue  # they came in after all; the leave will not be approved as is

                status = approved_attendance_status(policy, employee, day)
                if status != AttendanceStatus.ON_LEAVE:
                    writes[day] = status
                    continue

                if is_paid_day:
                    writes[day] = status
                    approved_rows.append((policy, day))
                    by_code[PENDING_LEAVE_PAID].append((request, day))
                elif not policy.is_paid:
                    writes[day] = status
                    approved_rows.append((policy, day))
                    by_code[PENDING_LEAVE_UNPAID].append((request, day))
                elif unpaid_policy is not None:
                    writes[day] = status
                    approved_rows.append((unpaid_policy, day))
                    by_code[PENDING_LEAVE_OVER_BALANCE].append((request, day))
                else:
                    writes[day] = AttendanceStatus.ABSENT
                    by_code[PENDING_LEAVE_OVER_BALANCE].append((request, day))

        self._write_attendance(writes, existing)
        if approved_rows:
            LeaveRequest.objects.bulk_create([
                LeaveRequest(employee=employee, leave_policy=policy, leave_start_date=day,
                             leave_end_date=day, leave_days=1, status='Approved',
                             leave_reason='[projection]')
                for policy, day in approved_rows
            ])

        messages = {
            PENDING_LEAVE_PAID: '{n} pending leave day{s} counted as paid leave',
            PENDING_LEAVE_UNPAID: '{n} pending unpaid leave day{s} counted as unpaid',
            PENDING_LEAVE_OVER_BALANCE: ('{n} pending leave day{s} exceed{v} the leave balance '
                                        'and {are} counted as unpaid'),
        }
        for code, rows in by_code.items():
            n = len(rows)
            self.assumptions.append({
                'code': code,
                'message': messages[code].format(
                    n=n, s='' if n == 1 else 's', v='s' if n == 1 else '',
                    are='is' if n == 1 else 'are'),
                'days': n,
                'dates': sorted({day for _, day in rows}),
                'leave_requests': sorted({
                    (request.pk, request.leave_policy.leave_type) for request, _ in rows
                }),
            })

    # ── (b) the rest of the period ───────────────────────────────────────────────────────

    def _fill_future_days(self, hourly):
        from attendance.models import AttendanceRecord, AttendanceStatus

        start = max(self.today, self.paid_start)
        if start > self.paid_end:
            return
        recorded = set(AttendanceRecord.objects.filter(
            employee=self.employee, date__range=(start, self.paid_end),
        ).values_list('date', flat=True))
        missing = [day for day in _date_range(start, self.paid_end) if day not in recorded]
        if not missing:
            return

        hours = None
        if hourly:
            from dashboard.providers.self_service import _current_shift, _expected_hours
            expected = _expected_hours(_current_shift(self.employee, start))
            if expected is None:
                # No schedule to read: the company's standard day. Without hours an hourly
                # employee projects to nothing for every day not yet worked.
                settings = getattr(self.company, 'attendance_settings', None)
                expected = getattr(settings, 'standard_work_hours', None)
            hours = Decimal(str(expected)) if expected is not None else None

        # Written on every missing date; the engine ignores a record on a day off, so only
        # working days are priced. Counted the same way for the message.
        self._write_attendance({day: AttendanceStatus.PRESENT for day in missing}, {},
                               workhours=hours)
        from business_company.models import Holiday
        location = payroll_location(self.employee)
        # The engine's own rule (_calculate_working_data): a holiday, or a weekday the
        # company's attendance settings do not work, is not a working day.
        settings = getattr(self.company, 'attendance_settings', None)
        configured = {str(day).strip().lower() for day in (getattr(settings, 'working_days', None) or [])}
        working = [day for day in missing
                   if not Holiday.is_date_off(self.company, day, location)
                   and (not configured or day.strftime('%A').lower() in configured)]
        if working:
            n = len(working)
            self.assumptions.append({
                'code': FUTURE_DAYS_PRESENT,
                'message': (f'The remaining {n} working day{"" if n == 1 else "s"} of the '
                            'period are assumed worked.'),
                'from': start,
                'to': self.paid_end,
                'days': n,
            })

    def _write_attendance(self, writes, existing, workhours=None):
        from attendance.models import AttendanceRecord

        if not writes:
            return
        updates = defaultdict(list)
        creates = []
        for day, status in writes.items():
            record = existing.get(day)
            if record is not None:
                updates[status].append(record.pk)
            else:
                creates.append(AttendanceRecord(
                    employee=self.employee, date=day, status=status, workhours=workhours,
                    notes='[projection]',
                ))
        for status, pks in updates.items():
            AttendanceRecord.objects.filter(pk__in=pks).update(status=status)
        if creates:
            AttendanceRecord.objects.bulk_create(creates)

    # ── (c) mess fooding ─────────────────────────────────────────────────────────────────

    def _estimate_mess_fooding(self):
        from mess_fooding.models import MessFoodingDebited

        rows = MessFoodingDebited.objects.filter(
            employee=self.employee,
            mess_fooding_header__mess_fooding__company=self.company,
        )
        this_period = rows.filter(mess_fooding_header__pay_period=self.pay_period)
        unready = (this_period
                   .exclude(mess_fooding_header__status__in=mess_fooding.CHARGEABLE_HEADER_STATUSES)
                   .aggregate(total=Sum('amount'))['total'])
        chargeable = (this_period
                      .filter(mess_fooding_header__status__in=mess_fooding.CHARGEABLE_HEADER_STATUSES)
                      .aggregate(total=Sum('amount'))['total'])

        if unready:
            amount = Decimal(unready) + Decimal(chargeable or 0)
            assumption = {
                'code': MESS_ESTIMATED_DRAFT_SHEET,
                'message': ("Mess fooding is taken from this period's sheet, which is not "
                            'finalized yet.'),
                'amount': amount,
            }
        elif chargeable:
            return None  # the engine charges the real figure itself
        else:
            last = (rows
                    .filter(mess_fooding_header__status__in=mess_fooding.CHARGEABLE_HEADER_STATUSES,
                            mess_fooding_header__pay_period__start_date__lt=self.pay_period.start_date)
                    .order_by('-mess_fooding_header__pay_period__start_date')
                    .values_list('mess_fooding_header__pay_period', 'mess_fooding_header__pay_period__period_name')
                    .first())
            if last is None:
                return None
            amount = Decimal(rows.filter(
                mess_fooding_header__status__in=mess_fooding.CHARGEABLE_HEADER_STATUSES,
                mess_fooding_header__pay_period_id=last[0],
            ).aggregate(total=Sum('amount'))['total'] or 0)
            if amount <= ZERO:
                return None
            assumption = {
                'code': MESS_ESTIMATED_LAST_PERIOD,
                'message': (f'No mess fooding sheet for this period yet; estimated from '
                            f'{last[1]}.'),
                'amount': amount,
                'source_period': last[1],
            }

        self.assumptions.append(assumption)
        overrides = dict(mess_fooding.PERIOD_OVERRIDES.get() or {})
        overrides[(self.employee.pk, self.pay_period.pk)] = amount
        return mess_fooding.PERIOD_OVERRIDES.set(overrides)

    # ── Output ───────────────────────────────────────────────────────────────────────────

    def _serialize(self, record, scenario, projected=True):
        from service_payroll.serializers import payroll_record_breakdown

        record = PayrollRecord.objects.get(pk=record.pk)
        estimated_mess = any(a['code'].startswith('MESS_ESTIMATED') for a in self.assumptions)

        earnings, deductions, unpaid = [], [], []
        for item in record.line_items.all().order_by('pk'):
            family = ordering.family_for_line_item_type(item.line_item_type)
            row = {
                'label': item.description,
                'amount': _money(item.amount),
                'explanation': item.explanation,
                'formula': item.formula,
            }
            line_item_type = str(item.line_item_type or '')
            if line_item_type.startswith('MONTHLY-EARNED-'):
                continue  # the earned base itself: reported as `earned_base`, not an earning
            if line_item_type.startswith('MONTHLY-UNPAID-'):
                # Days not paid on an EARNED record: never earned, so neither an earning
                # nor a deduction - listed so the gap to the full salary is explained.
                row['line_item_type'] = item.line_item_type
                unpaid.append(row)
                continue
            if family is None:
                earnings.append(row)
                continue
            if family == ordering.TAX_FAMILY and not item.line_item_type.startswith(
                    'MONTHLY-TAX-'):
                continue  # annual working kept for the audit trail, never deducted
            row.update({
                'family': family,
                'line_item_type': item.line_item_type,
                'estimated': bool(estimated_mess and family == ordering.REGULAR_FAMILY
                                  and mess_fooding.is_mess_fooding_deduction(item.description)),
                'loan_id': item.loan_id,
                'advance_id': item.advance_id,
            })
            deductions.append(row)

        def family_total(family):
            return sum((row['amount'] for row in deductions if row['family'] == family), ZERO)

        tax_paid = _money((record.tax_deductions or {}).get('Monthly Tax'))
        tax_due = _money((record.original_tax_deductions or {}).get('Monthly Tax'))
        carried = {str(k): _money(v)
                   for k, v in (record.outstanding_deductions_for_current_month or {}).items()}

        return self._base(
            scenario,
            basic=_money(self.structure.salary_amount if self.structure is not None
                         else record.base_salary),
            salary_basis=record.salary_basis,
            earned_base=_money(record.earned_base_salary if record.is_earned_basis
                               else record.base_salary),
            unpaid=unpaid,
            unpaid_total=sum((row['amount'] for row in unpaid), ZERO),
            gross_pay=_money(record.gross_salary),
            total_allowances=_money(record.total_allowances),
            total_deductions=_money(record.total_deductions),
            net=_money(record.net_salary),
            carried_forward=carried,
            carried_forward_total=sum(carried.values(), ZERO),
            arrears_items=self.arrears_items,
            earnings=earnings,
            deductions=deductions,
            totals={
                'attendance': family_total(ordering.ATTENDANCE_FAMILY),
                'regular': family_total(ordering.REGULAR_FAMILY),
                'tax': family_total(ordering.TAX_FAMILY),
                'loan': family_total(ordering.LOAN_FAMILY),
                'advance': family_total(ordering.ADVANCE_FAMILY),
                'arrears': family_total(ordering.OUTSTANDING_FAMILY),
            },
            tax={'due': tax_due, 'paid': tax_paid,
                 'unavailable': bool(getattr(self, 'tax_unavailable', False))},
            day_counts={
                'working_days': record.total_working_days,
                'present': record.days_present,
                'late': record.days_late,
                'half_day': record.days_half_day,
                'absent': record.days_absent,
                'on_leave': record.days_on_leave,
                'unrecorded': record.days_unrecorded,
                'unpaid_days': record.unpaid_days,
            },
            breakdown=payroll_record_breakdown(record, projected=projected),
            real_run=self._run_payload(self.real_run) if self.real_run is not None else None,
        )


#: Statement states: the period's payroll is decided, so its figures are facts.
ACTUAL = 'ACTUAL'
STATEMENT_PAID = 'PAID'
STATEMENT_APPROVED = 'APPROVED'
STATEMENT_ON_HOLD = 'ON_HOLD'


class PayrollStatement(NetPayProjection):
    """The salary a period actually produced, once its payroll is approved or paid.

    The same shape as a projection (``scenario`` is ``ACTUAL``; ``breakdown`` keeps the
    payment block), so one view renders a forecast and a payslip alike. ``run()`` returns
    ``None`` while there is no approved or paid record for the period: that is still a
    forecast's to answer.
    """

    def run(self):
        from service_payroll.utils.utils_emergency_advance_payout.resolution import (
            employee_record_for_period,
        )
        from .utils_payroll_hold import PayrollHoldUtils

        if self.pay_period is None:
            return None
        record = employee_record_for_period(self.employee, self.pay_period)
        if record is None:
            return None
        run = record.payroll_run
        if not (record.is_paid or run.status in ('APPROVED', 'PAID')):
            return None

        self.structure = get_salary_structure_for_period(self.employee, self.pay_period)
        self.real_run = None
        if record.is_paid or run.status == 'PAID':
            state = STATEMENT_PAID
        elif self.employee.pk in PayrollHoldUtils.active_hold_employee_ids(run):
            state = STATEMENT_ON_HOLD
        else:
            state = STATEMENT_APPROVED
        outstanding = _money(record.outstanding)

        result = self._serialize(record, ACTUAL, projected=False)
        result.update(
            statement={
                'state': state,
                'payroll_run': self._run_payload(run, record),
                'payment_status': record.payment_status,
                'payment_date': record.payment_date or self.pay_period.payment_date,
                'paid': _money(record.paid_to_date),
                'outstanding': outstanding,
            },
            early_payout_link=(
                f'/salary/my-early-payouts?early_payout_run={run.pk}'
                if state == STATEMENT_APPROVED and outstanding > ZERO else None
            ),
        )
        return _json_safe(result)
