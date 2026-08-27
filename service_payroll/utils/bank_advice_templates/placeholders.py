"""
Placeholder substitution for company-authored bank advice text.

A strict regex pass over a closed key set, deliberately *not*
``django.template.Template`` — the same security story as
``application_templates.placeholders``, and for the same reason: the text is
written by a company user through the template editor and rendered on the
server. A closed key set means the only thing a template can produce is a value
this module chose to expose; there is no sandbox to get right.

Unknown placeholders render as empty rather than as literal ``{{junk}}``, and
are reported so the editor can show the author which keys it did not recognise.
"""

import re

#: Only ``{{key}}`` with a bare identifier is a placeholder. Anything else —
#: including ``{% ... %}`` — is literal text and prints as written.
PLACEHOLDER_RE = re.compile(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}')

#: ``{key: (label, group)}`` — the editor's insert menu is built from this, and
#: `resolve` refuses to substitute anything absent from it.
PLACEHOLDERS = {
    # Company
    'company_name': ('Company Name', 'Company'),
    'company_short': ('Company Short Code', 'Company'),
    'company_address': ('Company Address', 'Company'),
    'company_account_no': ('Company Account Number', 'Company'),
    # Bank
    'bank_name': ('Bank Name', 'Bank'),
    'bank_short': ('Bank Short Code', 'Bank'),
    'branch_name': ('Branch Name', 'Bank'),
    'city': ('Branch City', 'Bank'),
    'recipient_designation': ('Recipient (e.g. The Manager)', 'Bank'),
    # Where the money is going. Full name on the cover, short name in the
    # schedule's Project column — the bank files by the name on the mandate,
    # never by the three-letter internal code.
    'location_full_name': ('Location — Full Name', 'Location'),
    'location_short_name': ('Location — Short Name', 'Location'),
    # The advice
    'reference_no': ('Reference Number', 'Advice'),
    'advice_date': ('Advice Date', 'Advice'),
    'amount_figures': ('Total Amount, in figures', 'Advice'),
    'amount_in_words': ('Total Amount, in words', 'Advice'),
    'employee_count': ('Number of Employees', 'Advice'),
    'purpose': ('Purpose (Salary / Bonus / Arrears)', 'Advice'),
    # The pay period it settles
    'month_name': ('Pay Period Month', 'Period'),
    'year': ('Pay Period Year', 'Period'),
    'period_start': ('Pay Period Start', 'Period'),
    'period_end': ('Pay Period End', 'Period'),
    'run_name': ('Payroll Run Name', 'Period'),
    # Who signs it
    'md_name': ('Authorised Signatory Name', 'Signatory'),
    'md_designation': ('Authorised Signatory Designation', 'Signatory'),
    # Today, for anything dated at print rather than at generation
    'today': ("Today's Date", 'Date'),
}


def catalogue():
    """The editor's insert menu: ``[{key, label, group}]``."""
    return [{'key': key, 'label': label, 'group': group}
            for key, (label, group) in PLACEHOLDERS.items()]


def resolve(text, context):
    """
    Substitute ``{{key}}`` from ``context``.

    Returns ``(rendered_text, unknown_keys)``. A registered key with no value in
    this context renders empty and is *not* reported — that is a template using
    an optional field. An unregistered key renders empty and *is* reported,
    because it is either a typo or a placeholder somebody expected to exist.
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
