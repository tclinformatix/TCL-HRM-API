"""
The rows of a pay-period recovery sheet, shared by the loan and the advance sheet.

One row per agreement that payroll recovered from, or should have, in one pay period.
Which question the sheet answers depends on whether the period's recoveries are
**posted** — written when a run is approved (see
:data:`~.recovery.RECOVERY_POSTED_RUN_STATUSES`):

* posted   → what the ledger recorded, and an explanation for every agreement that was
  due but has no ledger entry;
* unposted → what is scheduled, projected through any earlier unposted period first.

The outcomes an unrecorded row can take, most specific first:

``Skipped``            loans only — the run suspended this employee's deduction.
``Not Disbursed``      approved but never paid out, so payroll cannot recover it. Shown so a
                       due-looking agreement does not silently vanish; never counted as owed.
``Awaiting Approval``  the employee's run for the period exists but is not approved yet.
``Not in Payroll``     the employee was in no run for the period at all.
``Missed``             in a posted run, due, and nothing was recorded.
"""

from collections import defaultdict

from report_engine.formatting import ZERO, to_decimal

from .filters import EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts
from .recovery import (
    advance_balances_after, loan_balances_after, pending_run_employee_ids,
    loan_skip_key, period_is_posted, run_employee_ids, skipped_employee_ids_by_period,
    unposted_periods_through,
)

NOT_DISBURSED = 'Not Disbursed'
AWAITING_APPROVAL = 'Awaiting Approval'
NOT_IN_PAYROLL = 'Not in Payroll'
SKIPPED = 'Skipped'
SCHEDULED = 'Scheduled'

#: Outcomes that are not a deduction payroll failed to take: the agreement was never paid
#: out, the run that would recover it is not approved yet, or the employee was in no run at
#: all (a location whose run has not been created, or someone who has left). They are shown
#: and counted on their own, never folded into the Not Deducted / Not Recovered total.
NOT_OWED_OUTCOMES = (NOT_DISBURSED, AWAITING_APPROVAL, NOT_IN_PAYROLL)


def _labels(flavour):
    if flavour.key == 'loan':
        return {'full': 'Deducted', 'part': 'Part Deducted', 'missed': 'Missed'}
    return {'full': 'Recovered', 'part': 'Part Recovered', 'missed': 'Not Recovered'}


def _ledger_amounts(flavour, entry):
    """``(amount taken, of which principal)`` for one ledger entry."""
    amount = to_decimal(getattr(entry, flavour.recovery_amount_field))
    if flavour.key == 'loan':
        return amount, to_decimal(entry.principal_amount)
    return amount, amount


def _balances_after(flavour, records, period):
    if flavour.key == 'loan':
        return loan_balances_after(records, period)
    return advance_balances_after(records, period)


def _base_row(flavour, record):
    return {
        **employee_facts(record.employee),
        'record_id': record.pk,
        'record_type': flavour.type_name(record),
        'principal': to_decimal(flavour.principal(record)),
        'installment': to_decimal(record.installment_amount),
    }


def _projected_due(flavour, record, period, unposted):
    """``(balance at start of period, installment due in it)`` for an unposted period.

    Every unposted period before this one takes its installment first, so a loan that
    finishes in November shows nothing due in December.
    """
    balance = to_decimal(record.remaining_balance)
    installment = to_decimal(record.installment_amount)
    anchor = flavour.anchor_fn(record)
    for slot in unposted:
        due = min(installment, balance) if anchor <= slot.end_date else ZERO
        if slot.pk == period.pk:
            return balance, due
        balance -= due
    return balance, ZERO


def sheet_rows(ctx, flavour, period, company, params):
    """Return ``(rows, posted)`` for one period."""
    labels = _labels(flavour)
    posted = period_is_posted(period)
    record_rel = flavour.recovery_record_field

    def scoped(queryset, prefix='employee'):
        queryset = ctx.scope(queryset, company)
        if flavour.has_type:
            loan_type = ctx.resolve_loan_type(params)
            if loan_type:
                field = 'loan_type' if prefix == 'employee' else f'{record_rel}__loan_type'
                queryset = queryset.filter(**{field: loan_type})
        queryset, _ = apply_workforce_filters(queryset, params, prefix=prefix)
        return queryset

    # ── what the ledger recorded, one row per agreement ─────────────────────
    ledger = (flavour.recovery_model.objects
              .filter(pay_period=period)
              .select_related(record_rel,
                              *[f'{record_rel}__{rel}' for rel in EMPLOYEE_SELECT_RELATED],
                              *[f'{record_rel}__{rel}' for rel in flavour.select_related()]))
    ledger = scoped(ledger, prefix=f'{record_rel}__employee')

    taken = defaultdict(lambda: [ZERO, ZERO])
    remarks = defaultdict(list)
    records = {}
    for entry in ledger:
        record = getattr(entry, record_rel)
        records[record.pk] = record
        amount, principal = _ledger_amounts(flavour, entry)
        taken[record.pk][0] += amount
        taken[record.pk][1] += principal
        if entry.remarks:
            remarks[record.pk].append(entry.remarks)

    after = _balances_after(flavour, list(records.values()), period)
    rows = []
    for pk, record in records.items():
        amount, principal = taken[pk]
        balance_after = after[pk]
        balance_before = balance_after + principal
        # A final installment is smaller than the rest, and an arrears collection can make
        # the period's total larger: measure against what was actually due.
        expected = min(to_decimal(record.installment_amount), balance_before)
        shortfall = expected - amount if amount < expected else ZERO
        arrears = amount - expected if amount > expected else ZERO
        remark = '; '.join(remarks[pk])
        if arrears:
            remark = '; '.join(filter(None, [
                remark, f'Includes {arrears:,.2f} of arrears from earlier periods']))
        rows.append({
            **_base_row(flavour, record),
            'installment': expected,
            'amount': amount,
            'shortfall': shortfall,
            'balance_before': balance_before,
            'balance_after': balance_after,
            'outcome': labels['full'] if amount >= expected else labels['part'],
            'remark': remark,
        })

    # ── what was due and has no ledger entry ────────────────────────────────
    skips = (skipped_employee_ids_by_period(company, periods=[period]).get(period.pk, set())
             if flavour.skippable else set())
    in_run = run_employee_ids(period)
    pending = pending_run_employee_ids(period)
    unposted = [] if posted else unposted_periods_through(period)

    candidates = (flavour.model.objects
                  .filter(status__in=flavour.disbursed_statuses)
                  .exclude(pk__in=records.keys())
                  .select_related(*EMPLOYEE_SELECT_RELATED, *flavour.select_related(),
                                  *(('recovery_start_period',) if flavour.key == 'advance'
                                    else ())))
    candidates = [record for record in scoped(candidates)
                  if flavour.anchor_fn(record) <= period.end_date]
    balances = _balances_after(flavour, candidates, period)

    for record in candidates:
        if posted:
            balance = balances[record.pk]
            due = min(to_decimal(record.installment_amount), balance)
        else:
            balance, due = _projected_due(flavour, record, period, unposted)
        if balance <= ZERO or due <= ZERO:
            continue

        employee_id = record.employee_id
        row = {**_base_row(flavour, record), 'installment': due,
               'balance_before': balance}
        if employee_id in skips:
            outcome, amount = SKIPPED, ZERO
            remark = (f'{flavour.noun.title()} deduction skipped for this employee on this '
                      'payroll run')
        elif flavour.key == 'loan' and loan_skip_key(record.pk) in skips:
            outcome, amount = SKIPPED, ZERO
            remark = 'Installment skipped for this period by an approved salary advance'
        elif not posted:
            outcome, amount, remark = SCHEDULED, due, ''
        elif employee_id in pending:
            outcome, amount = AWAITING_APPROVAL, ZERO
            remark = "The employee's payroll run for this period is not approved yet"
        elif employee_id not in in_run:
            outcome, amount = NOT_IN_PAYROLL, ZERO
            remark = 'The employee was not in any payroll run for this period'
        else:
            outcome, amount = labels['missed'], ZERO
            remark = 'No recovery recorded against this pay period'

        row.update({
            'amount': amount,
            'shortfall': ZERO if outcome in (SCHEDULED, *NOT_OWED_OUTCOMES) else due - amount,
            'balance_after': balance - amount,
            'outcome': outcome,
            'remark': remark,
        })
        rows.append(row)

    # ── approved, never paid out ────────────────────────────────────────────
    undisbursed = (flavour.model.objects
                   .filter(status__in=('APPROVED', 'PARTIALLY_DISBURSED'))
                   .exclude(pk__in=records.keys())
                   .select_related(*EMPLOYEE_SELECT_RELATED, *flavour.select_related(),
                                   *(('recovery_start_period',) if flavour.key == 'advance'
                                     else ())))
    for record in scoped(undisbursed):
        if flavour.anchor_fn(record) > period.end_date:
            continue
        balance = to_decimal(record.remaining_balance)
        due = min(to_decimal(record.installment_amount), balance)
        if due <= ZERO:
            continue
        rows.append({
            **_base_row(flavour, record),
            'installment': due,
            'amount': ZERO,
            'shortfall': ZERO,
            'balance_before': balance,
            'balance_after': balance,
            'outcome': NOT_DISBURSED,
            'remark': ('Not fully disbursed — payroll only recovers it once it has been '
                       'paid out in full'
                       if record.status == 'PARTIALLY_DISBURSED' else
                       'Approved but not disbursed — payroll only recovers it once it '
                       'has been paid out'),
        })

    return rows, posted


def exception_rank(row, labels):
    """Sort key: exceptions first, then routine rows, each by employee."""
    routine = (labels['full'], SCHEDULED)
    return (row['outcome'] in routine, row['outcome'], row['employee_code'])


__all__ = [
    'NOT_DISBURSED', 'AWAITING_APPROVAL', 'NOT_IN_PAYROLL', 'SKIPPED', 'SCHEDULED',
    'NOT_OWED_OUTCOMES', 'sheet_rows', 'exception_rank',
]
