"""
Rewrite TCL6012's All Site August 2026 payroll as the tax-first waterfall gives it.

August (run 301) was calculated under deduction policy v1, which collects carried arrears
*last*. TCL6012 owed 400 of July's tax (arrears row raised by run 300). The correct August is:

    carried tax 400 + current tax 600 + advance #125 79,000 = 80,000 gross, net 0
    advance #125 is a 79,400 advance: 79,000 recovered, 400 carried forward as
    "Outstanding Advance Recovery" into September

What this migration writes (the real tables and the system-generated mirror alike):

* August record and line items: current tax 1,000 -> 600, plus a 400 "Paid Outstanding
  Monthly Tax Deduction From Salary" arrears line. Advance recovery stays 79,000, billed
  (original) 79,400, carried 400. Total deductions and net pay do not change. The
  "Owed Coming In" snapshot (``arrears_owed_at_period_start``) is cleared, so August shows
  only the 400 advance outstanding.
* TaxDetails for run 301: 1,000 -> 600.
* July's 400 tax arrear: settled by run 301, replacing September's stale pending entry.
* New run-301 arrears rows: 400 Outstanding Advance Recovery, attributed to advance #125.
* Advance #125 and its disbursement #25: 79,000 -> 79,400. Recovered stays 79,000, so
  400 remains and the advance goes back to DISBURSED.

Accounting: the August accrual PAY-2608-0001 needs nothing. Per account it is unchanged
(tax 1,000, of which 400 is now carried, and advance 79,000). The advance disbursement
voucher CPV-2610-0010 is 79,000 in ERP. A migration must never call ERP, so finance posts
the extra 400 by hand (Dr Employee Salary Advance 400 / Cr Cash 400, sub-ledger TCL6012),
or corrects that voucher.

September (run 2233, CALCULATED) is not touched beyond the stale pending entry:
recalculate TCL6012 there afterwards.

Guarded: every row is checked against the exact state it was written for, and a database
that does not match (any other environment, or one already fixed) is left alone.
"""

from decimal import Decimal

from django.db import migrations

EMPLOYEE_ID = 'TCL6012'

JULY_RUN_ID = 300
AUGUST_RUN_ID = 301
AUGUST_RUN_NAME = 'All Site August 2026'
SEPTEMBER_RUN_ID = 2233

AUGUST_RECORD_ID = 50683
AUGUST_MIRROR_RECORD_ID = 24700
AUGUST_TAX_LINE_ID = 637466
AUGUST_MIRROR_TAX_LINE_ID = 307110
AUGUST_ADVANCE_LINE_ID = 637467
AUGUST_MIRROR_ADVANCE_LINE_ID = 307111
AUGUST_TAX_DETAILS_ID = 18668

JULY_ARREARS_ID = 2636
JULY_MIRROR_ARREARS_ID = 1120

ADVANCE_ID = 125
ADVANCE_RECOVERY_ID = 108
ADVANCE_DISBURSEMENT_ID = 25

TAX_KEY = 'Outstanding Monthly Tax Deduction From Salary'
ADVANCE_KEY = 'Outstanding Advance Recovery'
ARREARS_LINE_TYPE = 'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-August-2026'
ARREARS_EXPLANATION = (
    f'Paid: 400.00 for the outstanding deduction: {TAX_KEY}. Remaining: 0.00'
)

CARRIED = Decimal('400.00')
TAX_BEFORE = Decimal('1000.00')
TAX_AFTER = Decimal('600.00')
TAX_FORMULA_BEFORE = 'Fixed amount = 1,000.00'
TAX_FORMULA_AFTER = 'Fixed amount = 600.00'
ADVANCE_RECOVERED = Decimal('79000.00')     # what August actually recovered: unchanged
ADVANCE_BEFORE = Decimal('79000.00')        # advance / installment / disbursed, as stored
ADVANCE_AFTER = Decimal('79400.00')         # the advance as it really was

TAG = '[0139 TCL6012 August tax-first]'


def _settled_tax_entry():
    """July's 400 tax, collected by August: settled (no ``pending`` flag), same shape as
    ``outstanding._record_payment`` so ``reverse_consumption`` can give it back."""
    return {
        'payroll_run_id': AUGUST_RUN_ID,
        'key': TAX_KEY,
        'family': 'TAX',
        'amount_paid': 400.0,
        'old_amount': 400.0,
        'new_amount': 0.0,
        TAX_KEY: 'old amount: 400.0, new amount: 0.0',
        'remaining_amount': 0.0,
    }


def _models(apps):
    get = lambda name: apps.get_model('service_payroll', name)  # noqa: E731
    return {
        'run': get('PayrollRun'),
        'records': (get('PayrollRecord'), get('PayrollRecordSystemGenerated')),
        'lines': (get('PayrollLineItem'), get('PayrollLineItemSystemGenerated')),
        'arrears': (get('OutstandingDeductions'), get('OutstandingDeductionsSystemGenerated')),
        'tax_details': get('TaxDetails'),
        'advance': get('SalaryAdvance'),
        'recovery': get('AdvanceRecovery'),
        'disbursement': get('AdvanceDisbursement'),
    }


def _as_decimal(value):
    return Decimal(str(value or 0))


def _load(m):
    """Every row the fix touches, or ``None`` with the reason if one is missing."""
    run = m['run'].objects.filter(pk=AUGUST_RUN_ID).first()
    if run is None or run.run_name != AUGUST_RUN_NAME or run.status != 'APPROVED':
        return None, 'run 301 is not the approved All Site August 2026 run'

    record_model, mirror_model = m['records']
    line_model, mirror_line_model = m['lines']
    arrears_model, mirror_arrears_model = m['arrears']

    rows = {
        'record': record_model.objects.filter(
            pk=AUGUST_RECORD_ID, payroll_run_id=AUGUST_RUN_ID, employee_id=EMPLOYEE_ID).first(),
        'mirror_record': mirror_model.objects.filter(
            pk=AUGUST_MIRROR_RECORD_ID, payroll_run_id=AUGUST_RUN_ID,
            employee_id=EMPLOYEE_ID).first(),
        'tax_line': line_model.objects.filter(
            pk=AUGUST_TAX_LINE_ID, payroll_record_id=AUGUST_RECORD_ID).first(),
        'mirror_tax_line': mirror_line_model.objects.filter(
            pk=AUGUST_MIRROR_TAX_LINE_ID, payroll_record_id=AUGUST_MIRROR_RECORD_ID).first(),
        'advance_line': line_model.objects.filter(
            pk=AUGUST_ADVANCE_LINE_ID, payroll_record_id=AUGUST_RECORD_ID,
            advance_id=ADVANCE_ID).first(),
        'mirror_advance_line': mirror_line_model.objects.filter(
            pk=AUGUST_MIRROR_ADVANCE_LINE_ID, payroll_record_id=AUGUST_MIRROR_RECORD_ID,
            advance_id=ADVANCE_ID).first(),
        'tax_details': m['tax_details'].objects.filter(
            pk=AUGUST_TAX_DETAILS_ID, payroll_run_id=AUGUST_RUN_ID,
            employee_id=EMPLOYEE_ID).first(),
        'july': arrears_model.objects.filter(
            pk=JULY_ARREARS_ID, payroll_run_id=JULY_RUN_ID, employee_id=EMPLOYEE_ID).first(),
        'mirror_july': mirror_arrears_model.objects.filter(
            pk=JULY_MIRROR_ARREARS_ID, payroll_run_id=JULY_RUN_ID,
            employee_id=EMPLOYEE_ID).first(),
        'advance': m['advance'].objects.filter(pk=ADVANCE_ID, employee_id=EMPLOYEE_ID).first(),
        'recovery': m['recovery'].objects.filter(
            pk=ADVANCE_RECOVERY_ID, advance_id=ADVANCE_ID,
            payroll_record_id=AUGUST_RECORD_ID).first(),
        'disbursement': m['disbursement'].objects.filter(
            pk=ADVANCE_DISBURSEMENT_ID, advance_id=ADVANCE_ID).first(),
    }
    missing = [name for name, row in rows.items() if row is None]
    if missing:
        return None, f'rows not found: {", ".join(missing)}'
    return rows, ''


def _august_arrears(m):
    """The 400 advance arrears rows this migration raises on run 301 (real, mirror)."""
    arrears_model, mirror_arrears_model = m['arrears']
    return (
        arrears_model.objects.filter(payroll_run_id=AUGUST_RUN_ID, employee_id=EMPLOYEE_ID,
                                     payroll_record_id=AUGUST_RECORD_ID),
        mirror_arrears_model.objects.filter(payroll_run_id=AUGUST_RUN_ID,
                                            employee_id=EMPLOYEE_ID,
                                            payroll_record_id=AUGUST_MIRROR_RECORD_ID),
    )


def _added_lines(m):
    line_model, mirror_line_model = m['lines']
    return (
        line_model.objects.filter(payroll_record_id=AUGUST_RECORD_ID,
                                  line_item_type=ARREARS_LINE_TYPE, description=TAX_KEY),
        mirror_line_model.objects.filter(payroll_record_id=AUGUST_MIRROR_RECORD_ID,
                                         line_item_type=ARREARS_LINE_TYPE, description=TAX_KEY),
    )


def _set_tax_details(row, amount, formula):
    details = list(row.tax_details or [])
    for item in details:
        if isinstance(item, dict) and item.get('line_item_type') == 'MONTHLY-TAX-August-2026':
            item['amount'] = f'{amount:.2f}'
            item['formula'] = formula
    row.tax_details = details
    row.save(update_fields=['tax_details', 'updated_at'])


def _skip(reason):
    print(f'\n  {TAG} skipped: {reason}')


def forward(apps, schema_editor):
    m = _models(apps)
    rows, reason = _load(m)
    if rows is None:
        return _skip(reason)

    # ── Exactly the state this fix was written for ──────────────────────────
    problems = []
    for name in ('record', 'mirror_record'):
        record = rows[name]
        if (record.tax_deductions or {}) != {'Monthly Tax': 1000.0}:
            problems.append(f'{name} tax_deductions is {record.tax_deductions}')
        if (record.advance_deductions or {}) != {'Advance Recovery': 79000.0}:
            problems.append(f'{name} advance_deductions is {record.advance_deductions}')
        if record.outstanding_deductions:
            problems.append(f'{name} already collected arrears {record.outstanding_deductions}')
        if record.outstanding_deductions_for_current_month:
            problems.append(f'{name} already carries {record.outstanding_deductions_for_current_month}')
        if (record.arrears_owed_at_period_start or {}) != {TAX_KEY: float(CARRIED)}:
            problems.append(f'{name} arrears_owed_at_period_start is '
                            f'{record.arrears_owed_at_period_start}')
    for name in ('tax_line', 'mirror_tax_line'):
        if _as_decimal(rows[name].amount) != TAX_BEFORE:
            problems.append(f'{name} amount is {rows[name].amount}')
    for name in ('advance_line', 'mirror_advance_line'):
        if _as_decimal(rows[name].amount) != ADVANCE_RECOVERED:
            problems.append(f'{name} amount is {rows[name].amount}')
    tax_amounts = [item.get('amount') for item in rows['tax_details'].tax_details or []
                   if isinstance(item, dict)
                   and item.get('line_item_type') == 'MONTHLY-TAX-August-2026']
    if [_as_decimal(a) for a in tax_amounts] != [TAX_BEFORE]:
        problems.append(f'tax_details August tax is {tax_amounts}')
    for name in ('july', 'mirror_july'):
        row = rows[name]
        if (_as_decimal((row.outstanding or {}).get(TAX_KEY)) != CARRIED
                or _as_decimal(row.total_outstanding) != CARRIED):
            problems.append(f'{name} does not hold 400 tax: {row.outstanding}')
        # Only September's not-yet-approved collection may be on it: anything approved
        # would mean the 400 was already settled elsewhere.
        for entry in row.payment_history or []:
            if not (isinstance(entry, dict) and entry.get('pending') is True
                    and entry.get('payroll_run_id') == SEPTEMBER_RUN_ID):
                problems.append(f'{name} has a settled payment {entry}')
    advance, recovery, disbursement = rows['advance'], rows['recovery'], rows['disbursement']
    if (advance.status != 'RECOVERED'
            or _as_decimal(advance.advance_amount) != ADVANCE_BEFORE
            or _as_decimal(advance.installment_amount) != ADVANCE_BEFORE
            or _as_decimal(advance.disbursed_amount) != ADVANCE_BEFORE
            or _as_decimal(advance.total_recovered) != ADVANCE_RECOVERED):
        problems.append(f'advance 125 is {advance.status} / {advance.advance_amount}')
    if _as_decimal(recovery.amount_recovered) != ADVANCE_RECOVERED:
        problems.append(f'recovery 108 is {recovery.amount_recovered}')
    if _as_decimal(disbursement.disbursed_amount) != ADVANCE_BEFORE:
        problems.append(f'disbursement 25 is {disbursement.disbursed_amount}')
    if any(qs.exists() for qs in _august_arrears(m)):
        problems.append('run 301 already has arrears rows for TCL6012')
    if problems:
        return _skip('; '.join(problems))

    # ── 1. August records: tax-first figures ────────────────────────────────
    for name in ('record', 'mirror_record'):
        record = rows[name]
        record.tax_deductions = {'Monthly Tax': float(TAX_AFTER)}
        record.original_tax_deductions = {'Monthly Tax': float(TAX_AFTER)}
        # Billed 79,400, recovered 79,000: the 400 is what carries forward.
        record.original_advance_deductions = {'Advance Recovery': float(ADVANCE_AFTER)}
        record.outstanding_deductions = {f'Paid {TAX_KEY}': float(CARRIED)}
        record.outstanding_deductions_for_current_month = {ADVANCE_KEY: float(CARRIED)}
        # August's sheet shows only the 400 advance outstanding: no "Owed Coming In" tax.
        record.arrears_owed_at_period_start = {}
        record.save(update_fields=['tax_deductions', 'original_tax_deductions',
                                   'original_advance_deductions', 'outstanding_deductions',
                                   'outstanding_deductions_for_current_month',
                                   'arrears_owed_at_period_start'])

    # ── 2. August line items: tax 600, plus the 400 carried tax collected ───
    line_model, mirror_line_model = m['lines']
    for name, model, record in (('tax_line', line_model, rows['record']),
                                ('mirror_tax_line', mirror_line_model, rows['mirror_record'])):
        model.objects.filter(pk=rows[name].pk).update(amount=TAX_AFTER,
                                                      formula=TAX_FORMULA_AFTER)
        model.objects.create(
            payroll_record=record,
            line_item_type=ARREARS_LINE_TYPE,
            description=TAX_KEY,
            amount=CARRIED,
            explanation=ARREARS_EXPLANATION,
        )

    # ── 3. TaxDetails: current tax 600 ──────────────────────────────────────
    _set_tax_details(rows['tax_details'], TAX_AFTER, TAX_FORMULA_AFTER)

    # ── 4. July's 400 tax arrear: settled by August ─────────────────────────
    for name in ('july', 'mirror_july'):
        row = rows[name]
        row.outstanding = {TAX_KEY: 0.0}
        row.total_outstanding = Decimal('0.00')
        # Replaces September's stale pending collection: the debt it collected is gone.
        row.payment_history = [_settled_tax_entry()]
        row.save(update_fields=['outstanding', 'total_outstanding', 'payment_history',
                                'updated_at'])

    # ── 5. August's 400 advance arrear, attributed to advance #125 ──────────
    arrears_model, mirror_arrears_model = m['arrears']
    for model, record in ((arrears_model, rows['record']),
                          (mirror_arrears_model, rows['mirror_record'])):
        model.objects.create(
            employee_id=EMPLOYEE_ID,
            payroll_run_id=AUGUST_RUN_ID,
            payroll_record=record,
            total_outstanding=CARRIED,
            outstanding={ADVANCE_KEY: float(CARRIED)},
            outstanding_sources={ADVANCE_KEY: [
                {'source_type': 'ADVANCE', 'source_id': ADVANCE_ID, 'amount': float(CARRIED)},
            ]},
            outstanding_families={ADVANCE_KEY: 'ADVANCE'},
            payment_history=[],
        )

    # ── 6. Advance #125 is a 79,400 advance: 79,000 recovered, 400 owed ─────
    m['disbursement'].objects.filter(pk=disbursement.pk).update(disbursed_amount=ADVANCE_AFTER)
    # DISBURSED, not the legacy PAID: the deduction engine only recovers
    # SalaryAdvance.RECOVERABLE_STATUSES, and approval must be able to settle the 400.
    m['advance'].objects.filter(pk=advance.pk).update(
        advance_amount=ADVANCE_AFTER,
        installment_amount=ADVANCE_AFTER,
        disbursed_amount=ADVANCE_AFTER,
        remaining_balance=ADVANCE_AFTER - ADVANCE_RECOVERED,
        status='DISBURSED',
    )

    print(f'\n  {TAG} applied. Next: recalculate TCL6012 on run {SEPTEMBER_RUN_ID}, and have '
          'finance add the 400 to advance disbursement CPV-2610-0010 in ERP '
          '(Dr Employee Salary Advance / Cr Cash).')


def reverse(apps, schema_editor):
    m = _models(apps)
    rows, reason = _load(m)
    if rows is None:
        return _skip(reason)

    real_arrears, mirror_arrears = _august_arrears(m)
    if not (real_arrears.count() == 1 and mirror_arrears.count() == 1
            and rows['record'].tax_deductions == {'Monthly Tax': float(TAX_AFTER)}):
        return _skip('the forward fix is not in place')
    for qs in (real_arrears, mirror_arrears):
        if qs.get().payment_history or []:
            return _skip('the 400 advance arrear has already been collected; reverse that '
                         'run first')

    for name in ('record', 'mirror_record'):
        record = rows[name]
        record.tax_deductions = {'Monthly Tax': float(TAX_BEFORE)}
        record.original_tax_deductions = {'Monthly Tax': float(TAX_BEFORE)}
        record.original_advance_deductions = {'Advance Recovery': float(ADVANCE_BEFORE)}
        record.outstanding_deductions = {}
        record.outstanding_deductions_for_current_month = {}
        record.arrears_owed_at_period_start = {TAX_KEY: float(CARRIED)}
        record.save(update_fields=['tax_deductions', 'original_tax_deductions',
                                   'original_advance_deductions', 'outstanding_deductions',
                                   'outstanding_deductions_for_current_month',
                                   'arrears_owed_at_period_start'])

    line_model, mirror_line_model = m['lines']
    line_model.objects.filter(pk=rows['tax_line'].pk).update(
        amount=TAX_BEFORE, formula=TAX_FORMULA_BEFORE)
    mirror_line_model.objects.filter(pk=rows['mirror_tax_line'].pk).update(
        amount=TAX_BEFORE, formula=TAX_FORMULA_BEFORE)
    for qs in _added_lines(m):
        qs.delete()

    _set_tax_details(rows['tax_details'], TAX_BEFORE, TAX_FORMULA_BEFORE)

    for name in ('july', 'mirror_july'):
        row = rows[name]
        row.outstanding = {TAX_KEY: float(CARRIED)}
        row.total_outstanding = CARRIED
        row.payment_history = []
        row.save(update_fields=['outstanding', 'total_outstanding', 'payment_history',
                                'updated_at'])

    real_arrears.delete()
    mirror_arrears.delete()

    m['disbursement'].objects.filter(pk=rows['disbursement'].pk).update(
        disbursed_amount=ADVANCE_BEFORE)
    m['advance'].objects.filter(pk=rows['advance'].pk).update(
        advance_amount=ADVANCE_BEFORE,
        installment_amount=ADVANCE_BEFORE,
        disbursed_amount=ADVANCE_BEFORE,
        remaining_balance=Decimal('0.00'),
        status='RECOVERED',
    )
    print(f'\n  {TAG} reversed. Recalculate TCL6012 on run {SEPTEMBER_RUN_ID} again.')


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0138_payroll_run_calculation_skip'),
    ]

    operations = [
        migrations.RunPython(forward, reverse),
    ]
