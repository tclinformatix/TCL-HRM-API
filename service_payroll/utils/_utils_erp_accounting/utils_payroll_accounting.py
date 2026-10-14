"""
Turn HRM payroll records into the payloads ERP's posting services expect.

A payroll record and a journal voucher describe the same month from two directions. HRM
stores what each person earned and what was taken off them; ERP needs those same figures
arranged so that debits equal credits, per employee, to the paisa. This module is where the
two meet, and almost all of it is about that last clause.

**Where the amounts come from.** ``PayrollLineItem`` rows carry real ``allowance_type`` /
``deduction_type`` foreign keys, so where they exist a component maps to a specific GL
account by id. Where they do not — and on the current data none exist at all — the
label-keyed JSON dicts on ``PayrollRecord`` are used instead, with no component id, so ERP
falls back to the configured catch-all account. Both paths are needed: the id path is the
one worth having, the JSON path is the one that runs today.

**Why the totals need reconciling.** ``PayrollRecord.calculate_net_salary`` quantises to a
whole taka while every component carries two decimals, so a fractional deduction leaves net
pay a few paisa away from ``earnings - deductions``. ERP refuses an employee whose figures
do not balance exactly, and it is right to: a voucher that does not balance is not an
accounting record. So the residual is measured, and — when it is small enough to be the
rounding it looks like — sent as its own visible component rather than smeared into basic
salary. Anything larger is a data defect and is refused here, in HRM's own terms, before a
request is made.
"""

import hashlib
import logging
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')

# How far net pay may sit from earnings-minus-deductions before it stops being rounding.
# One taka: the quantise that causes it can move the figure by at most half of one, and two
# roundings compound, so anything beyond this is arithmetic that went wrong somewhere else.
ROUNDING_TOLERANCE = Decimal('1.00')

# Component id the rounding residual is mapped under. Not a real AllowanceType/DeductionType
# id, so it falls through to the configured catch-all account unless an admin deliberately
# maps 'ROUNDING' to a round-off account in ERP's Payroll Component Account Map.
ROUNDING_REF_ID = 'ROUNDING'

# Component id mess fooding is mapped under, so ERP can post it to an account of its own
# instead of the other-deductions catch-all.
#
# Like ROUNDING this is a sentinel rather than a DeductionType id, and for the same reason:
# a mess fooding charge is not built from a DeductionType at all. The payroll engine emits
# it from the mess_fooding module's own tables (see
# `utils_payroll.deductions.mess_fooding`), so the line item carries no `deduction_type` FK
# and nothing identified it on the wire — it reached ERP as an anonymous entry in the
# label-keyed `deductions` list, indistinguishable from any other regular deduction, and
# landed in whatever catch-all account was configured. The canteen's money was in the
# ledger but had no account of its own to be read from.
MESS_FOODING_REF_ID = 'MESS_FOODING'


def money(value):
    """Two decimal places, ROUND_HALF_UP — the precision every amount is compared at."""
    return Decimal(str(value or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _sum_json(field):
    """Total of one of PayrollRecord's label-keyed JSON dicts, ignoring unparseable values."""
    total = ZERO
    for value in (field or {}).items():
        try:
            total += money(value[1])
        except Exception:
            continue
    return total


def _components_from_json(field, mark_mess_fooding=False):
    """
    ``[{'component_ref_id': None, 'label': ..., 'amount': ...}]`` from a JSON dict.

    No component id, because the dict is keyed by label — ERP maps these to the configured
    default account for their kind, which is exactly what a catch-all default is for.

    Mess fooding is the exception: with ``mark_mess_fooding``, a label naming it is given the
    :data:`MESS_FOODING_REF_ID` sentinel so ERP can route it to its own account. Recognised
    with ``deductions.mess_fooding.is_mess_fooding_deduction`` rather than by comparing
    strings here, so the one definition of the name serves both the payroll engine and this.

    Off by default, and passed only for ``regular_deductions`` — the one dict the mess
    fooding charge is written into. An *allowance* a company happens to have named "Mess
    Fooding" is a meal benefit paid out, not meal money withheld, and must not be routed to
    the collection account.
    """
    from service_payroll.utils.utils_payroll.deductions import mess_fooding

    components = []
    for label, value in (field or {}).items():
        amount = money(value)
        if amount == ZERO:
            continue
        components.append({
            'component_ref_id': (
                MESS_FOODING_REF_ID
                if mark_mess_fooding and mess_fooding.is_mess_fooding_deduction(label)
                else None
            ),
            'label': str(label),
            'amount': str(amount),
        })
    return components


def _loan_repayments_for(record):
    """
    LoanRepayment rows written for this payroll record, if approval has already run.

    Empty before approval — the accrual posts after it, so in practice these exist — and
    empty for a company with interest off, where the loan line items are the whole story.
    """
    from service_payroll.models import LoanRepayment

    return list(LoanRepayment.objects.filter(payroll_record=record))


def _advance_recoveries_for(record):
    """
    AdvanceRecovery rows written for this payroll record, if approval has already run.

    The advance counterpart of ``_loan_repayments_for``. Empty before approval, and empty for
    a record with no advance to recover.
    """
    from service_payroll.models import AdvanceRecovery

    return list(AdvanceRecovery.objects.filter(payroll_record=record))


def _month_tag(payroll_run, kind):
    """
    The composed ``line_item_type`` the payroll code writes, e.g. ``MONTHLY-LOAN-July-2026``.

    Built from the same expression as ``_process_financial_updates`` and ``mark_as_paid`` so
    the three cannot drift into disagreeing about which line items are loans.
    """
    return (
        f"MONTHLY-{kind}-"
        f"{payroll_run.pay_period.start_date.strftime('%B')}-"
        f"{payroll_run.pay_period.end_date.year}"
    )


def _line_item_components(line_items, type_field):
    """
    Components from typed line items, grouped by the referenced type id.

    Several line items can share a type (two bonuses in one month); they become one
    component, because they post to one account.
    """
    grouped = {}
    for item in line_items:
        ref_id = getattr(item, f'{type_field}_id', None)
        amount = money(item.amount)
        if amount == ZERO:
            continue
        key = str(ref_id) if ref_id else f"label:{item.description}"
        if key in grouped:
            grouped[key]['amount'] += amount
        else:
            grouped[key] = {
                'component_ref_id': str(ref_id) if ref_id else None,
                'label': item.description or 'Payroll component',
                'amount': amount,
            }
    return [
        {**row, 'amount': str(row['amount'])}
        for row in grouped.values()
    ]


def _split_mess_fooding_by_mess(components, splits):
    """Replace the single mess fooding component with one per mess that fed this employee.

    Each carries ``cost_center_location_ref``: the location of the mess fooding sheet the
    money was charged under, which ERP resolves to a cost centre for that line alone. The
    rest of the employee's lines keep their own cost centre — the salary expense belongs to
    the project that employs them, but the recovery belongs to the project that fronted the
    food, because that is the project whose advance it clears.

    ``splits`` comes from ``mess_fooding_payroll_collection_util.mess_fooding_splits_for_run``
    — the same apportionment the mess fooding page reports, so the two cannot diverge.

    If the split is unavailable or does not add up to the deduction, the original component
    is left alone: a voucher that credits the right total to a less precise cost centre is
    a far better failure than one that silently credits a different total.
    """
    if not splits:
        return components

    out, mess = [], []
    for component in components:
        if component.get('component_ref_id') == MESS_FOODING_REF_ID:
            mess.append(component)
        else:
            out.append(component)

    if not mess:
        return components

    deducted = sum((money(c['amount']) for c in mess), ZERO)
    allocated = sum((money(s['amount']) for s in splits), ZERO)
    if deducted != allocated:
        logger.warning(
            "Mess fooding split does not match the deduction (%s split vs %s deducted); "
            "posting it against the employee's own cost centre instead.",
            allocated, deducted,
        )
        return components

    for split in splits:
        out.append({
            'component_ref_id': MESS_FOODING_REF_ID,
            'label': (
                f"Mess Fooding - {split['location_name']}"
                if split.get('location_name') else 'Mess Fooding'
            ),
            'amount': str(money(split['amount'])),
            'cost_center_location_ref': split.get('location_ref') or None,
        })
    return out


def _payroll_location_ref(record):
    """The record's snapshotted payroll location as ERP's reference id, or ``None``."""
    return str(record.payroll_location_id) if record.payroll_location_id else None


def _employee_accrual_row(record, payroll_run, line_items_by_type, mess_fooding_splits=()):
    """
    One employee's slice of the accrual voucher, balanced.

    Earnings are decomposed on the debit side and net pay plus every deduction on the credit
    side; the two must come to the same number. See the module docstring for why they might
    not, and what is done about it.
    """
    employee_id = record.employee.employee_id

    # ── Earnings ────────────────────────────────────────────────────────────
    # The salary the gross was built from. An EARNED record paid rate x paid days and never
    # deducted its unpaid days (they are display-only `unpaid_attendance`), so posting the
    # full contract salary would leave the employee unbalanced by exactly those days.
    base_salary = money(record.earned_base_salary
                        if getattr(record, 'is_earned_basis', False) else record.base_salary)
    overtime = _sum_json(record.overtime)
    bonus = _sum_json(record.bonuses)

    allowances = _components_from_json(record.allowances)
    # Counts toward total_allowances in HRM's own arithmetic, so it has to be on the debit
    # side or the employee will not balance. It is a top-up paid to the employee, which
    # makes it an allowance for accounting purposes whatever it is called upstream.
    allowances += _components_from_json(record.remaining_amount_after_company_tax_policy)

    typed_allowances = _line_item_components(
        line_items_by_type.get('ALLOWANCE', []), 'allowance_type')
    if typed_allowances:
        # Typed line items are the better answer where they exist: they carry a real
        # AllowanceType id, so each maps to its own GL account instead of the catch-all.
        allowances = typed_allowances

    earnings = (
        base_salary + overtime + bonus
        + sum((money(a['amount']) for a in allowances), ZERO)
    )

    # ── Deductions ──────────────────────────────────────────────────────────
    tax = _sum_json(record.tax_deductions)

    loan_principal = _sum_json(record.loan_deductions)
    loan_items = line_items_by_type.get(_month_tag(payroll_run, 'LOAN'), [])
    if loan_items:
        loan_principal = sum((money(i.amount) for i in loan_items), ZERO)

    # Once payroll is approved, LoanRepayment rows carry the authoritative principal/interest
    # split for the period — that is what settle_installment wrote from the amortization
    # schedule. Prefer them: principal settles a receivable while interest is income, and
    # they credit different accounts, so guessing the split would misstate both.
    loan_interest = ZERO
    repayments = _loan_repayments_for(record)
    if repayments:
        loan_principal = sum((money(r.principal_amount) for r in repayments), ZERO)
        loan_interest = sum((money(r.interest_amount) for r in repayments), ZERO)

    advance_recovery = _sum_json(record.advance_deductions)
    advance_items = line_items_by_type.get(_month_tag(payroll_run, 'ADVANCE'), [])
    if advance_items:
        advance_recovery = sum((money(i.amount) for i in advance_items), ZERO)

    # AdvanceRecovery rows are the authority once approval has written them, for the same
    # reason LoanRepayment rows are above. `utils_payroll_approval` writes each row from the
    # same figure that decrements `SalaryAdvance.total_recovered`, in one loop — so crediting
    # the receivable from these rows is what guarantees the ledger reduces it by exactly what
    # HRM reduced the advance by, and no later edit to the record's JSON or its line items can
    # put the two out of step.
    #
    # If they ever do disagree, the balance check below refuses the run naming the employee
    # rather than posting either figure. That is the point of preferring an authoritative
    # source: a divergence becomes visible instead of quietly misstating the receivable.
    recoveries = _advance_recoveries_for(record)
    if recoveries:
        advance_recovery = sum((money(r.amount_recovered) for r in recoveries), ZERO)

    # Everything else withheld. Loan, advance and tax are already accounted for above and
    # post to their own accounts, so they must not appear here as well.
    other_deductions = (
        _components_from_json(record.regular_deductions, mark_mess_fooding=True)
        + _components_from_json(record.outstanding_deductions)
        + _components_from_json(record.attendance_deductions)
    )
    other_deductions = _split_mess_fooding_by_mess(other_deductions, mess_fooding_splits)

    net_salary = money(record.net_salary)
    # Every credit leg, including interest. Interest is part of what was withheld from the
    # employee — it just credits income rather than the receivable — so leaving it out here
    # makes a correct payroll look short by exactly the interest.
    credits = (
        net_salary + tax + loan_principal + loan_interest + advance_recovery
        + sum((money(d['amount']) for d in other_deductions), ZERO)
    )

    # ── Reconcile ───────────────────────────────────────────────────────────
    residual = earnings - credits
    if residual != ZERO:
        if abs(residual) > ROUNDING_TOLERANCE:
            raise ValidationError(
                f"Payroll figures for employee {employee_id} "
                f"({record.employee.employee_full_name()}) do not add up: earnings "
                f"{earnings} but net pay plus deductions {credits}, a difference of "
                f"{residual}. That is too large to be rounding, so the record itself is "
                f"wrong — recalculate this payroll run before approving it. No voucher was "
                f"requested."
            )
        if residual > ZERO:
            # Earned more than accounted for: the missing bit was withheld.
            other_deductions.append({
                'component_ref_id': ROUNDING_REF_ID,
                'label': 'Payroll rounding adjustment',
                'amount': str(residual),
            })
        else:
            # Paid slightly more than earned: the difference is an earning.
            allowances.append({
                'component_ref_id': ROUNDING_REF_ID,
                'label': 'Payroll rounding adjustment',
                'amount': str(-residual),
            })

    return {
        'employee_id': employee_id,
        # The payslip this row was built from. ERP tags it on the voucher so a consolidated
        # accrual can name the HRM documents it covers, rather than being four hundred
        # employee-tagged lines with nothing to open behind them.
        'payroll_record_id': str(record.pk),
        # The location this record was calculated against. ERP charges the cost centre from
        # this rather than from its synced copy of the employee, which follows the employee's
        # *current* salary location — a transfer between calculation and posting would
        # otherwise charge one site in ERP while HRM shows the pay under another.
        'payroll_location_id': _payroll_location_ref(record),
        'base_salary': str(base_salary),
        'overtime': str(overtime),
        'bonus': str(bonus),
        'allowances': allowances,
        'net_salary': str(net_salary),
        'tax': str(tax),
        'deductions': other_deductions,
        'loan_principal': str(loan_principal),
        # Zero unless the company charges interest. ERP credits it to loan_interest_income
        # rather than to the receivable, because interest earned is not money being repaid.
        'loan_interest': str(loan_interest),
        'advance_recovery': str(advance_recovery),
    }


def build_accrual_payload(payroll_run, submitted_by_employee_id=None):
    """
    The full accrual payload for one payroll run.

    Raises ``ValidationError`` naming the employee if any record's own figures do not add
    up — better here, in HRM's terms and before the network call, than as an ERP error
    round-tripped back through a Celery retry.

    ``submitted_by_employee_id`` is the approver whose signature produced this accrual. It
    becomes the voucher's submitter in ERP, which is who its approval chain notifies.
    """
    records = (
        payroll_run.payroll_records
        .select_related('employee')
        .prefetch_related('line_items')
        .order_by('employee__employee_id')
    )

    # One query for the whole run: which mess fed each employee, and for how much. Used to
    # credit each mess's own cost centre rather than the eater's — see
    # _split_mess_fooding_by_mess.
    from mess_fooding.util.mess_fooding_payroll_collection_util import (
        mess_fooding_splits_for_run,
    )
    mess_fooding_splits = mess_fooding_splits_for_run(payroll_run)

    employees = []
    for record in records:
        by_type = {}
        for item in record.line_items.all():
            by_type.setdefault(item.line_item_type, []).append(item)
            # Also index by the plain kind, for the typed-allowance lookup: the stored
            # line_item_type is the composed MONTHLY-... string, not the bare choice.
            if item.allowance_type_id:
                by_type.setdefault('ALLOWANCE', []).append(item)
        employees.append(_employee_accrual_row(
            record, payroll_run, by_type,
            mess_fooding_splits.get(record.employee_id, ()),
        ))

    if not employees:
        raise ValidationError(
            f"Payroll run {payroll_run.pk} has no payroll records, so there is nothing to "
            "post to the ledger."
        )

    pay_period = payroll_run.pay_period

    return {
        'company_reference_id': str(payroll_run.company_id),
        'payroll_run_id': str(payroll_run.pk),
        'run_label': payroll_run.run_name,
        # Who signed the payroll off. ERP records them as the voucher's submitter and
        # notifies them when it is finally posted — and its approval chain dereferences
        # that row without checking, so sending nobody is not a neutral choice.
        'submitted_by_employee_id': submitted_by_employee_id or '',
        # The voucher is dated the LAST DAY OF THE PAY PERIOD, always — never the day the
        # run was approved or the day this payload was built. The liability belongs to the
        # month that earned it, and approval routinely lands in the following one; dating it
        # on approval would push a whole month's salary expense into the wrong period and
        # misstate both. ERP takes this date verbatim.
        'accrual_date': pay_period.end_date.isoformat(),
        # The period itself, for the voucher narration. Display only — `accrual_date` above
        # is what the entry is dated by.
        'period_start': pay_period.start_date.isoformat(),
        'period_end': pay_period.end_date.isoformat(),
        'reference': payroll_run.run_name,
        'employees': employees,
    }


def build_batch_seq(payment_date, employee_ids):
    """
    The idempotency component distinguishing one payment batch from the next.

    Derived from what the batch contains rather than counted, and that choice matters. If it
    were "one more than the batches so far", a retry after HRM rolled back — the exact case
    a blocking post has to survive — would compute the same number for a *different* set of
    employees, and ERP would idempotently return the earlier voucher covering people this
    batch is not paying. Hashing the contents makes an identical retry idempotent and a
    different subset a different batch, which is what both words are supposed to mean.

    **The payment method and accounts are deliberately not in the hash**, tempting though it
    is now that a batch carries them. They describe how the same money is moved, not which
    money — and the case this key exists to survive is "ERP committed, HRM rolled back". A
    retry there is a retry of *this* payment; if the disburser corrects the bank account
    before pressing again, hashing the account would make ERP see a new batch and post a
    second voucher for people it has already paid.
    """
    material = f"{payment_date}|{','.join(sorted(str(e) for e in employee_ids))}"
    return hashlib.sha256(material.encode()).hexdigest()[:12]


def build_disbursement_payload(payroll_run, records, instruction, payment_date,
                               submitted_by_employee_id=None, amounts=None, batch_seq=None):
    """
    The payload for one payment batch: who is being paid, how much, and out of what.

    ``records`` are the PayrollRecords being paid now — a partial run is normal, and each
    call produces its own voucher.

    ``amounts`` (``{employee_id: Decimal}``) is what each is paid this time, when that is
    only part of what they are owed; anyone absent is paid their whole net salary, which is
    what every call made before partial payment existed sends. ERP posts whatever
    ``net_salary`` says, so this is the only place the part-payment reaches the voucher.
    ``batch_seq`` overrides the batch key for such a payment — see
    ``PayrollDisbursementUtils.batch_seq_for`` — and is left ``None`` for a full one.

    ``instruction`` is a
    :class:`~service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction.DisbursementInstruction`
    — the batch's method, the accounts behind it, and any per-employee overrides, already
    validated. It carries every "how is this paid" decision, so this function does no
    deriving of its own: it asks the instruction once per employee and writes the answer
    down. That split is the point. The precedence between an override, the batch, the
    company default and the employee's standing preference is fiddly enough to deserve one
    home, and this is not it.
    """
    records = list(records)
    if not records:
        raise ValidationError(
            "No unpaid payroll records were selected, so there is nothing to disburse."
        )

    amounts = amounts or {}
    employees = []
    for record in records:
        method, bank_id, cash_id = instruction.for_employee(record.employee)
        employee_id = record.employee.employee_id
        employees.append({
            'employee_id': employee_id,
            # As on the accrual: the payslip behind this payment, so the voucher can name
            # the documents it settles.
            'payroll_record_id': str(record.pk),
            # As on the accrual: the cost centre follows the record, not the employee.
            'payroll_location_id': _payroll_location_ref(record),
            # This batch's amount: the whole net salary, or the part being paid now.
            'net_salary': str(money(amounts.get(str(employee_id), record.net_salary))),
            'payment_method': method,
            # An exception is paid differently from the rest of the batch. ERP writes an
            # exception's cheque from the exception cheque book, never the batch's.
            'is_exception': instruction.is_exception(record.employee),
            # Only sent when this employee is funded from somewhere other than the batch
            # default; ERP reads absent as "use the batch's, then the company's".
            'erp_bank_account_id': bank_id if bank_id != instruction.erp_bank_account_id else None,
            'erp_cash_account_id': cash_id if cash_id != instruction.erp_cash_account_id else None,
        })

    employee_ids = [e['employee_id'] for e in employees]
    payload = {
        'company_reference_id': str(payroll_run.company_id),
        'payroll_run_id': str(payroll_run.pk),
        'batch_seq': batch_seq or build_batch_seq(payment_date, employee_ids),
        'run_label': payroll_run.run_name,
        'payment_date': str(payment_date),
        'reference': payroll_run.run_name,
        # The user who pressed disburse — ERP's voucher submitter. See build_accrual_payload.
        'submitted_by_employee_id': submitted_by_employee_id or '',
        'employees': employees,
    }
    payload.update(instruction.as_payload())
    return payload
