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


def _components_from_json(field):
    """
    ``[{'component_ref_id': None, 'label': ..., 'amount': ...}]`` from a JSON dict.

    No component id, because the dict is keyed by label — ERP maps these to the configured
    default account for their kind, which is exactly what a catch-all default is for.
    """
    components = []
    for label, value in (field or {}).items():
        amount = money(value)
        if amount == ZERO:
            continue
        components.append({
            'component_ref_id': None,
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


def _employee_accrual_row(record, payroll_run, line_items_by_type):
    """
    One employee's slice of the accrual voucher, balanced.

    Earnings are decomposed on the debit side and net pay plus every deduction on the credit
    side; the two must come to the same number. See the module docstring for why they might
    not, and what is done about it.
    """
    employee_id = record.employee.employee_id

    # ── Earnings ────────────────────────────────────────────────────────────
    base_salary = money(record.base_salary)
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

    # Everything else withheld. Loan, advance and tax are already accounted for above and
    # post to their own accounts, so they must not appear here as well.
    other_deductions = (
        _components_from_json(record.regular_deductions)
        + _components_from_json(record.outstanding_deductions)
        + _components_from_json(record.attendance_deductions)
    )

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


def build_accrual_payload(payroll_run):
    """
    The full accrual payload for one payroll run.

    Raises ``ValidationError`` naming the employee if any record's own figures do not add
    up — better here, in HRM's terms and before the network call, than as an ERP error
    round-tripped back through a Celery retry.
    """
    records = (
        payroll_run.payroll_records
        .select_related('employee')
        .prefetch_related('line_items')
        .order_by('employee__employee_id')
    )

    employees = []
    for record in records:
        by_type = {}
        for item in record.line_items.all():
            by_type.setdefault(item.line_item_type, []).append(item)
            # Also index by the plain kind, for the typed-allowance lookup: the stored
            # line_item_type is the composed MONTHLY-... string, not the bare choice.
            if item.allowance_type_id:
                by_type.setdefault('ALLOWANCE', []).append(item)
        employees.append(_employee_accrual_row(record, payroll_run, by_type))

    if not employees:
        raise ValidationError(
            f"Payroll run {payroll_run.pk} has no payroll records, so there is nothing to "
            "post to the ledger."
        )

    return {
        'company_reference_id': str(payroll_run.company_id),
        'payroll_run_id': str(payroll_run.pk),
        'run_label': payroll_run.run_name,
        # The liability is recognised for the period that earned it, not the day the run
        # happened to be approved — which may be in the following month.
        'accrual_date': payroll_run.pay_period.end_date.isoformat(),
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
    """
    material = f"{payment_date}|{','.join(sorted(str(e) for e in employee_ids))}"
    return hashlib.sha256(material.encode()).hexdigest()[:12]


def build_disbursement_payload(payroll_run, records, payment_date, erp_bank_account_id=None):
    """
    The payload for one payment batch: who is being paid, how much, and out of what.

    ``records`` are the PayrollRecords being paid now — a partial run is normal, and each
    call produces its own voucher.
    """
    records = list(records)
    if not records:
        raise ValidationError(
            "No unpaid payroll records were selected, so there is nothing to disburse."
        )

    employees = []
    for record in records:
        employees.append({
            'employee_id': record.employee.employee_id,
            'net_salary': str(money(record.net_salary)),
            'payment_method': resolve_payment_method(record.employee),
        })

    employee_ids = [e['employee_id'] for e in employees]
    return {
        'company_reference_id': str(payroll_run.company_id),
        'payroll_run_id': str(payroll_run.pk),
        'batch_seq': build_batch_seq(payment_date, employee_ids),
        'run_label': payroll_run.run_name,
        'payment_date': str(payment_date),
        'reference': payroll_run.run_name,
        'erp_bank_account_id': str(erp_bank_account_id) if erp_bank_account_id else None,
        'employees': employees,
    }


def resolve_payment_method(employee):
    """
    How this employee is paid, as one of ERP's BANK / CASH / CHEQUE.

    Cash and bank are different assets — one is reconciled against a statement, the other
    against a count — so the credit side of the voucher splits on this. Anything that is not
    explicitly cash settles through the bank, including a cheque: a cheque is drawn on a bank
    account and credits the same GL account, and whether it has cleared is a bank
    reconciliation question rather than a payroll one.

    An employee with no payment method recorded is treated as BANK, matching what
    ``mark_as_paid`` itself creates for anyone holding bank details.
    """
    from service_payroll.models import PaymentMethod

    method = (
        PaymentMethod.objects
        .filter(employee=employee, is_active=True)
        .order_by('-is_primary')
        .values_list('method_type', flat=True)
        .first()
    )
    return 'CASH' if method == PaymentMethod.MethodType.CASH else 'BANK'
