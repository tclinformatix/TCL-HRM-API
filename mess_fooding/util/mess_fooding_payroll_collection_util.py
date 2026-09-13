"""
Record — and read back — what a payroll run collected for meals.

Two halves of the same fact used to live apart. The mess fooding sheet knew what each
employee owed (:class:`MessFoodingDebited`); payroll knew it had withheld it, marked the
header COLLECTED and put the money in the ledger. Nothing joined them, so the mess fooding
pages could not answer the one question the people running the canteen actually ask: *did
payroll collect this month's money, how much, and is it posted?*

:func:`record_collections` is called from payroll approval, which is the moment both halves
are known. :func:`collections_for_headers` is what the read side calls, and it resolves the
voucher for each run through :class:`ERPVoucherReference`'s natural key — so voucher status
is whatever ``refresh_payroll_run_statuses`` last polled, with nothing here to keep in sync.

**Why the amount is recomputed rather than copied from the sheet.** A salary that cannot
cover its deductions short-pays them, and the remainder goes to arrears; the accrual voucher
credits what was *actually* withheld. Copying the debited figure would produce a report that
does not tie to the voucher beside it, which is worse than no report. Both numbers are
stored and the difference is the shortfall.
"""

import logging
from decimal import Decimal

from django.db import transaction

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')


def _money(value):
    try:
        return Decimal(str(value or '0')).quantize(Decimal('0.01'))
    except Exception:
        return ZERO


def _collected_per_employee(payroll_run):
    """``{employee_id: amount}`` mess fooding actually withheld by this run.

    Read off each record's ``regular_deductions``, which is the same dict the accrual payload
    is built from — so this figure and the voucher's cannot disagree. Recognised with
    ``is_mess_fooding_deduction`` rather than a string compare here, so the one definition of
    the name serves the payroll engine, the accrual payload and this.
    """
    from service_payroll.models import PayrollRecord
    from service_payroll.utils.utils_payroll.deductions.mess_fooding import (
        is_mess_fooding_deduction,
    )

    collected = {}
    records = (
        PayrollRecord.objects
        .filter(payroll_run=payroll_run)
        .values_list('employee_id', 'regular_deductions')
    )
    for employee_id, regular_deductions in records:
        for label, value in (regular_deductions or {}).items():
            if is_mess_fooding_deduction(label):
                amount = _money(value)
                if amount:
                    collected[employee_id] = collected.get(employee_id, ZERO) + amount
    return collected


def _allocate_per_employee_header(charged, collected_per_employee):
    """``{(employee_id, header_id): amount}`` — one employee's deduction split by header.

    Split in proportion to what each header charged them, because that is the only thing
    that says how much of one deduction belonged where: payroll withholds a single "Mess
    Fooding" figure per employee, and the sheets it came from are what apportion it.

    The last header of a multi-header employee takes the rounding remainder rather than the
    ratio, so each employee's allocations sum to their withheld amount exactly. Summed over
    everyone, the header totals therefore equal what the run withheld — the figure the
    accrual voucher credits.

    An employee charged nothing at all cannot have their deduction apportioned, so it is
    left out rather than spread evenly; a zero charge with a non-zero deduction would mean
    the two sides disagree about who owed what, which is not something to paper over.
    """
    by_employee = {}
    for (header_id, employee_id), amount in charged.items():
        by_employee.setdefault(employee_id, []).append((header_id, amount))

    allocations = {}
    for employee_id, entries in by_employee.items():
        collected = collected_per_employee.get(employee_id, ZERO)
        if not collected:
            continue

        total_charged = sum((amount for _, amount in entries), ZERO)
        if total_charged <= ZERO:
            continue

        # Ordered so the remainder lands somewhere stable rather than on whichever header
        # the dict happened to yield last.
        entries = sorted(entries, key=lambda entry: entry[0])
        running = ZERO
        for index, (header_id, amount) in enumerate(entries):
            if index == len(entries) - 1:
                share = collected - running
            else:
                share = _money(collected * amount / total_charged)
                running += share
            key = (employee_id, header_id)
            allocations[key] = allocations.get(key, ZERO) + share

    return allocations


def _allocate_per_header(charged, collected_per_employee):
    """``{header_id: amount}`` — :func:`_allocate_per_employee_header` totalled by header."""
    allocations = {}
    for (_employee_id, header_id), share in _allocate_per_employee_header(
            charged, collected_per_employee).items():
        allocations[header_id] = allocations.get(header_id, ZERO) + share
    return allocations


def _charged_by_header_employee(payroll_run, header_ids):
    """``{(header_id, employee_id): amount charged}`` for this run's own employees.

    Keyed on the pair, not on the employee: an employee can be charged under two headers in
    one period — a transfer between sites the run covers both of — and 11 of 213 were, on
    the run this was first measured against.
    """
    from mess_fooding.models import MessFoodingDebited

    employee_ids = set(payroll_run.employees.values_list('pk', flat=True))
    charged = {}
    for header_id, employee_id, amount in (
        MessFoodingDebited.objects
        .filter(mess_fooding_header_id__in=list(header_ids), employee_id__in=employee_ids)
        .values_list('mess_fooding_header_id', 'employee_id', 'amount')
    ):
        key = (header_id, employee_id)
        charged[key] = charged.get(key, ZERO) + _money(amount)
    return charged


def mess_fooding_splits_for_run(payroll_run):
    """``{employee_id: [{'location_ref', 'location_name', 'amount'}, ...]}`` for the accrual.

    What each employee's mess fooding deduction owes to each mess they were fed by, so the
    accrual voucher can credit the *mess's* cost centre rather than the employee's.

    That distinction is the whole point. The company advances the mess's money against the
    site running the mess, and the accounts team's own recovery entries credit that same
    site back ("Adj. of Mess Fooding Advance from Salary of April-26 - DNCC"), which is what
    lets the advance clear per project. Crediting the eater's site instead would leave the
    mess's site permanently in debit and the eater's in credit — and people do eat at a mess
    that is not their own site: on the run this was built against, 73,922 of 726,288 did.

    Deliberately shares :func:`_allocate_per_employee_header` with the collection rows, so
    the figure the mess fooding page reports for a header and the figure the voucher credits
    for that site are the same number by construction, not by coincidence.
    """
    from mess_fooding.models import MessFoodingHeader
    from service_payroll.utils.utils_payroll.deductions.mess_fooding import (
        CHARGEABLE_HEADER_STATUSES,
    )

    headers = list(
        MessFoodingHeader.objects
        .filter(
            pay_period=payroll_run.pay_period,
            mess_fooding__company=payroll_run.company,
            status__in=CHARGEABLE_HEADER_STATUSES,
        )
        .select_related('mess_fooding__location')
    )
    if not headers:
        return {}

    location_of_header = {
        h.pk: (
            str(getattr(h.mess_fooding.location, 'pk', '') or ''),
            getattr(h.mess_fooding.location, 'name', '') or '',
        )
        for h in headers
    }

    charged = _charged_by_header_employee(payroll_run, list(location_of_header))
    collected = _collected_per_employee(payroll_run)

    splits = {}
    for (employee_id, header_id), amount in _allocate_per_employee_header(
            charged, collected).items():
        if amount <= ZERO:
            continue
        location_ref, location_name = location_of_header.get(header_id, ('', ''))
        splits.setdefault(employee_id, []).append({
            'location_ref': location_ref,
            'location_name': location_name,
            'amount': amount,
        })
    return splits


@transaction.atomic
def record_collections(payroll_run, header_ids):
    """Write one collection row per header this run charged. Returns the rows written.

    ``header_ids`` is what approval just marked COLLECTED, so the two cannot drift: a header
    that was not collected gets no row, and every header that was gets exactly one.

    Rewritten rather than accumulated. A reversal deletes these rows
    (:func:`clear_collections`), but a re-approval that somehow reaches here twice must leave
    one row saying what was collected, not two saying it twice — everything in this module is
    an absolute statement about a run, unlike the balance decrements around it.
    """
    from mess_fooding.models import MessFoodingPayrollCollection

    header_ids = list(header_ids or [])
    if not header_ids:
        return []

    collected_per_employee = _collected_per_employee(payroll_run)
    charged = _charged_by_header_employee(payroll_run, header_ids)

    per_header = {}
    for (header_id, employee_id), amount in charged.items():
        bucket = per_header.setdefault(header_id, {'debited': ZERO, 'employees': set()})
        bucket['debited'] += amount
        bucket['employees'].add(employee_id)

    # What each employee's withheld amount contributes to each of their headers, split in
    # proportion to what that header charged them.
    #
    # Attributing the whole deduction to every header the employee appears under would
    # double-count it: on that same run the header totals came to 880,924 against a payroll
    # that withheld 832,401. The invariant this restores is that the header amounts sum to
    # exactly what the run withheld — which is what the accrual voucher credits, so a report
    # built on these rows ties to the ledger.
    allocations = _allocate_per_header(charged, collected_per_employee)

    MessFoodingPayrollCollection.objects.filter(
        payroll_run=payroll_run, mess_fooding_header_id__in=header_ids,
    ).delete()

    rows = []
    for header_id, bucket in per_header.items():
        rows.append(MessFoodingPayrollCollection(
            mess_fooding_header_id=header_id,
            payroll_run=payroll_run,
            amount=allocations.get(header_id, ZERO),
            debited_amount=bucket['debited'],
            employee_count=len(bucket['employees']),
        ))

    if rows:
        MessFoodingPayrollCollection.objects.bulk_create(rows)
        logger.info(
            "Recorded mess fooding collection for run %s: %s header(s), %s total",
            payroll_run.pk, len(rows), sum((r.amount for r in rows), ZERO),
        )
    return rows


def clear_collections(payroll_run, header_ids=None):
    """Drop this run's collection rows. Called when a run is reversed.

    The header goes back to FINALIZED and the voucher is reversed, so a row still claiming
    payroll collected the money would be the one place still saying it did.
    """
    from mess_fooding.models import MessFoodingPayrollCollection

    queryset = MessFoodingPayrollCollection.objects.filter(payroll_run=payroll_run)
    if header_ids is not None:
        queryset = queryset.filter(mess_fooding_header_id__in=list(header_ids))
    deleted, _ = queryset.delete()
    return deleted


def collections_for_headers(header_ids):
    """``{header_id: [collection dict, ...]}`` for the mess fooding pages and exports.

    Each dict carries the run, what was collected, and the accrual voucher's number and
    status where one exists. The voucher is looked up by ``(SOURCE_PAYROLL_ACCRUAL, run id)``
    — its unique key — rather than through a stored FK, so a voucher posted, reversed or
    cancelled after this row was written reports its *current* state with no update here.
    """
    from mess_fooding.models import MessFoodingPayrollCollection
    from service_payroll.models import ERPVoucherReference

    header_ids = list(header_ids or [])
    if not header_ids:
        return {}

    rows = list(
        MessFoodingPayrollCollection.objects
        .filter(mess_fooding_header_id__in=header_ids)
        .select_related('payroll_run', 'payroll_run__pay_period')
    )
    if not rows:
        return {}

    vouchers = {
        reference.source_id: reference
        for reference in ERPVoucherReference.objects.filter(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id__in=[str(row.payroll_run_id) for row in rows],
        )
    }

    by_header = {}
    for row in rows:
        run = row.payroll_run
        voucher = vouchers.get(str(row.payroll_run_id))
        by_header.setdefault(row.mess_fooding_header_id, []).append({
            'collection_id': row.pk,
            'payroll_run_id': row.payroll_run_id,
            'payroll_run_name': getattr(run, 'run_name', '') or '',
            'payroll_run_status': getattr(run, 'status', '') or '',
            'pay_period': getattr(getattr(run, 'pay_period', None), 'period_name', '') or '',
            'amount': str(row.amount),
            'debited_amount': str(row.debited_amount),
            'shortfall': str(row.shortfall),
            'employee_count': row.employee_count,
            'collected_at': row.collected_at.isoformat() if row.collected_at else None,
            # None where the accrual has not been attempted yet, or never succeeded. That is
            # a real and reportable state — "collected from salary, not yet in the ledger".
            'voucher_no': voucher.voucher_no if voucher else None,
            'voucher_status': voucher.status if voucher else None,
            'journal_entry_id': voucher.journal_entry_id if voucher else None,
        })
    return by_header
