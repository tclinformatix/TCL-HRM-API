"""
Building a bank advice from a payroll run and a selection within it.

The letter itself is layout (``renderer``); this is the part that decides *who is
on it, for how much, and under what reference number* — the half that has to be
right whatever the company's template says.

Two rules are load-bearing here:

* **The selection is by location or by employee, never implicitly "everyone".**
  A company sends its bank one advice per site, because that is how the bank
  posts them, and an advice that quietly widened to the whole run would be paid
  in full against a letter somebody thought covered one office.
* **Locations resolve salary-location-first**, the same rule
  ``reports.base.payroll_records.effective_location`` uses. Grouping by working
  location instead would place an employee under a site their own payroll run
  contradicts.
"""

import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import localtime, now

from employee.models import EmployeeBankInformation
from report_engine.formatting import (
    FORMAT_SOUTH_ASIAN, ZERO, amount_in_words, to_decimal,
)

from ...models import (
    BankAdvice, BankAdviceLine, PaymentMethod, PayrollDisbursementSettings,
    PayrollRecord, PayrollRecordPayment,
)
from .._utils_erp_accounting.utils_bank_account_lookup import (
    fill_bank_block, resolve_bank_account,
)
from ..utils_payroll.payroll_location import (
    RECORD_SNAPSHOT_SELECT, record_designation_title, record_location, record_location_q,
)

logger = logging.getLogger(__name__)

#: The states a run must be in before its salary can be advised to a bank. An
#: advice for an unapproved run is an instruction to pay figures that may still
#: change under it.
ADVISABLE_RUN_STATUSES = ('APPROVED', 'PAID')

#: Representative values for every placeholder ``render_reference`` supplies.
#: ``PayrollDisbursementSettingsSerializer`` formats a company's pattern against
#: this to reject a typo under the input box rather than months later inside
#: generation — so it lives here, next to the renderer it describes, and a
#: placeholder added below cannot be rejected by the validator guarding it.
REF_PROBE = {'company_short': 'TCL', 'bank_short': 'TBL', 'fiscal_year': '2025-26',
             'year': 2026, 'month': '07', 'serial': 1}


def bank_short_code(bank_name):
    """'Trust Bank Ltd' -> 'TBL'. Used by the reference pattern.

    Initials rather than a truncation: a reference reading ``TCL/TRU/SALARY`` is
    the sort of thing a bank queries, and every company that writes these by hand
    writes the initials.
    """
    words = [word for word in str(bank_name or '').replace('.', ' ').split() if word]
    return ''.join(word[0] for word in words).upper()[:6]


def fiscal_year_label(payroll_run, advice_date):
    """``'2025-26'`` — the run's own fiscal window when it has one.

    Payroll records the fiscal year on the run, so an advice raised late (say, a
    July letter for a June payroll) carries the fiscal year of the payroll it
    settles rather than of the day it was typed. Only when the run has no fiscal
    window does this fall back to the July–June convention.
    """
    start = getattr(payroll_run, 'fiscal_start_year', None)
    end = getattr(payroll_run, 'fiscal_end_year', None)
    if start and end:
        return f'{start.year}-{str(end.year)[-2:]}'

    year = advice_date.year if advice_date.month >= 7 else advice_date.year - 1
    return f'{year}-{str(year + 1)[-2:]}'


def render_reference(pattern, *, serial, company, bank_short, payroll_run, advice_date):
    """Render the company's reference pattern, falling back if it is unusable.

    A pattern is company-authored text, and a stored pattern that no longer
    formats — an old placeholder, a stray brace — must not make an advice
    impossible to raise. The fallback is the standard pattern, which always
    formats, and the caller can still override the result by hand.
    """
    # Keys must match REF_PROBE — that is what the settings validator accepts.
    values = {
        'company_short': (getattr(company, 'short_name', '') or
                          getattr(company, 'name', '') or ''),
        'bank_short': bank_short or '',
        'fiscal_year': fiscal_year_label(payroll_run, advice_date),
        'year': advice_date.year,
        'month': f'{advice_date.month:02d}',
        'serial': serial,
    }
    for candidate in (pattern, PayrollDisbursementSettings.DEFAULT_REF_PATTERN):
        if not candidate:
            continue
        try:
            return candidate.format(**values)
        except (KeyError, IndexError, ValueError):
            continue
    return f'SALARY/{advice_date.year}/{serial:04d}'


def _effective_location(record):
    """The location the record was calculated against — salary, else working location."""
    return record_location(record)


def _primary_payment_methods(employee_ids):
    """``{employee_pk: {'method_type': str, 'account_number': str}}`` in two queries.

    Two fields answering two different questions, and deliberately resolved by two
    different rules:

    * ``method_type`` is the *primary* method — how the employee is actually paid.
      That is what tells the picker a cash-paid employee has no business on a bank
      letter, which no amount of account-number hunting would reveal.
    * ``account_number`` is the first one found, so a cash method marked primary
      never hides the bank details the advice needs.

    **An account number lives in either of two places, and both count.**
    :class:`PaymentMethod` is payroll's own record of how somebody is paid, and its
    ``credentials`` carry an account number for BANK methods. But the bank details HR
    actually captures live on the employee profile, in
    :class:`~employee.models.EmployeeBankInformation` — its own tab, its own CRUD
    endpoints, its own bulk import. Reading only the first meant every employee whose
    account was entered the ordinary way came back with nothing, and the advice screen
    flagged a fully bankable workforce as having no account numbers.

    Payroll's own record wins where both exist: it is the more specific statement of
    how *this* salary is paid, and it is what the disbursement instruction posts on.
    """
    resolved = {}
    methods = (PaymentMethod.objects
               .filter(employee_id__in=employee_ids, is_active=True)
               .order_by('employee_id', '-is_primary', 'pk'))
    for method in methods:
        entry = resolved.setdefault(
            method.employee_id,
            {'method_type': method.method_type or '', 'account_number': ''})
        if not entry['account_number']:
            account = (method.credentials or {}).get('account_number')
            if account:
                entry['account_number'] = str(account)

    # Fill the gaps from the employee's own bank details.
    missing = [employee_id for employee_id in employee_ids
               if not resolved.get(employee_id, {}).get('account_number')]
    if missing:
        profiles = (EmployeeBankInformation.objects
                    .filter(employee_id__in=missing)
                    .exclude(account_number__isnull=True)
                    .exclude(account_number='')
                    .values_list('employee_id__employee_id', 'account_number'))
        for employee_pk, account_number in profiles:
            entry = resolved.setdefault(
                employee_pk, {'method_type': '', 'account_number': ''})
            entry['account_number'] = str(account_number).strip()

    return resolved


def _bank_account_numbers(employee_ids):
    """``{employee_pk: account_number}`` for employees who have one.

    Employees with no number at all are absent rather than present-and-empty, which
    is what lets the schedule builder fall back with ``accounts.get(pk, '')``.
    """
    return {employee_pk: entry['account_number']
            for employee_pk, entry in _primary_payment_methods(employee_ids).items()
            if entry['account_number']}


def _follows_approval(payroll_run):
    """Whether this company's advices keep to the bank/cash split approved with the run."""
    return PayrollDisbursementSettings.for_company(
        payroll_run.company_id).bank_advice_follows_approval


def _approved_as(record, kind, follows_approval):
    """
    Whether the setting is on and ``record`` was approved as ``kind`` ('BANK' or 'CASH').

    False for a record with no frozen split (approved before the split was recorded), which
    therefore keeps being judged on the employee's current details.
    """
    return follows_approval and record.approved_payment_type == kind


def _account_for(record, current, follows_approval):
    """
    The account number to credit: the ``current`` one, so a correction reaches the bank,
    else the one approved with the run when the advice follows the approval.
    """
    if current or not _approved_as(record, 'BANK', follows_approval):
        return current
    approved = (record.approved_account_number or '').strip()
    # The placeholder run_summary stores for a bank with no number.
    return '' if approved == 'Not Available' else approved


#: Why an employee cannot, or probably should not, go on this letter.
#:
#: Hard flags describe people :func:`generate_advice` would drop anyway, so the picker
#: refuses to tick them rather than letting somebody select a row that silently vanishes.
#: Soft flags are shown, unticked, and tickable — a company that pays a cash employee by
#: bank this once is doing something legitimate, and hiding the row would leave them no
#: way to tell an omission from an absence.
#:
#: ``NO_ACCOUNT`` is hard: a line with no account number is an instruction the bank
#: cannot credit, so the generator refuses it rather than printing a blank row.
HARD_FLAGS = ('ALREADY_PAID', 'ZERO_NET', 'NO_ACCOUNT', 'ON_HOLD', 'APPROVED_AS_CASH')

#: Worth showing, but no reason to leave someone off the default selection.
INFO_FLAGS = ('PARTIALLY_PAID',)

FLAG_LABELS = {
    'ALREADY_PAID': 'Already paid in this run',
    'ON_HOLD': 'Salary on hold',
    'PARTIALLY_PAID': 'Part already paid — advised for the rest',
    'ZERO_NET': 'No net salary to pay',
    'NO_ACCOUNT': 'No bank account number on record',
    'APPROVED_AS_CASH': 'Approved as cash in this run',
    'NON_BANK_METHOD': 'Paid by a method other than bank transfer',
    'ALREADY_ADVISED': 'Already on another advice for this run',
    'NO_LOCATION': 'No salary or working location',
}


def advised_employee_pks(payroll_run, *, exclude_advice=None):
    """``{employee_pk: {'advice_id', 'reference_no', 'status'}}`` for this run.

    Cancelled advices are excluded: one that was withdrawn is not an instruction the
    bank holds, so an employee on it is free to be advised again. ``exclude_advice``
    lets an advice ask who *else* covers its people without matching itself.
    """
    lines = (BankAdviceLine.objects
             .filter(advice__payroll_run=payroll_run)
             .exclude(advice__status=BankAdvice.STATUS_CANCELLED)
             .select_related('advice')
             .order_by('advice__pk'))
    if exclude_advice is not None:
        lines = lines.exclude(advice=exclude_advice)

    # Latest advice wins — if somebody is on two, the most recent is the one they
    # will ask about.
    return {line.employee_id: {'advice_id': line.advice_id,
                               'reference_no': line.advice.reference_no,
                               'status': line.advice.status}
            for line in lines}


def selection_options(payroll_run):
    """Who this run *could* be advised for, with the reasons they might not be.

    Built from :class:`PayrollRecord` — the same source :func:`select_records` reads,
    with the same location rule and the same ordering — because a picker that
    disagreed with the generator is how somebody ends up selecting forty people and
    raising a letter for thirty-one. The flags are computed here rather than in the
    browser for the same reason: one implementation of the rule, on the side that
    owns it.

    Returns ``(employees, locations, totals)``.
    """
    records = (PayrollRecord.objects
               .filter(payroll_run=payroll_run)
               .select_related('employee', *RECORD_SNAPSHOT_SELECT)
               .order_by('employee__employee_id'))
    records = sorted(
        records,
        key=lambda record: (
            (_effective_location(record).name
             if _effective_location(record) else 'zzz'),
            record.employee.employee_id or ''))

    methods = _primary_payment_methods([record.employee_id for record in records])
    advised = advised_employee_pks(payroll_run)
    held = _held_employee_ids(payroll_run)
    follows_approval = _follows_approval(payroll_run)

    employees = []
    for record in records:
        employee = record.employee
        location = _effective_location(record)
        method = methods.get(employee.pk, {})
        account_number = _account_for(
            record, method.get('account_number', ''), follows_approval)
        method_type = method.get('method_type', '')
        net_salary = to_decimal(record.net_salary).quantize(Decimal('0.01'))
        outstanding = _outstanding(record)
        advised_on = advised.get(employee.pk)

        flags = []
        if record.is_paid:
            flags.append('ALREADY_PAID')
        if net_salary <= ZERO:
            flags.append('ZERO_NET')
        if employee.pk in held:
            flags.append('ON_HOLD')
        if not record.is_paid and to_decimal(record.amount_paid) > ZERO:
            flags.append('PARTIALLY_PAID')
        if _approved_as(record, 'CASH', follows_approval):
            flags.append('APPROVED_AS_CASH')
        if not account_number:
            flags.append('NO_ACCOUNT')
        # Approved as bank settles it: the statement counts them in its bank total
        # whatever their PaymentMethod says.
        if (method_type and method_type != PaymentMethod.MethodType.BANK
                and not _approved_as(record, 'BANK', follows_approval)):
            flags.append('NON_BANK_METHOD')
        if advised_on:
            flags.append('ALREADY_ADVISED')
        if location is None:
            flags.append('NO_LOCATION')

        eligible = not any(flag in HARD_FLAGS for flag in flags)
        employees.append({
            'employee_id': employee.employee_id or '',
            'employee_pk': employee.pk,
            'name': employee.employee_full_name(),
            'designation': record_designation_title(record),
            'location_id': getattr(location, 'id', None),
            'location_name': getattr(location, 'name', '') or 'Unassigned',
            'location_short_name': getattr(location, 'short_name', '') or '',
            'net_salary': str(net_salary),
            # What an advice for this person would carry: the net salary, less anything
            # already paid of it.
            'outstanding': str(outstanding),
            'amount_paid': str(to_decimal(record.amount_paid).quantize(Decimal('0.01'))),
            'is_paid': record.is_paid,
            'on_hold': employee.pk in held,
            'account_number': account_number,
            'payment_method': method_type,
            'eligible': eligible,
            'selectable': eligible and not [f for f in flags if f not in INFO_FLAGS],
            'flags': flags,
            'flag_labels': [FLAG_LABELS[flag] for flag in flags],
            'advised_on': advised_on,
        })

    locations = _location_rollup(employees)
    totals = {
        'roster_count': payroll_run.employees.count(),
        'record_count': len(employees),
        'eligible_count': sum(1 for row in employees if row['eligible']),
        'selectable_count': sum(1 for row in employees if row['selectable']),
        'eligible_total': str(_sum_of(employees, lambda row: row['eligible'])),
        'selectable_total': str(_sum_of(employees, lambda row: row['selectable'])),
    }
    return employees, locations, totals


def _sum_of(employees, predicate):
    return sum((to_decimal(row['outstanding']) for row in employees if predicate(row)),
               ZERO).quantize(Decimal('0.01'))


def _outstanding(record):
    """What is still owed on a record — the amount an advice line for it carries."""
    return to_decimal(record.outstanding).quantize(Decimal('0.01'))


def _held_employee_ids(payroll_run):
    from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils
    return PayrollHoldUtils.active_hold_employee_ids(payroll_run)


def _location_rollup(employees):
    """One row per location, in the order the employees are already sorted into."""
    buckets = {}
    for row in employees:
        key = row['location_id']
        bucket = buckets.get(key)
        if bucket is None:
            bucket = buckets[key] = {
                'id': key, 'name': row['location_name'],
                'short_name': row['location_short_name'],
                'employee_count': 0, 'eligible_count': 0, 'selectable_count': 0,
                'flagged_count': 0, 'selectable_total': ZERO,
            }
        bucket['employee_count'] += 1
        bucket['eligible_count'] += 1 if row['eligible'] else 0
        if row['selectable']:
            bucket['selectable_count'] += 1
            bucket['selectable_total'] += to_decimal(row['outstanding'])
        elif row['eligible']:
            # Eligible but held back by a soft flag — the number the "show flagged"
            # toggle is counting.
            bucket['flagged_count'] += 1

    rollup = list(buckets.values())
    for bucket in rollup:
        bucket['selectable_total'] = str(bucket['selectable_total'].quantize(
            Decimal('0.01')))
    return rollup


def resolve_employee_ids(payroll_run, employee_ids):
    """Validate a selection of employee codes against this run's payroll records.

    ``EmployeeBasicInformation.employee_id`` is a ``CharField(primary_key=True)`` — the
    code *is* the primary key, so there is only ever one id space here, not two to
    reconcile.

    This exists to raise rather than filter silently. Filtering silently is what
    produced the bug this closes: a selection that matched nothing fell through to
    "none of the selected employees has a net salary to pay", which sent whoever was
    debugging it looking at salaries instead of at the ids.

    Checked against this run's *payroll records* rather than its employee roster —
    the same set :func:`select_records` reads — so a match here is guaranteed to have
    a record to pay. Somebody added to the run but never calculated has no record, and
    is correctly reported as not in it.
    """
    tokens = [str(value).strip() for value in employee_ids if str(value).strip()]
    if not tokens:
        return []

    in_run = set(PayrollRecord.objects.filter(payroll_run=payroll_run)
                 .values_list('employee_id', flat=True))
    unknown = [token for token in tokens if token not in in_run]
    if unknown:
        raise ValidationError(
            f"These employees are not in this payroll run: {', '.join(unknown)}. "
            f"Refresh the selection — the run may have changed since it was opened.")
    return tokens


def select_records(payroll_run, *, location_ids=None, employee_ids=None):
    """The payroll records this advice covers, ordered location then employee id.

    ``employee_ids`` are employee codes (``EmployeeBasicInformation.employee_id``,
    which is that model's primary key), checked against this run by
    :func:`resolve_employee_ids` before the filter runs. ``location_ids`` are
    :class:`CompanyLocation` primary keys.

    An employee selection wins over a location one. Both together is a caller bug
    rather than an intersection, so it is logged and the employees are honoured: they
    are the narrower and more deliberate of the two.
    """
    records = (PayrollRecord.objects
               .filter(payroll_run=payroll_run)
               .select_related('employee', *RECORD_SNAPSHOT_SELECT)
               .order_by('employee__employee_id'))

    if employee_ids:
        if location_ids:
            logger.warning(
                'Bank advice selection for run %s carried both employee_ids and '
                'location_ids; honouring the employees.', payroll_run.pk)
        records = records.filter(
            employee_id__in=resolve_employee_ids(payroll_run, employee_ids))
    elif location_ids:
        ids = [int(value) for value in location_ids]
        # The location each record was calculated against (salary, else working),
        # not the employee's current one: moving someone after the run must not move
        # their pay into another site's advice.
        records = records.filter(record_location_q(ids))
    else:
        raise ValidationError(
            'Select the locations or the employees this advice covers. An advice '
            'that silently covered the whole run would instruct the bank to pay '
            'more than the person raising it intended.')

    return sorted(
        records,
        key=lambda record: (
            (_effective_location(record).name
             if _effective_location(record) else 'zzz'),
            record.employee.employee_id or ''))


def generate_advice(payroll_run, *, company, erp_bank_account_id='', **fields):
    """
    Create one :class:`BankAdvice` with its schedule, and return it.

    The bank block is derived from the ERP bank account the company pays salary from —
    named, or configured as the payroll-disbursement default, or ERP's own default —
    and only the fields the caller left blank are filled in. If ERP cannot be reached
    the letter is still raised from whatever was typed.

    Resolution happens **here, outside the transaction** that :func:`_generate_advice`
    opens. It makes an HTTP call, and a slow accounting service must not hold a payroll
    write transaction open for the length of its timeout.
    """
    if payroll_run.status not in ADVISABLE_RUN_STATUSES:
        raise ValidationError(
            f'A bank advice can only be raised for an approved payroll run. '
            f'"{payroll_run.run_name}" is {payroll_run.get_status_display()}.')

    row, resolved_id, note = resolve_bank_account(company, erp_bank_account_id)
    fields = fill_bank_block(row, fields)
    if not fields.get('bank_name'):
        raise ValidationError(
            'Choose the ERP bank account this salary is paid from, or type the '
            f'bank\'s name.{" " + note if note else ""}')

    return _generate_advice(payroll_run, company=company,
                            erp_bank_account_id=resolved_id, **fields)


@transaction.atomic
def _generate_advice(payroll_run, *, company, template=None, location_ids=None,
                     employee_ids=None, bank_name='', bank_short='', branch_name='',
                     branch_city='', recipient_designation='The Manager',
                     company_account_no='', erp_bank_account_id='',
                     signatory_name='', signatory_designation='', purpose='Salary',
                     advice_date=None, reference_no='', notes='', actor=None,
                     amounts=None):
    """
    The write half: everything that has to happen in one transaction.

    ``amounts`` (``{employee_id: '12500.00'}``) advises a *part* of what somebody is
    owed — the disburse window raising a letter for a part-payment batch. Anyone not
    named is advised for their whole outstanding balance, as before. Each amount is
    checked against what is still owed, so the letter can never tell the bank to pay
    more than payroll does.

    Zero-net employees are dropped rather than listed at 0.00 — a bank rejects a
    nil credit instruction, and a schedule the bank sends back is worse than one
    that is a row shorter.

    Employees with no bank account number never go on the schedule. Named
    explicitly, they are refused by name — the picker will not tick them, so a
    selection carrying one is stale or hand-built, and dropping it silently would
    leave somebody believing they had been advised. Swept in by a location, they
    are left off, the same as a zero-net row.

    The same goes for anyone whose salary is on hold or already paid in full: the
    bank must never be told to pay them. A part-paid employee is advised for what is
    still owed, not the whole net salary — each line carries the outstanding amount,
    so paying the advice settles exactly what is left.

    And, when the company's ``bank_advice_follows_approval`` is on, for anyone approved
    as cash with the run, whatever bank details they have gained since.
    """
    advice_date = advice_date or _default_advice_date(payroll_run)
    bank_short = bank_short or bank_short_code(bank_name)

    records = select_records(payroll_run, location_ids=location_ids,
                             employee_ids=employee_ids)
    held = _held_employee_ids(payroll_run)
    blocked = [record for record in records
               if record.employee_id in held or record.is_paid]
    if blocked and employee_ids:
        names = ', '.join(
            f'{record.employee.employee_full_name()} ({record.employee_id}) — '
            f'{"salary on hold" if record.employee_id in held else "already paid"}'
            for record in blocked)
        raise ValidationError(
            f'These employees cannot be put on a bank advice: {names}. Take them off '
            f'the selection.')
    records = [record for record in records if record not in blocked]

    follows_approval = _follows_approval(payroll_run)
    cash_approved = [record for record in records
                     if _approved_as(record, 'CASH', follows_approval)]
    if cash_approved and employee_ids:
        names = ', '.join(f'{record.employee.employee_full_name()} '
                          f'({record.employee_id})' for record in cash_approved)
        raise ValidationError(
            f'These employees were approved as cash in this payroll run and cannot be '
            f'added to a bank advice: {names}. Take them off the selection.')
    if cash_approved and len(cash_approved) == len(records):
        raise ValidationError(
            'Everyone selected was approved as cash in this payroll run, so there is '
            'nothing to instruct the bank to credit.')
    records = [record for record in records if record not in cash_approved]

    payable = [record for record in records if _outstanding(record) > ZERO]
    if not payable:
        raise ValidationError(
            'None of the selected employees has a net salary to pay, so there is '
            'nothing to instruct the bank to credit.')

    current = _bank_account_numbers([record.employee_id for record in payable])
    accounts = {
        record.employee_id: _account_for(
            record, current.get(record.employee_id, ''), follows_approval)
        for record in payable}
    unbanked = [record for record in payable if not accounts.get(record.employee_id)]
    if unbanked and employee_ids:
        names = ', '.join(f'{record.employee.employee_full_name()} '
                          f'({record.employee_id})' for record in unbanked)
        raise ValidationError(
            f'These employees have no bank account number on record and cannot be '
            f'added to a bank advice: {names}. Add their bank details first, or '
            f'leave them off the selection.')
    payable = [record for record in payable if accounts.get(record.employee_id)]
    if not payable:
        raise ValidationError(
            'None of the selected employees has a bank account number on record, so '
            'there is nothing the bank could credit.')

    line_amounts = _clean_line_amounts(payable, amounts)

    if not reference_no:
        settings = PayrollDisbursementSettings.for_company(company)
        serial = PayrollDisbursementSettings.allocate_advice_serial(company)
        reference_no = render_reference(
            settings.bank_advice_ref_pattern, serial=serial, company=company,
            bank_short=bank_short, payroll_run=payroll_run, advice_date=advice_date)

    if BankAdvice.objects.filter(company=company, reference_no=reference_no).exists():
        raise ValidationError(
            f"Reference number '{reference_no}' is already used by another advice "
            f"for this company.")

    total = sum(line_amounts.values(), ZERO)
    number_format = getattr(template, 'number_format', FORMAT_SOUTH_ASIAN) \
        or FORMAT_SOUTH_ASIAN

    advice = BankAdvice.objects.create(
        company=company, payroll_run=payroll_run, template=template,
        reference_no=reference_no, advice_date=advice_date,
        bank_name=bank_name, bank_short=bank_short, branch_name=branch_name,
        branch_city=branch_city, recipient_designation=recipient_designation,
        company_account_no=company_account_no,
        erp_bank_account_id=erp_bank_account_id,
        signatory_name=signatory_name, signatory_designation=signatory_designation,
        purpose=purpose or 'Salary',
        total_amount=total.quantize(Decimal('0.01')),
        amount_in_words=amount_in_words(total, number_format=number_format),
        notes=notes, created_by=actor)

    locations = set()
    lines = []
    for serial, record in enumerate(payable, start=1):
        employee = record.employee
        location = _effective_location(record)
        if location:
            locations.add(location.pk)
        lines.append(BankAdviceLine(
            advice=advice, employee=employee, serial=serial,
            employee_name=employee.employee_full_name(),
            employee_code=employee.employee_id or '',
            designation=record_designation_title(record),
            account_number=accounts[employee.pk],
            project_code=(getattr(location, 'short_name', '') or
                          getattr(location, 'name', '') or ''),
            amount=line_amounts[record.employee_id],
            purpose=purpose or 'Salary'))
    BankAdviceLine.objects.bulk_create(lines)

    # Recorded from the employees actually on the schedule rather than from what
    # was asked for: a location filter that matched nobody must not appear on the
    # cover page of a letter that does not pay anyone there.
    advice.locations.set(locations)
    return advice


def line_progress(advice):
    """``{employee_id: {'amount', 'paid', 'remaining', 'settled'}}`` for each line.

    ``paid`` is what has been paid *against this letter* — posted ledger rows naming it —
    so a line advising a part-payment is settled once that part has gone out, even though
    the payroll record itself is still owed the rest. A line whose record has since been
    paid in full by any route is settled too: there is nothing left the bank could pay.

    This is what makes a part-payment advice safe. Settlement used to wait for every
    record on the letter to be paid in full, so an advice for half a salary would never
    settle and the next batch against it would pay the same half again.
    """
    lines = list(advice.lines.values_list('employee_id', 'amount'))
    employee_ids = [employee_id for employee_id, _ in lines]
    paid = {}
    for employee_id, amount in (PayrollRecordPayment.objects
                                .filter(bank_advice=advice,
                                        status=PayrollRecordPayment.STATUS_POSTED)
                                .values_list('employee_id', 'amount')):
        paid[employee_id] = paid.get(employee_id, ZERO) + to_decimal(amount)
    fully_paid = set(PayrollRecord.objects
                     .filter(payroll_run_id=advice.payroll_run_id,
                             employee_id__in=employee_ids, is_paid=True)
                     .values_list('employee_id', flat=True))

    progress = {}
    for employee_id, amount in lines:
        amount = to_decimal(amount).quantize(Decimal('0.01'))
        done = paid.get(employee_id, ZERO).quantize(Decimal('0.01'))
        remaining = max(ZERO, amount - done)
        settled = remaining <= ZERO or employee_id in fully_paid
        progress[employee_id] = {
            'amount': amount,
            'paid': done,
            'remaining': ZERO if settled else remaining,
            'settled': settled,
        }
    return progress


def _clean_line_amounts(payable, amounts=None):
    """``{employee_id: Decimal}`` — what each line on the schedule instructs the bank to pay.

    Mirrors ``PayrollDisbursementUtils.clean_amounts``' rules for a typed amount (two
    decimals, more than zero, no more than is owed), because the batch that pays this
    letter will be held to exactly these figures.
    """
    amounts = {str(key): value for key, value in (amounts or {}).items()
               if value not in (None, '')}
    by_employee = {str(record.employee_id): record for record in payable}

    strangers = sorted(set(amounts) - set(by_employee))
    if strangers:
        raise ValidationError(
            f'Amounts were given for {len(strangers)} employee(s) who are not on this '
            f'advice: {", ".join(strangers[:5])}.')

    cleaned = {}
    for employee_id, record in by_employee.items():
        outstanding = _outstanding(record)
        raw = amounts.get(employee_id)
        if raw is None:
            cleaned[record.employee_id] = outstanding
            continue
        text = str(raw).strip()
        try:
            amount = Decimal(text)
        except Exception:
            amount = None
        if amount is None or not amount.is_finite() or amount.as_tuple().exponent < -2:
            raise ValidationError(
                f'The amount for {employee_id} must be a number with up to two decimals.')
        if amount <= ZERO:
            raise ValidationError(f'The amount for {employee_id} must be more than zero.')
        if amount > outstanding:
            raise ValidationError(
                f'{employee_id} is owed {outstanding}, so the advice cannot ask the bank '
                f'to pay {amount.quantize(Decimal("0.01"))}.')
        cleaned[record.employee_id] = amount.quantize(Decimal('0.01'))
    return cleaned


def _default_advice_date(payroll_run):
    """The pay period's last date, not today.

    Same rule the payable voucher follows: the letter settles a named month, and
    dating it by the day somebody happened to press the button puts a June salary
    advice in July for anyone who raised it late.
    """
    period = getattr(payroll_run, 'pay_period', None)
    return getattr(period, 'end_date', None) or localtime(now()).date()


def duplicate_advice_warnings(advice):
    """Lines on this advice that another live advice for the same run also covers.

    A warning rather than a refusal. Raising a second advice for somebody is
    occasionally right — a first letter was cancelled at the branch, or a location was
    split across two letters on the bank's own instruction — and the generator has no
    way to tell that from a mistake. What it can do is say so, before the letter is
    issued rather than when the bank pays twice.
    """
    others = advised_employee_pks(advice.payroll_run, exclude_advice=advice)
    return [(line, others[line.employee_id]) for line in advice.lines.all()
            if line.employee_id in others]


def missing_account_numbers(advice):
    """Lines the bank cannot act on, for the warning above the Issue button.

    Generation no longer writes such lines, so this only finds advices raised
    before that rule — which must still never be *sent* with them, and finding
    out at the branch counter is the expensive way to find out.
    """
    return [line for line in advice.lines.all() if not line.account_number]
