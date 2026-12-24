"""
Placeholder substitution for company-authored template text.

``{{employee_name}}`` in a template's body becomes the applicant's name. The
implementation is a **strict regex pass over a closed key set** — deliberately
*not* ``django.template.Template``.

That distinction is the whole security story of this feature. The text being
rendered is written by a company user through the template editor and rendered
on the server. Django's engine would let that author write ``{% load %}``,
``{% include %}``, or walk the render context through attribute access; a closed
key set means the only thing a template can produce is a value this module chose
to expose. There is no sandbox to get right and no filter to keep up to date.

Unknown placeholders render as empty rather than as literal ``{{junk}}``, and
are returned as warnings so the editor can show the author exactly which keys it
did not recognise.
"""

import re

from report_engine.formatting import fmt_date, fmt_number

#: Only ``{{key}}`` with a bare identifier is a placeholder. Anything else —
#: including ``{% ... %}`` — is literal text and is printed as written.
PLACEHOLDER_RE = re.compile(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}')

#: ``{key: (label, group)}`` — the editor's insert menu is built from this, and
#: `resolve` refuses to substitute anything absent from it.
PLACEHOLDERS = {
    # Employee
    'employee_name': ('Employee Name', 'Employee'),
    'employee_id': ('Employee ID', 'Employee'),
    'designation': ('Designation', 'Employee'),
    'department': ('Department', 'Employee'),
    'working_location': ('Working Location (Project)', 'Employee'),
    'joining_date': ('Joining Date', 'Employee'),
    'employee_email': ('Employee Email', 'Employee'),
    'employee_phone': ('Employee Phone', 'Employee'),
    # Company
    'company_name': ('Company Name', 'Company'),
    'company_address': ('Company Address', 'Company'),
    # The request itself
    'module_name': ('Module Name (Loan / Salary Advance)', 'Request'),
    'module_name_lower': ('Module Name, lowercase', 'Request'),
    'module_short': ('Module Short Code (LN / SA)', 'Request'),
    'record_id': ('Record ID', 'Request'),
    'amount': ('Requested Amount', 'Request'),
    'reason': ('Stated Reason', 'Request'),
    'purpose': ('Purpose Category', 'Request'),
    'installments': ('Number of Installments', 'Request'),
    'installment_amount': ('Installment Amount', 'Request'),
    'request_date': ('Request Date', 'Request'),
    'recovery_start': ('Recovery Starts', 'Request'),
    'advance_month': ('Advance Recovery Month (salary advance templates only)', 'Request'),
    'advance_year': ('Advance Recovery Year (salary advance templates only)', 'Request'),
    'recovery_month': ('Recovery Month (loan and salary advance templates)', 'Request'),
    'recovery_year': ('Recovery Year (loan and salary advance templates)', 'Request'),
    'status': ('Status', 'Request'),
    'loan_type': ('Loan Type (loan templates only)', 'Request'),
    'interest_rate': ('Interest Rate (loan templates only)', 'Request'),
    'payroll_run': ('Payroll Run (payment collection templates only)', 'Request'),
    'pay_period': ('Pay Period (payment collection templates only)', 'Request'),
    'pay_period_month': ('Pay Period Month (payment collection templates only)', 'Request'),
    'pay_period_year': ('Pay Period Year (payment collection templates only)', 'Request'),
    'net_amount': ('Net Salary to Collect (payment collection templates only)', 'Request'),
    'bank_details': ('Bank Name, A/C Number (payment collection templates only)', 'Request'),
    # Salary
    'monthly_gross': ('Monthly Salary', 'Salary'),
    'existing_deduction': ('Existing Monthly Deduction', 'Salary'),
    'total_deduction': ('Total Monthly Deduction', 'Salary'),
    'net_after_deduction': ('Net Salary After Deduction', 'Salary'),
    'gross_salary': ('Gross Salary (payment collection templates only)', 'Salary'),
    'total_deductions': ('Total Deductions (payment collection templates only)', 'Salary'),
    # Dates
    'today': ('Today\'s Date', 'Date'),
    'year': ('Current Year', 'Date'),
}

#: Keys that only make sense for one module. Used by the editor to grey the
#: others out, and by `unavailable_for` to warn rather than silently blank.
MODULE_ONLY = {
    'LOAN': {'loan_type', 'interest_rate', 'recovery_month', 'recovery_year'},
    'SALARY_ADVANCE': {'advance_month', 'advance_year', 'recovery_month', 'recovery_year'},
    'PAYROLL_PAYMENT_COLLECTION': {'payroll_run', 'pay_period', 'pay_period_month',
                                  'pay_period_year', 'net_amount', 'bank_details', 'gross_salary', 'total_deductions'},
}


def catalogue(module=None):
    """The insert menu: ``[{key, label, group, available}]``, grouped-friendly."""
    restricted = set()
    for other_module, keys in MODULE_ONLY.items():
        if module and other_module != module:
            restricted |= keys
    if module:
        restricted -= MODULE_ONLY.get(module, set())
    return [
        {'key': key, 'label': label, 'group': group,
         'available': key not in restricted}
        for key, (label, group) in PLACEHOLDERS.items()
    ]


def resolve(text, context):
    """
    Substitute ``{{key}}`` from ``context``.

    Returns ``(rendered_text, unknown_keys)``. A key that is registered but has
    no value in this context renders empty and is *not* reported — that is a
    template using an optional field, which is fine. A key that is not
    registered at all renders empty and *is* reported, because it is either a
    typo or a placeholder somebody expected to exist.
    """
    if not text:
        return '', set()

    unknown = set()

    def substitute(match):
        key = match.group(1)
        if key not in PLACEHOLDERS:
            unknown.add(key)
            return ''
        value = context.get(key)
        return '' if value is None else str(value)

    return PLACEHOLDER_RE.sub(substitute, str(text)), unknown


def _bank_details(employee):
    """``'Trust Bank Ltd, 0016-0316015051'``, or ``'N/A'`` with no account on file."""
    try:
        bank = employee.employeebankinformation
    except Exception:
        return 'N/A'
    name = (bank.bank_name or '').strip()
    account = (bank.account_number or '').strip()
    return ', '.join(part for part in (name, account) if part) or 'N/A'


def bank_detail_rows(employee):
    """``[{label, value}]`` for the Bank Details table under the Salary Breakdown."""
    try:
        bank = employee.employeebankinformation
    except Exception:
        bank = None

    def value(field):
        return (getattr(bank, field, None) or '').strip() or 'N/A'

    return [
        {'label': 'Bank Name', 'value': value('bank_name')},
        {'label': 'Bank A/C Name', 'value': value('account_holder_name')},
        {'label': 'Bank A/C No.', 'value': value('account_number')},
    ]


def _payroll_collection_context(record, *, employee, company, salary):
    """Placeholder values for a payroll payment collection application."""
    from django.utils.timezone import localtime, now
    from ...serializers import payroll_collection_breakdown

    today = localtime(now()).date()
    breakdown = payroll_collection_breakdown(record) or {}
    payroll_run = record.payroll_run
    pay_period = getattr(payroll_run, 'pay_period', None)

    return {
        'employee_name': employee.employee_full_name(),
        'employee_id': employee.employee_id,
        'designation': getattr(employee.employee_designation, 'title', '') or '',
        'department': getattr(employee.employee_department, 'name', '') or '',
        'working_location': getattr(employee.employee_working_location, 'name', '') or '',
        'joining_date': fmt_date(getattr(employee, 'employee_joining_date', None)),
        'employee_email': getattr(employee, 'employee_personal_email', '') or '',
        'employee_phone': (getattr(employee, 'employee_personal_contact_no', '')
                           or getattr(employee, 'employee_office_contact_no', '') or ''),

        'company_name': getattr(company, 'name', '') or '',
        'company_address': (company.get_company_address()
                            if company and hasattr(company, 'get_company_address')
                            else ''),

        'module_name': 'Payroll Payment Collection',
        'module_name_lower': 'payroll payment collection',
        'module_short': 'PC',
        'record_id': record.pk,
        'amount': fmt_number(record.amount),
        'net_amount': fmt_number(record.amount),
        'reason': record.reason or '',
        'request_date': fmt_date(record.created_at),
        'status': record.get_status_display(),
        'payroll_run': getattr(payroll_run, 'run_name', '') or '',
        'pay_period': getattr(pay_period, 'period_name', '') or '',
        'pay_period_month': (pay_period.start_date.strftime('%B')
                             if getattr(pay_period, 'start_date', None) else ''),
        'pay_period_year': (pay_period.start_date.year
                            if getattr(pay_period, 'start_date', None) else ''),
        'bank_details': _bank_details(employee),

        # `gross_salary` on the letter means total earnings — the slip's Gross Pay.
        'gross_salary': fmt_number(breakdown.get('totals', {}).get('gross_pay')),
        'total_deductions': fmt_number(
            breakdown.get('totals', {}).get('recorded_total_deductions')),
        'monthly_gross': fmt_number(salary.get('monthly_gross')),

        'today': fmt_date(today),
        'year': today.year,
    }


def build_context(record, module, *, employee, company, salary):
    """
    The value for every registered placeholder, for one application.

    Values are pre-formatted for display here rather than in the renderer, so
    the on-screen preview and the PDF show byte-identical text.
    """
    if module == 'PAYROLL_PAYMENT_COLLECTION':
        return _payroll_collection_context(
            record, employee=employee, company=company, salary=salary)

    is_loan = module == 'LOAN'
    module_name = 'Loan' if is_loan else 'Salary Advance'
    amount = (record.loan_amount if is_loan else record.advance_amount)
    installments = (record.total_installments if is_loan
                    else record.recovery_installments)
    request_date = record.loan_date if is_loan else record.advance_date

    if is_loan:
        recovery_start = fmt_date(record.repayment_start_date or record.loan_date)
    else:
        period = getattr(record, 'recovery_start_period', None)
        recovery_start = period.period_name if period else ''

    # The month recovery starts in, not the month the request was raised: an
    # advance raised on 17 Sep that recovers from August must read "August".
    # Falls back to the request date only when no recovery start is set.
    if is_loan:
        recovery_month_date = record.repayment_start_date or record.loan_date
    else:
        recovery_month_date = period.start_date if period else record.advance_date

    from django.utils.timezone import localtime, now
    today = localtime(now()).date()

    return {
        'employee_name': employee.employee_full_name(),
        'employee_id': employee.employee_id,
        'designation': getattr(employee.employee_designation, 'title', '') or '',
        'department': getattr(employee.employee_department, 'name', '') or '',
        'working_location': getattr(employee.employee_working_location, 'name', '') or '',
        'joining_date': fmt_date(getattr(employee, 'employee_joining_date', None)),
        'employee_email': getattr(employee, 'employee_personal_email', '') or '',
        'employee_phone': (getattr(employee, 'employee_personal_contact_no', '')
                           or getattr(employee, 'employee_office_contact_no', '') or ''),

        'company_name': getattr(company, 'name', '') or '',
        'company_address': (company.get_company_address()
                            if company and hasattr(company, 'get_company_address')
                            else ''),

        'module_name': module_name,
        'module_name_lower': module_name.lower(),
        'module_short': 'LN' if is_loan else 'SA',
        'record_id': record.pk,
        'amount': fmt_number(amount),
        'reason': record.reason or '',
        'purpose': record.get_purpose_display() if record.purpose else '',
        'installments': installments,
        'installment_amount': fmt_number(record.installment_amount),
        'request_date': fmt_date(request_date),
        'recovery_start': recovery_start,
        'status': record.get_status_display(),
        'loan_type': record.loan_type.loan_name if is_loan else '',
        'interest_rate': f'{record.interest_rate}%' if is_loan else '',
        'advance_month': '' if is_loan else recovery_month_date.strftime('%B'),
        'advance_year': '' if is_loan else recovery_month_date.year,
        'recovery_month': recovery_month_date.strftime('%B'),
        'recovery_year': recovery_month_date.year,

        'monthly_gross': fmt_number(salary.get('monthly_gross')),
        'existing_deduction': fmt_number(salary.get('existing_deduction')),
        'total_deduction': fmt_number(salary.get('total_deduction')),
        'net_after_deduction': fmt_number(salary.get('net_after_deduction')),

        'today': fmt_date(today),
        'year': today.year,
    }
