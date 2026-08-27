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

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import localtime, now

from report_engine.formatting import (
    FORMAT_SOUTH_ASIAN, ZERO, amount_in_words, to_decimal,
)

from ...models import (
    BankAdvice, BankAdviceLine, PaymentMethod, PayrollDisbursementSettings,
    PayrollRecord,
)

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


def _effective_location(employee):
    """Salary location falling back to working location — payroll's own rule."""
    return employee.employee_salary_location or employee.employee_working_location


def _bank_account_numbers(employee_ids):
    """``{employee_pk: account_number}`` in one query.

    Ordered so the primary method wins and a non-bank method never overwrites a
    bank one: an employee may hold a cash method marked primary and still have
    bank details the advice needs.
    """
    numbers = {}
    methods = (PaymentMethod.objects
               .filter(employee_id__in=employee_ids, is_active=True)
               .order_by('employee_id', '-is_primary', 'pk'))
    for method in methods:
        if method.employee_id in numbers:
            continue
        account = (method.credentials or {}).get('account_number')
        if account:
            numbers[method.employee_id] = str(account)
    return numbers


def select_records(payroll_run, *, location_ids=None, employee_ids=None):
    """The payroll records this advice covers, ordered location then employee id.

    ``employee_ids`` are employee *codes* (``EmployeeBasicInformation.employee_id``)
    because that is what the disbursement modal and every payroll endpoint pass
    around; ``location_ids`` are primary keys.
    """
    records = (PayrollRecord.objects
               .filter(payroll_run=payroll_run)
               .select_related('employee',
                               'employee__employee_designation',
                               'employee__employee_salary_location',
                               'employee__employee_working_location')
               .order_by('employee__employee_id'))

    if employee_ids:
        records = records.filter(employee__employee_id__in=list(employee_ids))
    elif location_ids:
        ids = [int(value) for value in location_ids]
        # Salary location first: an employee who has one is paid against it, so
        # the working location is only consulted for people with no salary
        # location at all. Matching on both unconditionally would drag in people
        # whose pay belongs to another site's advice.
        records = records.filter(
            Q(employee__employee_salary_location_id__in=ids)
            | Q(employee__employee_salary_location__isnull=True,
                employee__employee_working_location_id__in=ids))
    else:
        raise ValidationError(
            'Select the locations or the employees this advice covers. An advice '
            'that silently covered the whole run would instruct the bank to pay '
            'more than the person raising it intended.')

    return sorted(
        records,
        key=lambda record: (
            (_effective_location(record.employee).name
             if _effective_location(record.employee) else 'zzz'),
            record.employee.employee_id or ''))


@transaction.atomic
def generate_advice(payroll_run, *, company, template=None, location_ids=None,
                    employee_ids=None, bank_name='', bank_short='', branch_name='',
                    branch_city='', recipient_designation='The Manager',
                    company_account_no='', erp_bank_account_id='',
                    signatory_name='', signatory_designation='', purpose='Salary',
                    advice_date=None, reference_no='', notes='', actor=None):
    """
    Create one :class:`BankAdvice` with its schedule, and return it.

    Zero-net employees are dropped rather than listed at 0.00 — a bank rejects a
    nil credit instruction, and a schedule the bank sends back is worse than one
    that is a row shorter.
    """
    if payroll_run.status not in ADVISABLE_RUN_STATUSES:
        raise ValidationError(
            f'A bank advice can only be raised for an approved payroll run. '
            f'"{payroll_run.run_name}" is {payroll_run.get_status_display()}.')

    if not bank_name:
        raise ValidationError('The bank this advice is addressed to is required.')

    advice_date = advice_date or _default_advice_date(payroll_run)
    bank_short = bank_short or bank_short_code(bank_name)

    records = select_records(payroll_run, location_ids=location_ids,
                             employee_ids=employee_ids)
    payable = [record for record in records if to_decimal(record.net_salary) > ZERO]
    if not payable:
        raise ValidationError(
            'None of the selected employees has a net salary to pay, so there is '
            'nothing to instruct the bank to credit.')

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

    total = sum((to_decimal(record.net_salary) for record in payable), ZERO)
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

    accounts = _bank_account_numbers([record.employee_id for record in payable])
    locations = set()
    lines = []
    for serial, record in enumerate(payable, start=1):
        employee = record.employee
        location = _effective_location(employee)
        if location:
            locations.add(location.pk)
        lines.append(BankAdviceLine(
            advice=advice, employee=employee, serial=serial,
            employee_name=employee.employee_full_name(),
            employee_code=employee.employee_id or '',
            designation=getattr(employee.employee_designation, 'title', '') or '',
            account_number=accounts.get(employee.pk, ''),
            project_code=(getattr(location, 'short_name', '') or
                          getattr(location, 'name', '') or ''),
            amount=to_decimal(record.net_salary).quantize(Decimal('0.01')),
            purpose=purpose or 'Salary'))
    BankAdviceLine.objects.bulk_create(lines)

    # Recorded from the employees actually on the schedule rather than from what
    # was asked for: a location filter that matched nobody must not appear on the
    # cover page of a letter that does not pay anyone there.
    advice.locations.set(locations)
    return advice


def _default_advice_date(payroll_run):
    """The pay period's last date, not today.

    Same rule the payable voucher follows: the letter settles a named month, and
    dating it by the day somebody happened to press the button puts a June salary
    advice in July for anyone who raised it late.
    """
    period = getattr(payroll_run, 'pay_period', None)
    return getattr(period, 'end_date', None) or localtime(now()).date()


def missing_account_numbers(advice):
    """Lines the bank cannot act on, for the warning above the Issue button.

    An advice is worth raising with a few of these — the company chases the
    numbers and fills them in — but it must never be *sent* with them, and
    finding out at the branch counter is the expensive way to find out.
    """
    return [line for line in advice.lines.all() if not line.account_number]
