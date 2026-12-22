"""
The closed set of block types an application template may contain.

A template is authored by a company user and rendered on the server. If a block
type or a key were open-ended, every renderer would have to defend against
whatever arrived; instead the schema below is exhaustive, the serializer rejects
anything outside it on save, and the renderer can assume its input is well
formed.

Each entry is ``{key: (type, default)}``. ``type`` is one of ``str``, ``bool``,
``int``, or ``list`` — enough for what a document needs and small enough to
validate without a schema library.
"""

TEXT = 'text'

#: ``{block_type: {field: (python_type, default)}}``
BLOCK_SCHEMA = {
    # Company letterhead: logo, name, address.
    'letterhead': {
        'show_logo': (bool, True),
        'show_address': (bool, True),
        'align': (str, 'center'),
    },
    # Reference number and date line.
    'ref_date': {
        'ref_format': (str, '{{module_short}}/{{record_id}}/{{year}}'),
        'show_date': (bool, True),
    },
    'recipient': {'text': (str, 'The Managing Director')},
    'subject': {'text': (str, 'Application for {{module_name}}')},
    'salutation': {'text': (str, 'Dear Sir/Madam,')},
    # Free prose with placeholders. The bulk of the letter.
    'body': {'text': (str, '')},
    # A key/value grid of the request's own figures.
    'request_details': {'fields': (list, [])},
    # Payroll payment collection: the employee's salary breakdown for the run —
    # monthly salary down to net salary. The show_* keys are kept so saved
    # templates still validate; the two-column breakdown no longer reads them.
    'payroll_breakdown': {
        'show_allowances': (bool, True),
        'show_deductions': (bool, True),
        'show_taxes': (bool, True),
        'show_outstanding': (bool, True),
    },
    # The applicant's prior borrowing and how they repaid it.
    'loan_history': {
        'show_status': (bool, True),
        'include_closed': (bool, True),
        'limit': (int, 10),
    },
    'advance_history': {
        'show_status': (bool, True),
        'include_closed': (bool, True),
        'limit': (int, 10),
    },
    # Salary context, so an approver can judge affordability on the page.
    'salary_context': {'fields': (list, [])},
    'declaration': {'text': (str, '')},
    # One signature box per approval layer, including Pending and Rejected.
    'signatories': {'show_pending': (bool, True), 'show_comments': (bool, True)},
    'applicant_signature': {'label': (str, 'Signature of Applicant')},
    'note': {'text': (str, '')},
    'spacer': {'height': (int, 12)},
}

#: Block types that may appear at most once — two letterheads or two signature
#: strips is always an authoring mistake rather than an intent.
SINGLETON_BLOCKS = {'letterhead', 'ref_date', 'subject', 'salutation',
                    'signatories', 'applicant_signature', 'payroll_breakdown'}

#: Human label per module. The single place the module -> display-name mapping
#: lives, so the renderer and context builder never hardcode a two-way ``if``.
MODULE_LABELS = {
    'LOAN': 'Loan',
    'SALARY_ADVANCE': 'Salary Advance',
    'PAYROLL_PAYMENT_COLLECTION': 'Payroll Payment Collection',
}

#: Which history block belongs to which module. A loan template asking for
#: `advance_history` is not obviously wrong, but it is far more often a
#: copy-paste from the other module's template than a deliberate choice, so the
#: serializer rejects it and the author has to say what they meant.
MODULE_HISTORY_BLOCK = {'LOAN': 'loan_history', 'SALARY_ADVANCE': 'advance_history'}

#: Fields a `request_details` block may show, per module.
REQUEST_DETAIL_FIELDS = {
    'LOAN': [
        ('loan_type', 'Loan Type'),
        ('purpose', 'Purpose'),
        ('loan_amount', 'Loan Requested Amount'),
        ('interest_rate', 'Interest Rate'),
        ('total_installments', 'Number of Installments'),
        ('installment_amount', 'Monthly Installment'),
        ('loan_date', 'Request Date'),
        ('monthly_gross', 'Monthly Salary'),
        ('repayment_start_date', 'Recovery From'),
        ('status', 'Status'),
        ('bank_account', 'Bank A/C & Bank'),
    ],
    'SALARY_ADVANCE': [
        ('purpose', 'Purpose'),
        ('advance_amount', 'Advance Requested Amount'),
        ('recovery_installments', 'Number of Installments'),
        ('installment_amount', 'Monthly Recovery'),
        ('advance_date', 'Request Date'),
        ('recovery_start_period', 'Recovery Period'),
        ('status', 'Status'),
        ('monthly_gross', 'Monthly Salary'),
        ('bank_account', 'Bank A/C & Bank'),
    ],
    'PAYROLL_PAYMENT_COLLECTION': [
        ('payroll_run', 'Payroll Run'),
        ('pay_period', 'Pay Period'),
        ('amount', 'Net Salary to Collect'),
        ('bank_account', 'Bank A/C & Bank'),
        ('reason', 'Reason'),
        ('remarks', 'Remarks'),
        ('status', 'Status'),
    ],
}

#: The PDF arranges loan fields into five left-side rows and three right-side
#: rows. The right-side entries are the emphasized figures.
LOAN_REQUEST_DETAIL_LAYOUT = [
    'loan_date', 'repayment_start_date',
    'monthly_gross', 'loan_amount',
    'total_installments', 'installment_amount',
    'bank_account', None,
    'interest_rate', None,
]

#: The request_details fields a new template starts with, where that is not
#: simply every allowed field.
DEFAULT_REQUEST_DETAIL_FIELDS = {
    'LOAN': [key for key in LOAN_REQUEST_DETAIL_LAYOUT if key],
    'SALARY_ADVANCE': ['advance_date', 'recovery_start_period',
                       'monthly_gross', 'advance_amount',
                       'bank_account'],
}

#: request_details fields printed in bold, label and figure both.
EMPHASISED_REQUEST_DETAIL_FIELDS = {
    'LOAN': {'repayment_start_date', 'loan_amount', 'installment_amount'},
    'SALARY_ADVANCE': {'recovery_start_period', 'advance_amount'},
}

#: Fields a `salary_context` block may show. Shared by both modules.
SALARY_CONTEXT_FIELDS = [
    ('monthly_gross', 'Monthly Salary'),
    ('bank_account', 'Bank A/C & Bank'),
    ('existing_deduction', 'Existing Loan/Advance Deduction'),
    ('this_installment', 'This Request\'s Installment'),
    ('total_deduction', 'Total Monthly Deduction'),
    ('net_after_deduction', 'Net After Deduction'),
    ('installment_pct', 'Deduction as % of Salary'),
]


def _payroll_collection_default_blocks(module_name):
    """Starting template for a payroll payment collection application.

    No installment / recovery / prior-borrowing concepts here — the request is a
    one-off "pay me the net salary you already owe me for this run", so the letter
    leans on the salary breakdown block instead of a repayment schedule.
    """
    body_text = (
        'I, {{employee_name}} ({{employee_id}}), working as {{designation}} in the '
        '{{department}} department, request the collection of my net salary of '
        '**{{amount}}** for **{{payroll_run}}**. '
        'Bank A/C & Bank: {{bank_details}}\n\n'
        'Reason: {{reason}}\n\n'
        'I confirm the amount above matches my approved payroll record for this run.'
    )
    return [
        {'type': 'letterhead', 'show_logo': True, 'show_address': True, 'align': 'center'},
        {'type': 'ref_date', 'ref_format': '{{module_short}}/{{record_id}}/{{year}}',
         'show_date': True},
        {'type': 'recipient', 'text': 'The Managing Director\n{{company_name}}'},
        {'type': 'subject', 'text': (
            f'Application for {module_name} - {{{{pay_period_month}}}} {{{{pay_period_year}}}}')},
        {'type': 'salutation', 'text': 'Dear Sir/Madam,'},
        {'type': 'body', 'text': body_text},
        # No request_details block: the body already names the amount, period
        # and bank account, and the Salary Breakdown carries the figures.
        {'type': 'payroll_breakdown', 'show_allowances': True, 'show_deductions': True,
         'show_taxes': True, 'show_outstanding': True},
        {'type': 'declaration', 'text': (
            'I declare that the information given above is true and complete, and '
            'that I have not already collected this payment.')},
        {'type': 'applicant_signature', 'label': 'Signature of Applicant'},
        {'type': 'signatories', 'show_pending': True, 'show_comments': True},
    ]


def default_blocks(module):
    """A sensible starting template, so a company is never handed a blank page."""
    module_name = MODULE_LABELS[module]
    if module == 'PAYROLL_PAYMENT_COLLECTION':
        return _payroll_collection_default_blocks(module_name)
    body_text = (
        'I, {{employee_name}} ({{employee_id}}), working as {{designation}} in the '
        '{{department}} department, respectfully request a loan of {{amount}} for '
        'the month of {{recovery_month}} {{recovery_year}}.\n\n'
        '**Reason:** {{reason}}\n\n'
        'I agree to the recovery of {{installment_amount}} per pay period over '
        '{{installments}} installments, deducted from my salary.'
        if module == 'LOAN' else
        'I, {{employee_name}} ({{employee_id}}), working as {{designation}} in the '
        '{{department}} department ({{working_location}}), '
        'respectfully request a ==salary advance of taka '
        '**{{amount}}** for the month of **{{advance_month}} {{advance_year}}**==.\n\n'
        '**Reason:** =={{reason}}==\n\n'
        'I agree to the recovery of {{installment_amount}} per pay period over '
        '{{recovery_start}}, deducted from my salary.'
    )
    request_fields = DEFAULT_REQUEST_DETAIL_FIELDS.get(
        module, [key for key, _ in REQUEST_DETAIL_FIELDS[module]])
    return [
        {'type': 'letterhead', 'show_logo': True, 'show_address': True, 'align': 'center'},
        {'type': 'ref_date', 'ref_format': '{{module_short}}/{{record_id}}/{{year}}',
         'show_date': True},
        {'type': 'recipient', 'text': 'The Managing Director\n{{company_name}}'},
        {'type': 'subject', 'text': (
            'Application for Salary Advance for {{advance_month}} - {{advance_year}}'
            if module == 'SALARY_ADVANCE' else f'Application for {module_name}')},
        {'type': 'salutation', 'text': 'Dear Sir/Madam,'},
        {'type': 'body', 'text': body_text},
        # The salary_context and history blocks are left out: the monthly
        # salary and bank account the letter needs ride in the request grid,
        # and the rest made the letter longer than the request warranted.
        {'type': 'request_details', 'fields': request_fields},
        {'type': 'declaration', 'text': (
            'I declare that the information given above is true and complete, and I '
            'authorise the company to recover the amount from my salary as scheduled.')},
        {'type': 'applicant_signature', 'label': 'Signature of Applicant'},
        {'type': 'signatories', 'show_pending': True, 'show_comments': True},
    ]


def normalise_block(block):
    """Fill a block's missing keys from the schema defaults.

    Called after validation, so ``block['type']`` is known good. The renderer
    then never has to write ``block.get(key, fallback)`` and cannot silently
    disagree with the editor about what a default is.
    """
    schema = BLOCK_SCHEMA[block['type']]
    normalised = {'type': block['type']}
    for key, (_, default) in schema.items():
        normalised[key] = block.get(key, default)
    return normalised
