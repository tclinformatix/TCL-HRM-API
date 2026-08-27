"""
The closed set of block types a bank advice template may contain.

Same contract as ``application_templates.blocks``: the schema below is
exhaustive, the serializer rejects anything outside it on save, and the renderer
can therefore assume well-formed input rather than defending against whatever a
company user typed into the editor.

There is deliberately **no letterhead block**. An advice is printed on the
company's own letterhead paper and walked into the branch, so drawing one would
print a second letterhead over the pre-printed stationery. The company header
band is available if a company genuinely wants it, but it is a whole-document
switch (``BankAdviceTemplate.show_letterhead``, off by default) rather than a
block an author can add by accident.

Each entry is ``{key: (type, default)}``, with ``type`` one of ``str``, ``bool``,
``int`` or ``list``.
"""

#: Columns the schedule may show, in the order the picker offers them. The keys
#: are `BankAdviceLine` fields, so adding a column here means adding it there.
SCHEDULE_COLUMNS = [
    # 'S/L' rather than 'SL': `DocumentPDFExportUtil._column_align` recognises the
    # house spelling and centres the column. 'SL' would left-align like prose.
    ('serial', 'S/L'),
    ('employee_code', 'Employee ID'),
    ('employee_name', 'Name of the Employee'),
    ('designation', 'Designation'),
    ('project_code', 'Project'),
    ('account_number', 'A/C Number'),
    ('purpose', 'Purpose'),
    ('remarks', 'Remarks'),
    ('amount', 'Amount (Tk.)'),
]

#: Relative widths per column, used when the author's chosen set is rendered.
#: Sized off the widest value each column must hold rather than split evenly —
#: an even split wraps account numbers and leaves the name column half empty.
COLUMN_WEIGHTS = {
    'serial': 22,
    'employee_code': 58,
    'employee_name': 140,
    'designation': 92,
    'project_code': 48,
    'account_number': 96,
    'purpose': 60,
    'remarks': 80,
    'amount': 70,
}

#: Columns holding money — right-aligned, and the ones the totals row sums.
NUMERIC_COLUMNS = ('amount',)

#: ``{block_type: {field: (python_type, default)}}``
BLOCK_SCHEMA = {
    # Reference number and date, one on each side of the page.
    'ref_date': {
        'show_ref': (bool, True),
        'ref_label': (str, 'Ref'),
        'show_date': (bool, True),
        'date_label': (str, 'Date'),
    },
    # Who the letter is addressed to — the branch manager, by name of office.
    'recipient': {'text': (str, '')},
    'subject': {'text': (str, ''), 'underline': (bool, True)},
    'salutation': {'text': (str, 'Dear Sir,')},
    # The instruction itself: debit this account, credit the attached schedule.
    'body': {'text': (str, '')},
    # The schedule of employees. At most one — two schedules on one letter is
    # always an authoring mistake.
    'schedule_table': {
        'columns': (list, ['serial', 'employee_code', 'employee_name',
                           'designation', 'project_code', 'account_number', 'amount']),
        'heading': (str, 'Schedule of Salary Disbursement'),
        # Break the schedule into a sub-table per location, each with its own
        # subtotal. What a company wants when one advice covers several sites.
        'group_by_location': (bool, False),
        'show_totals': (bool, True),
    },
    'totals': {'label': (str, 'Total'), 'show_employee_count': (bool, True)},
    'amount_in_words': {'label': (str, 'In words')},
    # Closing, the company line, and a signature rule for the authorised person.
    'signatory_block': {
        'closing': (str, 'Thanking you,'),
        'company_line': (str, 'Yours faithfully,\nFor {{company_name}}'),
        'name': (str, '{{md_name}}'),
        'designation': (str, '{{md_designation}}'),
        'show_rule': (bool, True),
    },
    'enclosure': {'text': (str, '')},
    'note': {'text': (str, '')},
    'spacer': {'height': (int, 12)},
}

#: Block types that may appear at most once.
SINGLETON_BLOCKS = {'ref_date', 'subject', 'salutation', 'schedule_table',
                    'totals', 'amount_in_words', 'signatory_block'}

DEFAULT_BODY = (
    'We would request you to kindly debit our Account No. {{company_account_no}} '
    'maintained with your branch for {{amount_figures}} '
    '({{amount_in_words}}) and credit the respective accounts of our '
    '{{employee_count}} employees of {{location_full_name}} as per the schedule '
    'furnished below, being their salary for the month of {{month_name}} {{year}}.')

DEFAULT_RECIPIENT = ('{{recipient_designation}}\n{{bank_name}}\n'
                     '{{branch_name}}\n{{city}}')

DEFAULT_SUBJECT = ('Disbursement of Salary for the month of '
                   '{{month_name}} {{year}}')


def default_blocks():
    """The reference letter as supplied, so a company is never handed a blank page."""
    return [
        {'type': 'ref_date', 'show_ref': True, 'ref_label': 'Ref',
         'show_date': True, 'date_label': 'Date'},
        {'type': 'recipient', 'text': DEFAULT_RECIPIENT},
        {'type': 'subject', 'text': DEFAULT_SUBJECT, 'underline': True},
        {'type': 'salutation', 'text': 'Dear Sir,'},
        {'type': 'body', 'text': DEFAULT_BODY},
        {'type': 'schedule_table',
         'columns': ['serial', 'employee_code', 'employee_name', 'designation',
                     'project_code', 'account_number', 'amount'],
         'heading': 'Schedule of Salary Disbursement',
         'group_by_location': False, 'show_totals': True},
        {'type': 'amount_in_words', 'label': 'In words'},
        {'type': 'signatory_block', 'closing': 'Thanking you,',
         'company_line': 'Yours faithfully,\nFor {{company_name}}',
         'name': '{{md_name}}', 'designation': '{{md_designation}}',
         'show_rule': True},
        {'type': 'enclosure',
         'text': 'Enclosure: Salary schedule of {{employee_count}} employees.'},
    ]


def normalise_block(block):
    """Fill a block's missing keys from the schema defaults.

    Called after validation, so ``block['type']`` is known good. The renderer
    then never writes ``block.get(key, fallback)`` and cannot silently disagree
    with the editor about what a default is.
    """
    schema = BLOCK_SCHEMA[block['type']]
    normalised = {'type': block['type']}
    for key, (_, default) in schema.items():
        value = block.get(key, default)
        # Lists and dicts in the schema are shared module-level objects; hand
        # each block its own copy so a renderer that sorts one cannot reorder
        # every other template's default.
        normalised[key] = list(value) if isinstance(default, list) else value
    return normalised
