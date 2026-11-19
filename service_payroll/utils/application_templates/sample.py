"""
Representative sample data for the template editor's preview.

A company designs its application template *before* anybody has raised an
application, so the editor cannot depend on a real record existing. The sample
is built to exercise the parts of a template that are easy to get wrong: a long
multi-line reason, a name that needs the Bangla font, prior borrowing with mixed
conduct, and an approval chain that is part approved, part rejected, part
pending — so an author sees what a half-finished chain looks like rather than
discovering it on a real document.

Nothing here touches the database, and it is never used for a real record's
download — that path always goes through
:class:`~.context.ApplicationContextBuilder`.
"""

from decimal import Decimal

from report_engine.formatting import fmt_number, fmt_percent

from . import blocks as block_schema

SAMPLE_EMPLOYEE = {
    'employee_name': 'মোঃ রফিকুল ইসলাম',
    'employee_id': 'TCL10042',
    'designation': 'Senior Operator',
    'department': 'Production',
    'working_location': 'Head Office',
    'joining_date': '12 Mar 2019',
    'employee_email': 'rafiqul.islam@example.com',
    'employee_phone': '+8801712345678',
}

SAMPLE_REASON = (
    'My mother requires urgent cardiac surgery at Square Hospital. The hospital '
    'has issued an estimate of BDT 145,000 covering the operation, five days of '
    'post-operative care and medication.\n\n'
    'I have exhausted my savings on the initial diagnostics and respectfully '
    'request the company\'s assistance.')

SAMPLE_HISTORY = [
    {'type': 'Festival Loan', 'date': '12 Mar 2023', 'amount': '40,000.00',
     'installments': '10', 'paid': '40,000.00', 'outstanding': '0.00',
     'status': 'Completed', 'conduct': 'Cleared'},
    {'type': 'Emergency Loan', 'date': '05 Jan 2025', 'amount': '80,000.00',
     'installments': '12', 'paid': '55,000.00', 'outstanding': '25,000.00',
     'status': 'Active', 'conduct': 'Running'},
    {'type': 'Personal Loan', 'date': '18 Jun 2024', 'amount': '60,000.00',
     'installments': '12', 'paid': '20,000.00', 'outstanding': '40,000.00',
     'status': 'Active', 'conduct': 'In Arrears'},
]

# Deliberately mixed: an author must see that a rejected or still-pending layer
# prints as such, and does not quietly read as an approval.
SAMPLE_SIGNATORIES = [
    {'status': 'Approved', 'action_at': '11 Aug 2026 10:12 AM',
     'full_name': 'সালমা খাতুন', 'employee_id': 'TCL10007',
     'designation_title': 'HR Manager', 'department_name': 'Human Resources',
     'comments': 'Verified against the applicant\'s payslip.'},
    {'status': 'Rejected', 'action_at': '12 Aug 2026 09:40 AM',
     'full_name': 'Kamrul Hasan', 'employee_id': 'TCL10002',
     'designation_title': 'Head of Finance', 'department_name': 'Finance',
     'comments': 'Total exposure would exceed three times monthly salary.'},
    {'status': 'Pending', 'action_at': '', 'full_name': 'Tanvir Ahmed',
     'employee_id': 'TCL10001', 'designation_title': 'Managing Director',
     'department_name': '', 'comments': ''},
]


class _SampleRecord:
    """Just enough of a record for the renderer; never saved, never queried."""

    pk = 41


def _payment_collection_sample_context(company):
    """Sample data for a payroll payment collection template preview."""
    # The sample slip, as one arithmetic ladder — the same one
    # `ApplicationContextBuilder.payroll_breakdown` builds from a real record.
    # Kept as named figures rather than literals so the preview cannot drift into
    # showing totals that do not add up.
    base = Decimal('40000.00')
    house_rent, medical = Decimal('3000.00'), Decimal('2000.00')
    total_allowance = house_rent + medical
    gross = base + total_allowance

    late_deduction = Decimal('500.00')
    total_attendance = late_deduction
    total_income = gross - total_attendance

    income_tax = Decimal('2500.00')
    provident_fund = Decimal('2500.00')
    personal_loan = Decimal('1000.00')
    total_other = income_tax + provident_fund + personal_loan
    non_tax_other = provident_fund + personal_loan

    net = total_income - total_other
    deductions = total_attendance + total_other
    company_address = (company.get_company_address()
                       if company and hasattr(company, 'get_company_address')
                       else 'House 12, Road 5, Dhanmondi, Dhaka 1205')
    placeholders = {
        **SAMPLE_EMPLOYEE,
        'company_name': getattr(company, 'name', '') or 'Your Company Limited',
        'company_address': company_address,
        'module_name': 'Payroll Payment Collection',
        'module_name_lower': 'payroll payment collection',
        'module_short': 'PC',
        'record_id': _SampleRecord.pk,
        'amount': fmt_number(net),
        'net_amount': fmt_number(net),
        'reason': SAMPLE_REASON,
        'request_date': '10 Aug 2026',
        'status': 'Approved',
        'payroll_run': 'August 2026 Payroll',
        'pay_period': 'August 2026',
        'gross_salary': fmt_number(gross),
        'total_deductions': fmt_number(deductions),
        'monthly_gross': fmt_number(gross),
        'today': '13 Aug 2026',
        'year': 2026,
    }
    request_values = {
        'payroll_run': ('Payroll Run', 'August 2026 Payroll'),
        'pay_period': ('Pay Period', 'August 2026'),
        'amount': ('Net Wage to Collect', fmt_number(net)),
        'bank_account': ('Bank A/C & Bank', '1234567890123'),
        'reason': ('Reason', 'Salary not received in bank account'),
        'remarks': ('Remarks', '—'),
        'status': ('Status', 'Approved'),
    }
    payroll_breakdown = {
        'summary': [
            {'label': 'Gross Salary', 'value': fmt_number(base)},
            {'label': 'Total Allowance', 'value': fmt_number(total_allowance)},
            {'label': 'Gross Pay', 'value': fmt_number(gross)},
            {'label': 'Total Attendance Deduction', 'value': fmt_number(total_attendance)},
            {'label': 'Total Income', 'value': fmt_number(total_income)},
            {'label': 'Total Deduction', 'value': fmt_number(total_other)},
            {'label': 'Net Wage', 'value': fmt_number(net)},
        ],
        'allowances': [
            {'label': 'House Rent', 'value': fmt_number(house_rent)},
            {'label': 'Medical', 'value': fmt_number(medical)},
            {'label': 'Total Allowance', 'value': fmt_number(total_allowance)},
        ],
        # Attendance first, then the other deductions — tax excluded, since the
        # letter gives it its own group below.
        'deductions': [
            {'label': 'Late Deduction', 'value': fmt_number(late_deduction)},
            {'label': 'Total Attendance Deduction', 'value': fmt_number(total_attendance)},
            {'label': 'Provident Fund', 'value': fmt_number(provident_fund)},
            {'label': 'Personal Loan', 'value': fmt_number(personal_loan)},
            {'label': 'Total Other Deduction (excl. Tax)',
             'value': fmt_number(non_tax_other)},
        ],
        'taxes': [
            {'label': 'Income Tax', 'value': fmt_number(income_tax)},
            {'label': 'Total Tax', 'value': fmt_number(income_tax)},
        ],
        'outstanding': [
            {'label': 'Total Outstanding This Month', 'value': fmt_number(Decimal('0.00'))},
        ],
    }
    return {
        'module': 'PAYROLL_PAYMENT_COLLECTION',
        'record': _SampleRecord(),
        'employee': None,
        'company': company,
        'placeholders': placeholders,
        'request_details': request_values,
        'payroll_breakdown': payroll_breakdown,
        'salary': {},
        'salary_rows': {},
        'history': [],
        'signatories': SAMPLE_SIGNATORIES,
        'is_sample': True,
    }


def sample_context(module, company):
    """The same shape :meth:`ApplicationContextBuilder.build` returns."""
    if module == 'PAYROLL_PAYMENT_COLLECTION':
        return _payment_collection_sample_context(company)

    is_loan = module == 'LOAN'
    module_name = 'Loan' if is_loan else 'Salary Advance'

    amount = Decimal('150000.00')
    installment = Decimal('12500.00')
    installments = 12
    gross = Decimal('45000.00')
    existing = Decimal('6666.67')
    total_deduction = existing + installment

    placeholders = {
        **SAMPLE_EMPLOYEE,
        'company_name': getattr(company, 'name', '') or 'Your Company Limited',
        'company_address': (company.get_company_address()
                            if company and hasattr(company, 'get_company_address')
                            else 'House 12, Road 5, Dhanmondi, Dhaka 1205'),
        'module_name': module_name,
        'module_name_lower': module_name.lower(),
        'module_short': 'LN' if is_loan else 'SA',
        'record_id': _SampleRecord.pk,
        'amount': fmt_number(amount),
        'reason': SAMPLE_REASON,
        'purpose': 'Medical',
        'installments': installments,
        'installment_amount': fmt_number(installment),
        'request_date': '10 Aug 2026',
        'recovery_start': 'September 2026' if not is_loan else '01 Sep 2026',
        'recovery_month': 'September',
        'recovery_year': 2026,
        'advance_month': '' if is_loan else 'September',
        'advance_year': '' if is_loan else 2026,
        'status': 'Pending Approval',
        'loan_type': 'Emergency Loan' if is_loan else '',
        'interest_rate': '5.00%' if is_loan else '',
        'monthly_gross': fmt_number(gross),
        'existing_deduction': fmt_number(existing),
        'total_deduction': fmt_number(total_deduction),
        'net_after_deduction': fmt_number(gross - total_deduction),
        'today': '13 Aug 2026',
        'year': 2026,
    }

    if is_loan:
        request_values = {
            'loan_type': ('Loan Type', 'Emergency Loan'),
            'purpose': ('Purpose', 'Medical'),
            'loan_amount': ('Loan Amount', fmt_number(amount)),
            'interest_rate': ('Interest Rate', '5.00%'),
            'total_installments': ('Number of Installments', str(installments)),
            'installment_amount': ('Monthly Installment', fmt_number(installment)),
            'loan_date': ('Loan Date', '10 Aug 2026'),
            'repayment_start_date': ('Recovery From', '01 Sep 2026'),
            'status': ('Status', 'Pending Approval'),
            'monthly_gross': ('Monthly Salary', fmt_number(gross)),
            'bank_account': ('Bank A/C & Bank', '0123456789'),
        }
    else:
        request_values = {
            'purpose': ('Purpose', 'Medical'),
            'advance_amount': ('Advance Requested Amount', fmt_number(amount)),
            'recovery_installments': ('Number of Installments', str(installments)),
            'installment_amount': ('Monthly Recovery', fmt_number(installment)),
            'advance_date': ('Request Date', '10 Aug 2026'),
            'recovery_start_period': ('Recovery Period', 'September 2026'),
            'status': ('Status', 'Pending Approval'),
            'monthly_gross': ('Monthly Salary', fmt_number(gross)),
            'bank_account': ('Bank A/C & Bank', '0123456789 - TBL'),
        }

    salary = {
        'monthly_gross': gross,
        'existing_deduction': existing,
        'this_installment': installment,
        'total_deduction': total_deduction,
        'net_after_deduction': gross - total_deduction,
        'installment_pct': float(total_deduction / gross * 100),
    }
    labels = dict(block_schema.SALARY_CONTEXT_FIELDS)
    salary_rows = {
        'monthly_gross': (labels['monthly_gross'], fmt_number(gross)),
        'existing_deduction': (labels['existing_deduction'], fmt_number(existing)),
        'this_installment': (labels['this_installment'], fmt_number(installment)),
        'total_deduction': (labels['total_deduction'], fmt_number(total_deduction)),
        'net_after_deduction': (labels['net_after_deduction'],
                                fmt_number(gross - total_deduction)),
        'installment_pct': (labels['installment_pct'],
                            fmt_percent(salary['installment_pct'])),
    }

    advance_deductions = None
    if not is_loan:
        deduction_rows = [('Monthly Tax', Decimal('1250.00')),
                          ('Mess Fooding', Decimal('2400.00')),
                          ('Personal Loan', Decimal('6666.67'))]
        advance_deductions = [
            {'label': label, 'value': fmt_number(value), 'amount': value}
            for label, value in deduction_rows
        ]
        deduction_total = sum((value for _, value in deduction_rows), Decimal('0.00'))
        advance_deductions.append({'label': 'Total Deduction',
                                   'value': fmt_number(deduction_total),
                                   'amount': deduction_total, 'is_total': True})

    history = SAMPLE_HISTORY if is_loan else [
        {**row, 'type': 'Salary Advance'} for row in SAMPLE_HISTORY[:2]]

    return {
        'module': module,
        'record': _SampleRecord(),
        'employee': None,
        'company': company,
        'placeholders': placeholders,
        'request_details': request_values,
        'advance_deductions': advance_deductions,
        'salary': salary,
        'salary_rows': salary_rows,
        'history': history,
        'signatories': SAMPLE_SIGNATORIES,
        'is_sample': True,
    }
