"""
Turning attendance day counts into money, according to configured rules.

Before this module the mapping was hardcoded in
:mod:`service_payroll.utils.utils_workhours`: absence cost a full day, lateness
read four columns off ``PayrollSettings``, and every other status was
structurally free — ``days_present`` is a *remainder*, so a status with no
explicit deduction simply fell into it and got paid. A half day paid exactly the
same as a full day, and unpaid leave paid exactly the same as paid leave.

Everything here is a pure function of its inputs except :func:`resolve_rules`,
which is one indexed query. That is deliberate: the arithmetic is the part that
has to be provable, and the tests exercise it without a database.

Three things in here are load-bearing beyond the arithmetic:

* :data:`ATTENDANCE_DEDUCTION_DESCRIPTIONS` is the registry the rest of payroll
  reads. ``'Absent Deduction'`` and ``'Late Deduction'`` are frozen strings —
  they are the JSON keys of every stored ``PayrollRecord.attendance_deductions``,
  the keys an operator's manual override arrives under, and the column names in
  every export. Renaming one silently orphans historical records.

* Counts are read from a *partition* of the working days (see
  :func:`counts_for_rules`), never from overlapping sources. ``days_present``
  includes days whose record says ``holiday`` or ``exchanged_leave``, so taking
  both from their own counters and from the remainder would deduct twice for one
  day.

* Rules resolve against ``pay_period.start_date``, never against today, so
  recalculating a historical run reproduces the numbers it was calculated with.
"""

import datetime as dt
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q
from django.utils import timezone

from attendance.models import AttendanceStatus
from service_payroll.utils.utils_payroll.payroll_location import payroll_location

ZERO = Decimal('0.00')

#: The synthetic status for leave taken against a ``CompanyLeavePolicy`` with
#: ``is_paid=False``. Leave is a single status on the attendance record, but payroll
#: has to tell paid leave from unpaid leave and only the leave policy knows which is
#: which — so the split lives here rather than polluting ``AttendanceStatus``, which
#: describes attendance and nothing else.
STATUS_ON_LEAVE_UNPAID = 'on_leave_unpaid'

#: A working day with no attendance record of any kind — see
#: ``PayrollUtils._calculate_working_data``'s ``days_unrecorded``. Like
#: :data:`STATUS_ON_LEAVE_UNPAID` this is not an ``AttendanceStatus``: there is no record
#: to carry a status, which is precisely what defines the bucket.
#:
#: It is priced by a rule like any other status, and **seeded at full pay**, so a company
#: that changes nothing keeps paying these days exactly as it always did. What the rule
#: adds is the ability to decide otherwise: a company that requires attendance to be
#: recorded before it will pay for a day can set this below 100%, and then a pay period the
#: attendance sync never covered stops paying a full month on no evidence. That choice
#: belongs to the company, not to this module — which is why the bucket used to be
#: unpriceable and is now merely free by default.
STATUS_UNRECORDED = 'unrecorded'

#: Every status a rule can be written for. ``AttendancePayrollRule`` takes its
#: ``choices`` from here; the strings themselves still come from ``AttendanceStatus``.
#: This list is also what the payroll settings page offers in its status dropdown
#: (``AttendancePayRulesTab`` reads it through the viewset's choices payload), so a status
#: added here becomes configurable in the UI with no frontend change.
RULE_STATUS_CHOICES = list(AttendanceStatus.choices) + [
    (STATUS_ON_LEAVE_UNPAID, 'On Leave (Unpaid)'),
    (STATUS_UNRECORDED, 'Unrecorded (No Attendance Record)'),
]

MODE_PER_OCCURRENCE = 'PER_OCCURRENCE'
MODE_THRESHOLD = 'THRESHOLD'
MODE_CHOICES = [
    (MODE_PER_OCCURRENCE, 'Percentage of daily wage per day'),
    (MODE_THRESHOLD, 'Penalty once per N days'),
]

#: The ``effective_from`` given to the rules that reproduce the behaviour hardcoded
#: before this module existed. Deliberately far in the past: recalculating *any*
#: historical pay period must resolve them, or an old run would recalculate to
#: different numbers than it was finalised with.
LEGACY_EFFECTIVE_FROM = dt.date(2000, 1, 1)

#: ``{status: description}``. The description is the line item's ``description``,
#: the record's JSON key, the manual-override key and the export column, all at
#: once — which is why the first two entries can never change.
ATTENDANCE_DEDUCTION_DESCRIPTIONS = {
    AttendanceStatus.ABSENT: 'Absent Deduction',
    AttendanceStatus.LATE: 'Late Deduction',
    AttendanceStatus.HALF_DAY: 'Half Day Deduction',
    STATUS_ON_LEAVE_UNPAID: 'Unpaid Leave Deduction',
    AttendanceStatus.ON_LEAVE: 'Leave Deduction',
    AttendanceStatus.EXCHANGED_LEAVE: 'Exchanged Leave Deduction',
    AttendanceStatus.HOLIDAY: 'Holiday Deduction',
    AttendanceStatus.PRESENT: 'Present Day Deduction',
    STATUS_UNRECORDED: 'Unrecorded Deduction',
}

#: The description used for the employment-period proration, which is not a rule
#: and never has been — days outside the employment window are prorated away, not
#: penalised, and the two must stay separately visible on the payslip.
UNPAID_DAYS_DESCRIPTION = 'Unpaid Days (Not Employed)'

#: Every description this module or its caller can emit, for the readers that need
#: to recognise an attendance deduction by name.
ALL_ATTENDANCE_DESCRIPTIONS = (
    [UNPAID_DAYS_DESCRIPTION] + list(ATTENDANCE_DEDUCTION_DESCRIPTIONS.values())
)

#: Attendance deductions that are a *penalty* on a day that was paid, rather than pay for
#: a day that was not earned. Everything else in ``attendance_deductions`` — absence, half
#: days, unpaid leave, unrecorded days, days outside the employment window — is salary the
#: employee never earned, and is what separates ``gross_salary`` (the contractual
#: entitlement) from ``earned_gross`` (what the attendance actually earned).
PENALTY_DESCRIPTIONS = frozenset({ATTENDANCE_DEDUCTION_DESCRIPTIONS[AttendanceStatus.LATE]})


def unearned_amount(attendance_deductions):
    """The part of a record's attendance deductions that is unearned salary, not a penalty.

    Reads the stored dict, so an operator's override on any attendance deduction is
    reflected. Invalid values are skipped, as ``calculate_total_deductions`` does.
    """
    total = ZERO
    for description, value in (attendance_deductions or {}).items():
        if description in PENALTY_DESCRIPTIONS:
            continue
        try:
            total += Decimal(str(value))
        except (ArithmeticError, ValueError, TypeError):
            continue
    return total


#: Order the line items are emitted in. Absent then late first, because that is the
#: order the hardcoded implementation emitted them in and the stored column order of
#: every existing payroll run depends on it. New statuses are **appended** for the same
#: reason: inserting one would shift the deduction columns of every run already stored.
STATUS_EMISSION_ORDER = (
    AttendanceStatus.ABSENT,
    AttendanceStatus.LATE,
    AttendanceStatus.HALF_DAY,
    STATUS_ON_LEAVE_UNPAID,
    AttendanceStatus.ON_LEAVE,
    AttendanceStatus.EXCHANGED_LEAVE,
    AttendanceStatus.HOLIDAY,
    AttendanceStatus.PRESENT,
    STATUS_UNRECORDED,
)


def line_item_type(status, pay_period):
    """The ``line_item_type`` for a status, stamped with the period.

    Keeps the ``MONTHLY-ATTENDANCE-`` prefix that
    ``deductions.ordering.family_for_line_item_type`` classifies as the attendance
    family, and reproduces the exact strings the old code emitted for absence
    (``MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-...``) and lateness.
    """
    slug = str(status).upper().replace('_', '-')
    month = pay_period.start_date.strftime('%B')
    year = pay_period.end_date.year
    return f'MONTHLY-ATTENDANCE-{slug}-DEDUCTION-{month}-{year}'


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def default_rule_specs(payroll_settings, unpaid_leave_effective_from=None):
    """
    The baseline rule set for a company, as plain dicts.

    **Every entry reproduces what the hardcoded implementation did**, so seeding these
    changes nobody's payslip. Absence costs a full day; lateness is the old
    threshold rule read off ``PayrollSettings`` and inactive unless the company had
    ``allow_late_penalty`` on; every other status is seeded at full pay, which costs
    nothing but makes the status visible and editable on the settings page instead of
    being invisibly free.

    The one exception is unpaid leave, which was never modelled at all: nothing read
    ``CompanyLeavePolicy.is_paid``, so a company granting unpaid leave paid full
    salary for it. It is seeded to deduct — but ``unpaid_leave_effective_from`` fences
    it to periods that are still open, so no closed or finalised run can move.

    Returned as dicts rather than instances so the data migration can use them against
    a historical model, which is the only way a migration stays correct as the model
    changes underneath it.
    """
    settings_are_missing = payroll_settings is None
    unpaid_from = unpaid_leave_effective_from or LEGACY_EFFECTIVE_FROM

    def per_occurrence(status, pay_percentage, effective_from=LEGACY_EFFECTIVE_FROM,
                       is_active=True):
        return {
            'status': status,
            'mode': MODE_PER_OCCURRENCE,
            'pay_percentage': Decimal(str(pay_percentage)),
            'occurrence_threshold': 1,
            'penalty_days': Decimal('1'),
            'penalty_percentage': Decimal('100'),
            'effective_from': effective_from,
            'effective_to': None,
            'is_active': is_active,
        }

    specs = [
        # Absence: the whole day, exactly as `salary_per_day * absent_days` did.
        per_occurrence(AttendanceStatus.ABSENT, 0),
    ]

    # Lateness: the old rule, verbatim. Kept even when the company had the penalty
    # switched off, so the settings page shows the numbers it would use if switched on.
    specs.append({
        'status': AttendanceStatus.LATE,
        'mode': MODE_THRESHOLD,
        'pay_percentage': Decimal('100'),
        'occurrence_threshold': (3 if settings_are_missing
                                 else int(payroll_settings.late_days_threshold or 1)),
        'penalty_days': (Decimal('1') if settings_are_missing
                         else Decimal(str(payroll_settings.late_days_amount))),
        'penalty_percentage': (Decimal('80') if settings_are_missing
                               else Decimal(str(payroll_settings.late_penalty_percentage))),
        'effective_from': LEGACY_EFFECTIVE_FROM,
        'effective_to': None,
        'is_active': (False if settings_are_missing
                      else bool(payroll_settings.allow_late_penalty)),
    })

    # Free before, free now. Present at anything other than 100 would be nonsense, but
    # the row exists so the page can list every status rather than a subset.
    #
    # `unrecorded` is in here for exactly that reason: those days were structurally free
    # before this row existed, seeding it at full pay keeps them free, and the row is what
    # lets a company decide they should not be. It is the one status where 100% is a real
    # policy choice rather than a formality, so it must stay at 100 here.
    for status in (AttendanceStatus.HALF_DAY, AttendanceStatus.ON_LEAVE,
                   AttendanceStatus.EXCHANGED_LEAVE, AttendanceStatus.HOLIDAY,
                   AttendanceStatus.PRESENT, STATUS_UNRECORDED):
        specs.append(per_occurrence(status, 100))

    # The one behaviour change, date-fenced by the caller.
    specs.append(per_occurrence(STATUS_ON_LEAVE_UNPAID, 0, effective_from=unpaid_from))

    return specs


def ensure_default_rules(company, payroll_settings=None,
                         unpaid_leave_effective_from=None):
    """
    Give ``company`` the baseline rule set for any status it has no rule for.

    Idempotent, and additive only: an existing rule is never modified or removed, so
    running this against a company that has configured its own policy does nothing.
    Called when a company's ``PayrollSettings`` is first created, and by the data
    migration for companies that already had one.
    """
    from service_payroll.models import AttendancePayrollRule, PayrollSettings

    if payroll_settings is None:
        payroll_settings = PayrollSettings.objects.filter(company=company).first()

    configured = set(
        AttendancePayrollRule.objects.filter(company=company)
        .values_list('status', flat=True)
    )

    created = []
    for spec in default_rule_specs(payroll_settings, unpaid_leave_effective_from):
        if spec['status'] in configured:
            continue
        created.append(AttendancePayrollRule(company=company, **spec))

    if created:
        AttendancePayrollRule.objects.bulk_create(created)
    return created


def _specificity(rule):
    """How narrowly a rule is scoped. Higher wins."""
    return (2 if rule.department_id else 0) + (1 if rule.location_id else 0)


def resolve_rules(company, location, department, as_of_date, cache=None):
    """
    ``{status: AttendancePayrollRule}`` in force for one employee's scope.

    Precedence, applied **per status** so a company can override just ``half_day``
    for one site and inherit everything else:

        department + location  >  department  >  location  >  company-wide

    Ties — two rules at the same specificity — are broken by the later
    ``effective_from``, then by the higher pk. There should not be a tie at all:
    the model's four partial unique constraints make one impossible within a scope.

    ``as_of_date`` must be the pay period's start date. Passing ``today`` would make
    a recalculation of a closed period silently adopt whatever the rules say now.

    ``cache`` is an optional dict a caller processing many employees can pass to
    collapse the query — a payroll run has very few distinct
    ``(company, location, department)`` combinations but many employees.
    """
    from service_payroll.models import AttendancePayrollRule

    company_id = getattr(company, 'pk', company)
    location_id = getattr(location, 'pk', location)
    department_id = getattr(department, 'pk', department)

    key = (company_id, location_id, department_id, as_of_date)
    if cache is not None and key in cache:
        return cache[key]

    candidates = AttendancePayrollRule.objects.filter(
        company_id=company_id,
        is_active=True,
        effective_from__lte=as_of_date,
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=as_of_date)
    ).filter(
        # A rule scoped to a different location or department is not ours. Null means
        # "any", so it always matches.
        Q(location__isnull=True) | Q(location_id=location_id),
    ).filter(
        Q(department__isnull=True) | Q(department_id=department_id),
    )

    resolved = {}
    for rule in candidates:
        current = resolved.get(rule.status)
        if current is None:
            resolved[rule.status] = rule
            continue
        contender = (_specificity(rule), rule.effective_from, rule.pk)
        incumbent = (_specificity(current), current.effective_from, current.pk)
        if contender > incumbent:
            resolved[rule.status] = rule

    if cache is not None:
        cache[key] = resolved
    return resolved


def scope_for_employee(employee):
    """``(location, department)`` to resolve an employee's rules against.

    Location is resolved salary-then-working, the same rule
    ``PayrollUtils._calculate_working_data`` uses to pick the holiday calendar and
    that every payroll eligibility filter uses to decide which run someone belongs
    to. Resolving it differently here would let an employee's holidays and their
    attendance penalties come from two different sites.
    """
    return payroll_location(employee), employee.employee_department


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------

def _as_int(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def counts_for_rules(working_data):
    """
    ``{status: day count}`` — a **partition** of the pay period's working days.

    Every count comes from exactly one place, because a day counted twice is money
    deducted twice:

    * ``absent`` / ``late`` / ``half_day`` come from the top-level ``days_*`` keys,
      not from ``status_counts``. Those four are the only counts an operator may
      edit on the payroll record sheet, and their edited values arrive here through
      exactly those keys.
    * Leave is split paid/unpaid from ``days_on_leave_unpaid``, clamped to the
      (possibly operator-edited) ``days_on_leave`` total. Clamping downward only
      means an operator's edit can never *increase* what the system deducts.
    * ``exchanged_leave`` and ``holiday`` come from ``status_counts`` — they have no
      top-level counter — and are then **subtracted from** ``present``, because
      ``days_present`` is computed as a remainder and already contains them.

    * ``unrecorded`` comes from ``days_unrecorded`` — working days no attendance record
      covers. It is disjoint from all of the above by construction: ``_calculate_working_data``
      derives it as ``total_working_days - recorded_days``, so a day in it has no record
      and therefore cannot be in any of the record-derived counts. That is what makes it
      safe to price here without double-counting.

      It was deliberately left out of this partition for a while, on the grounds that
      deducting pay needs positive evidence and every status here is priced by a rule. The
      reasoning was sound but the conclusion was too strong: it made the bucket
      *unpriceable* rather than *free*, so a company that wants attendance recorded before
      it will pay for a day had no way to say so, and a pay period the sync never covered
      paid a full month on no evidence at all. The rule is now seeded at full pay, which
      preserves exactly that old behaviour by default, and the company decides.

    Reads every key defensively: ``get_employee_salary_for_the_month`` is called
    from tests and from the record-update path with partial dicts.
    """
    status_counts = working_data.get('status_counts') or {}

    exchanged = _as_int(status_counts.get(AttendanceStatus.EXCHANGED_LEAVE))
    holiday = _as_int(status_counts.get(AttendanceStatus.HOLIDAY))

    total_leave = _as_int(working_data.get('days_on_leave'))
    unpaid_leave = min(_as_int(working_data.get('days_on_leave_unpaid')), total_leave)
    paid_leave = total_leave - unpaid_leave

    # Working days with a record of their own are already counted above; whatever is
    # left of the remainder is a day actually worked. Days the sync never covered are
    # not in here - they are `days_unrecorded`, counted separately below.
    present = max(0, _as_int(working_data.get('days_present')) - exchanged - holiday)

    return {
        AttendanceStatus.ABSENT: _as_int(working_data.get('days_absent')),
        AttendanceStatus.LATE: _as_int(working_data.get('days_late')),
        AttendanceStatus.HALF_DAY: _as_int(working_data.get('days_half_day')),
        STATUS_ON_LEAVE_UNPAID: unpaid_leave,
        AttendanceStatus.ON_LEAVE: paid_leave,
        AttendanceStatus.EXCHANGED_LEAVE: exchanged,
        AttendanceStatus.HOLIDAY: holiday,
        AttendanceStatus.PRESENT: present,
        STATUS_UNRECORDED: _as_int(working_data.get('days_unrecorded')),
    }


# ---------------------------------------------------------------------------
# Arithmetic
# ---------------------------------------------------------------------------

def _quantize(amount):
    return Decimal(amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def deduction_for(rule, daily_rate, count):
    """
    ``(amount, explanation, formula)`` for one rule against one day count.

    Returns ``None`` when the rule costs nothing, so a status configured at full pay
    does not emit a zero line item.
    """
    if count <= 0 or not rule.deducts_anything:
        return None

    daily_rate = Decimal(str(daily_rate))
    label = rule.get_status_display()

    if rule.mode == MODE_PER_OCCURRENCE:
        lost_fraction = (Decimal('100') - Decimal(str(rule.pay_percentage))) / Decimal('100')
        amount = _quantize(daily_rate * lost_fraction * count)
        if amount <= ZERO:
            return None
        return (
            amount,
            (f'{label}: {count} day(s). The employee earns '
             f'{rule.pay_percentage}% of the daily wage on such a day, so '
             f'{100 - rule.pay_percentage}% of it is deducted.'),
            (f'{daily_rate:.2f} (daily salary) x {100 - rule.pay_percentage}% x '
             f'{count} (day(s)) = {amount:.2f}'),
        )

    # THRESHOLD
    threshold = max(1, int(rule.occurrence_threshold or 1))
    units = int(count // threshold)
    if units <= 0:
        return None

    penalty_per_unit = (daily_rate
                        * Decimal(str(rule.penalty_days))
                        * (Decimal(str(rule.penalty_percentage)) / Decimal('100')))
    amount = _quantize(penalty_per_unit * units)
    if amount <= ZERO:
        return None

    return (
        amount,
        (f'{label} Days: {count} | Threshold: {threshold} | Penalty Days: {units} | '
         f'Rate: {rule.penalty_percentage}% | Amount: {rule.penalty_days}x daily salary'),
        (f'{daily_rate:.2f} x {rule.penalty_days} x {rule.penalty_percentage}% x '
         f'{units} = {amount:.2f}'),
    )


def build_attendance_line_items(daily_rate, working_data, rules, pay_period,
                                budget=None):
    """
    The attendance deduction line items for one employee's pay period.

    ``rules`` is what :func:`resolve_rules` returned. A status with no rule deducts
    nothing — which is what makes a company that has never configured anything
    behave exactly as it did before this module existed.

    ``budget``, when given, caps the total these items may come to. The caller owns
    the cap (it is a month's salary less whatever proration already took), and an
    item that does not fit is trimmed to the remaining budget rather than dropped,
    so the payslip still names the reason the money went.
    """
    line_items = []
    remaining = None if budget is None else Decimal(str(budget))
    counts = counts_for_rules(working_data)

    for status in STATUS_EMISSION_ORDER:
        rule = rules.get(status)
        if rule is None:
            continue

        computed = deduction_for(rule, daily_rate, counts.get(status, 0))
        if computed is None:
            continue

        amount, explanation, formula = computed

        if remaining is not None:
            if remaining <= ZERO:
                break
            if amount > remaining:
                amount = remaining
                explanation = (
                    f'{explanation} Capped: the total attendance deduction cannot '
                    f'exceed the salary for this period.'
                )
            remaining -= amount

        line_items.append({
            'line_item_type': line_item_type(status, pay_period),
            'description': ATTENDANCE_DEDUCTION_DESCRIPTIONS[status],
            'amount': amount,
            'calculation_type': f'ATTENDANCE_{str(status).upper()}',
            'explanation': explanation,
            'formula': formula,
            'created_at': timezone.now(),
        })

    return line_items


# ---------------------------------------------------------------------------
# Earned pay
# ---------------------------------------------------------------------------

#: What a record's `salary_basis` says its `gross_salary` was built from.
#:
#: ``FULL``   gross = the full contract salary + allowances, and every attendance shortfall
#:            is an amount in ``attendance_deductions``. Every record calculated before
#:            earned pay existed, and hourly-rate employees.
#: ``EARNED`` gross = the salary the attendance earned + allowances. Unpaid days are
#:            reported in ``unpaid_attendance`` for display only - they were never earned,
#:            so there is nothing to deduct - and ``attendance_deductions`` holds only the
#:            penalties (the late rule), which are taken from earned pay.
SALARY_BASIS_FULL = 'FULL'
SALARY_BASIS_EARNED = 'EARNED'

#: Description of the employment-window proration in ``unpaid_attendance``.
NOT_EMPLOYED_STATUS = 'not_employed'

#: ``{description: status}`` of the unpaid amounts an operator may type over on the record
#: sheet. Every other unpaid amount is always priced from the day counts.
OPERATOR_UNPAID_STATUSES = {
    UNPAID_DAYS_DESCRIPTION: NOT_EMPLOYED_STATUS,
    ATTENDANCE_DEDUCTION_DESCRIPTIONS[AttendanceStatus.ABSENT]: AttendanceStatus.ABSENT,
    ATTENDANCE_DEDUCTION_DESCRIPTIONS[STATUS_UNRECORDED]: STATUS_UNRECORDED,
}

#: Key in ``pay_rates`` holding the paid-day equivalent the record sheet cannot edit -
#: weekly and special holidays, paid leave and unpaid leave at their rule. The sheet edits
#: present, late, half day and absent (and derives unrecorded), so it recomputes earned pay
#: live as ``rate x (this + each editable count x its pay%)``.
SHEET_FIXED_PAID_DAYS = '_fixed_paid_days'


def pay_percentage_for(rule):
    """The share of the daily wage a day of this status earns. No rule: a full day."""
    if rule is None:
        return Decimal('100')
    return Decimal(str(rule.pay_percentage if rule.pay_percentage is not None else 100))


def earned_pay(salary, rate, working_data, rules, pay_period, unpaid_days=0):
    """
    What one salaried employee's attendance earned this pay period.

    ``rate`` is the daily wage, unrounded (see :func:`daily_rate`). Every day of the
    partition in :func:`counts_for_rules` earns ``rate x pay%`` of its status's rule -
    present, late, paid leave, holidays and unrecorded days at 100% by default, half days
    and unpaid leave at whatever the company configured, absence at 0% - and so do the
    period's weekly and special holidays inside the employment window, at 100%.

    Three bounds, all on the earned base:

    * it never exceeds the salary - a 31-day month against a 30-day divisor would
      otherwise pay 31 days;
    * a period with nothing unpaid pays exactly the salary - the base is the salary less
      the unpaid days, never re-derived as rate x paid days;
    * it is never zero while there are paid days - if the unpaid days use up the whole
      salary (1 paid + 30 unpaid days in a 31-day month), the paid days are paid at the
      daily rate instead. Only then; otherwise the salary-less-unpaid figure stands.

    Returns a dict:

    ``earned_base``   the salary earned, whole taka.
    ``unpaid_items``  line-item dicts for the days not paid (Absent Deduction, Unpaid Days
                      (Not Employed), ...). Display only: the pay was never earned, so it is
                      not deducted from anything.
    ``penalty_items`` line-item dicts for THRESHOLD rules (the late penalty). These *are*
                      deducted, from the earned pay.
    ``pay_rates``     ``{status: pay%}`` as applied, for the record sheet to recompute live.
    ``explanation`` / ``formula``  for the earned-base line.
    """
    salary = Decimal(str(salary or 0))
    rate = Decimal(str(rate or 0))
    counts = counts_for_rules(working_data)
    paid_holidays = _as_int(working_data.get('weekly_holidays')) + _as_int(working_data.get('special_holidays'))

    earned = rate * paid_holidays
    paid_days = Decimal(paid_holidays)
    pay_rates = {}
    unpaid_items = []
    penalty_rules = {}

    for status in STATUS_EMISSION_ORDER:
        rule = rules.get(status)
        percentage = pay_percentage_for(rule)
        pay_rates[str(status)] = float(percentage)
        count = counts.get(status, 0)

        earned += rate * Decimal(count) * percentage / Decimal('100')
        paid_days += Decimal(count) * percentage / Decimal('100')

        if rule is None:
            continue
        if rule.mode == MODE_THRESHOLD:
            penalty_rules[status] = rule
            continue
        computed = deduction_for(rule, rate, count)
        if computed is None:
            continue
        amount, explanation, formula = computed
        unpaid_items.append({
            'line_item_type': line_item_type(status, pay_period),
            'description': ATTENDANCE_DEDUCTION_DESCRIPTIONS[status],
            'amount': amount,
            'explanation': f'{explanation} Not paid - shown for information, not deducted.',
            'formula': formula,
        })

    unpaid_days = _as_int(unpaid_days)
    if unpaid_days and rate:
        amount = _quantize(rate * unpaid_days)
        unpaid_items.insert(0, {
            'line_item_type': line_item_type(NOT_EMPLOYED_STATUS, pay_period),
            'description': UNPAID_DAYS_DESCRIPTION,
            'amount': amount,
            'explanation': (f'Not employed for {unpaid_days} day(s) of this period. Not paid - '
                            f'shown for information, not deducted.'),
            'formula': f'{rate:.2f} (daily salary) x {unpaid_days} (day(s)) = {amount:.2f}',
        })

    # Monthly salary less every unpaid day (absent, unrecorded, half day, unpaid leave,
    # not employed). Not daily rate x paid days: that re-derived the pay from the days
    # present and drifted from the salary with rounding and month length.
    total_unpaid = sum((item['amount'] for item in unpaid_items), ZERO)
    earned_base = max(ZERO, _quantize(salary - total_unpaid))
    note = ('Nothing unpaid this period, so the full salary is paid.' if not unpaid_items
            else 'Monthly salary less the unpaid days.')
    formula = f'{salary:.2f} (monthly salary) - {total_unpaid:.2f} (unpaid days) = {earned_base:.2f}'

    # Zero-salary floor. In a 31-day month against a 30-day divisor the paid and unpaid
    # days add up to 31, so a leaver with 1 paid day and 30 not-employed days lost the
    # whole salary and was paid nothing for the day worked. Only when the unpaid days
    # use up the entire salary are the paid days paid at the daily rate; every other
    # case keeps `salary - unpaid days` exactly.
    if earned_base == ZERO and paid_days > 0 and rate:
        earned_base = min(salary, _quantize(rate * paid_days))
        note = ('The unpaid days used up the whole salary (a 31-day month counted on a '
                '30-day basis), so the days actually paid are paid at the daily rate.')
        formula = f'{rate:.2f} (daily salary) x {paid_days} (paid days) = {earned_base:.2f}'

    penalty_items = build_attendance_line_items(
        rate, working_data, penalty_rules, pay_period, budget=earned_base,
    )

    fixed_paid_days = Decimal(paid_holidays) + sum(
        (Decimal(counts.get(status, 0)) * pay_percentage_for(rules.get(status)) / Decimal('100')
         for status in (AttendanceStatus.ON_LEAVE, STATUS_ON_LEAVE_UNPAID)),
        Decimal('0'),
    )
    pay_rates[SHEET_FIXED_PAID_DAYS] = float(fixed_paid_days)

    return {
        'earned_base': earned_base,
        'unpaid_items': unpaid_items,
        'penalty_items': penalty_items,
        'pay_rates': pay_rates,
        'per_day_rate': rate,
        'explanation': note,
        'formula': formula,
    }


def daily_rate(employee, structure, pay_period):
    """
    The daily wage the rules are priced against.

    The divisor is a company setting: `use_fixed_30_days` means every month is
    treated as thirty days regardless of its length, which is how a February
    absence and a March absence cost the same. Otherwise it is the pay period's
    own length.

    Lives here, next to the rules that consume it, because three callers need the
    same answer: the payroll run, HR's rule preview, and the employee's own pay
    forecast on their workspace. When it was a private helper on the preview
    viewset, the forecast could only have got it by copying it -- and a forecast
    that divides by a different number than the run is worse than no forecast,
    because it is wrong in a way nobody can see.

    Deliberately **not** rounded. Rounding the rate first and then multiplying rounds
    twice: 29000 / 30 = 967 made 11 unpaid days cost 10,637 instead of 10,633. Each
    amount priced from the rate is rounded once, to the whole taka, where it is made.
    """
    from ...models import PayrollSettings

    settings_row = PayrollSettings.objects.filter(
        company=employee.employee_company,
    ).first()
    if settings_row is not None and settings_row.use_fixed_30_days:
        divisor = 30
    else:
        divisor = (pay_period.end_date - pay_period.start_date).days + 1
    if divisor <= 0:
        return Decimal('0')
    return Decimal(str(structure.salary_amount or 0)) / divisor
