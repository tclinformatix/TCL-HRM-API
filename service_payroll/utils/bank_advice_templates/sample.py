"""
Representative sample data for the template editor's preview.

A company designs its advice template *before* it has raised one, so the editor
cannot depend on a real advice existing. The sample exercises the parts that are
easy to get wrong: two locations (so the grouped schedule has something to
group), a name that needs the Bangla font, a long designation that has to wrap in
a narrow column, and an employee with no account number on file — the case that
must be visible on screen rather than discovered at the bank counter.

Nothing here touches the database, and it is never used for a real advice — that
path always goes through :class:`~.context.BankAdviceContextBuilder`.
"""

from decimal import Decimal

from report_engine.formatting import (
    FORMAT_SOUTH_ASIAN, ZERO, amount_in_words, fmt_date, fmt_money,
)

SAMPLE_ROWS = [
    ('TCL10001', 'মোঃ রফিকুল ইসলাম', 'Senior Operator', 'HO', '0021021000123456', '48500.00'),
    ('TCL10002', 'Kamrul Hasan', 'Assistant Manager, Procurement', 'HO', '0021021000123457', '76200.00'),
    ('TCL10003', 'সালমা খাতুন', 'HR Officer', 'HO', '0021021000123458', '41000.00'),
    ('TCL20011', 'Abdur Rahim', 'Site Engineer', 'MSP', '0021021000998877', '92500.00'),
    ('TCL20012', 'Jashim Uddin', 'Foreman', 'MSP', '', '38900.00'),
    ('TCL20013', 'Nasir Ahmed', 'Storekeeper', 'MSP', '0021021000998879', '33200.00'),
]


class _SampleAdvice:
    """Just enough of an advice for the renderer; never saved, never queried."""

    pk = None
    reference_no = 'TCL/TBL/SALARY/2025-26/0007'
    status = 'DRAFT'


def sample_context(company, template=None):
    """The same shape :meth:`BankAdviceContextBuilder.build` returns."""
    number_format = getattr(template, 'number_format', FORMAT_SOUTH_ASIAN) \
        or FORMAT_SOUTH_ASIAN

    rows = []
    for serial, (code, name, designation, project, account, amount) in enumerate(
            SAMPLE_ROWS, start=1):
        value = Decimal(amount)
        rows.append({
            'serial': str(serial),
            'employee_code': code,
            'employee_name': name,
            'designation': designation,
            'project_code': project,
            'account_number': account,
            'purpose': 'Salary',
            'remarks': '' if account else 'Account number missing',
            'amount': fmt_money(value, number_format),
            'amount_value': value,
        })

    total = sum((row['amount_value'] for row in rows), ZERO)
    words = amount_in_words(total, number_format=number_format)
    advice = _SampleAdvice()

    from .context import BankAdviceContextBuilder
    return {
        'advice': advice,
        'company': company,
        'template': template,
        'number_format': number_format,
        'rows': rows,
        'groups': BankAdviceContextBuilder.groups(rows),
        'total_amount': total,
        'total_display': fmt_money(total, number_format),
        'employee_count': len(rows),
        'placeholders': {
            'company_name': getattr(company, 'name', '') or 'Your Company Ltd',
            'company_short': getattr(company, 'short_name', '') or 'TCL',
            'company_address': (company.get_company_address()
                                if company and hasattr(company, 'get_company_address')
                                else ''),
            'company_account_no': '0021-0210-0012-3400',

            'bank_name': 'Trust Bank Ltd',
            'bank_short': 'TBL',
            'branch_name': 'Gulshan Corporate Branch',
            'city': 'Dhaka',
            'recipient_designation': 'The Manager',

            'location_full_name': 'Head Office, Mirpur Site Project',
            'location_short_name': 'HO, MSP',

            'reference_no': advice.reference_no,
            'advice_date': fmt_date(_sample_date()),
            'amount_figures': fmt_money(total, number_format),
            'amount_in_words': words,
            'employee_count': len(rows),
            'purpose': 'Salary',

            'month_name': 'June',
            'year': 2026,
            'period_start': '01 Jun 2026',
            'period_end': '30 Jun 2026',
            'run_name': 'Regular Payroll — June 2026',

            'md_name': 'Tanvir Ahmed',
            'md_designation': 'Managing Director',

            'today': fmt_date(_sample_date()),
        },
    }


def _sample_date():
    from datetime import date
    return date(2026, 6, 30)
