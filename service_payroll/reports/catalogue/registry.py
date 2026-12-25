"""
The loan and salary-advance report catalogue — one declaration per report.

The frontend hub is driven entirely by this registry: it renders the group nav,
the report cards and each report's filter panel from what it finds here, so
adding a report is a backend-only change plus its report folder.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report.

The groups follow the questions a payroll manager actually asks, in the order
they ask them — *what do we hold*, *what is coming back*, *what needs chasing*,
*what about this one person* — rather than mirroring the database tables.
"""

GROUPS = [
    {'key': 'position', 'label': 'Position & Exposure',
     'description': 'What is lent out, to whom, and how much of it is still outstanding.',
     'icon': 'solar:wallet-money-broken'},
    {'key': 'recovery', 'label': 'Recovery & Cash Flow',
     'description': 'What payroll has deducted, and what is committed to come back in each period ahead.',
     'icon': 'solar:banknote-2-broken'},
    {'key': 'control', 'label': 'Control & Exception',
     'description': 'Who is behind on repayment, and which applications are stuck awaiting approval.',
     'icon': 'solar:shield-warning-broken'},
    {'key': 'individual', 'label': 'Individual Records',
     'description': 'A single employee or a single agreement, end to end.',
     'icon': 'solar:user-id-broken'},

    # Payroll's own groups. The vocabulary is shared with loans and advances — a group
    # with no reports in a module is dropped, so the two sets coexist in one list.
    {'key': 'payroll_run', 'label': 'Payroll Run',
     'description': 'What one payroll run paid, component by component and person by person.',
     'icon': 'solar:document-text-broken'},
    {'key': 'payroll_period', 'label': 'Pay Period',
     'description': 'Every run in a period, consolidated — and how it compares with another.',
     'icon': 'solar:calendar-mark-broken'},
    {'key': 'payroll_money', 'label': 'Deductions, Tax & Disbursement',
     'description': 'What came out of payroll, what was withheld, and what has actually been paid.',
     'icon': 'solar:banknote-2-broken'},
    {'key': 'payroll_individual', 'label': 'Individual Records',
     'description': 'One employee\'s payroll, period after period.',
     'icon': 'solar:user-id-broken'},
]

#: Reusable filter descriptors. ``source`` names a key in the catalogue utils
#: payload, which is what the hub populates a ``select`` from.
FILTER_DEFINITIONS = {
    'department': {'key': 'department', 'label': 'Department', 'type': 'select',
                   'source': 'departments', 'placeholder': 'All departments'},
    'designation': {'key': 'designation', 'label': 'Designation', 'type': 'select',
                    'source': 'designations', 'placeholder': 'All designations'},
    'loan_type_id': {'key': 'loan_type_id', 'label': 'Loan Type', 'type': 'select',
                     'source': 'loan_types', 'placeholder': 'All loan types'},
    'loan_status': {'key': 'status', 'label': 'Status', 'type': 'select',
                    'source': 'loan_statuses', 'placeholder': 'All statuses'},
    'advance_status': {'key': 'status', 'label': 'Status', 'type': 'select',
                       'source': 'advance_statuses', 'placeholder': 'All statuses'},
    'purpose': {'key': 'purpose', 'label': 'Purpose', 'type': 'select',
                'source': 'purposes', 'placeholder': 'All purposes'},
    'pay_period_id': {'key': 'pay_period_id', 'label': 'Pay Period', 'type': 'select',
                      'source': 'pay_periods', 'placeholder': 'Select a pay period…',
                      'required': True},
    'employee_id': {'key': 'employee_id', 'label': 'Employee', 'type': 'select',
                    'source': 'employees', 'placeholder': 'Select an employee…',
                    'required': True},
    'loan_id': {'key': 'loan_id', 'label': 'Loan', 'type': 'select', 'source': 'loans',
                'placeholder': 'Select a loan…', 'required': True},
    'advance_id': {'key': 'advance_id', 'label': 'Advance', 'type': 'select',
                   'source': 'advances', 'placeholder': 'Select an advance…',
                   'required': True},
    'ageing_bucket': {'key': 'ageing_bucket', 'label': 'Ageing', 'type': 'select',
                      'source': 'ageing_buckets', 'placeholder': 'All ageing buckets'},
    'periods_ahead': {'key': 'periods_ahead', 'label': 'Periods Ahead', 'type': 'select',
                      'source': 'periods_ahead', 'placeholder': 'Next 6 periods',
                      'default': '6'},
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},
    'search': {'key': 'search', 'label': 'Employee Search', 'type': 'text',
               'placeholder': 'Name or employee ID'},
    'include_settled': {'key': 'include_settled', 'label': 'Include settled records',
                        'type': 'boolean', 'default': False},
    'include_skipped': {'key': 'include_skipped',
                        'label': 'Count payroll-skipped periods as arrears',
                        'type': 'boolean', 'default': False},
    'only_over_threshold': {'key': 'only_over_threshold',
                            'label': 'Only records over the affordability threshold',
                            'type': 'boolean', 'default': False},

    # Payroll. A run and a period are different scopes on purpose: a period may hold
    # several runs, so a figure that belongs to one run must not be reported as the
    # period's.
    'payroll_run_id': {'key': 'payroll_run_id', 'label': 'Payroll Run', 'type': 'select',
                       'source': 'payroll_runs', 'placeholder': 'Select a payroll run…',
                       'required': True},
    'payroll_run_optional': {'key': 'payroll_run_id', 'label': 'Payroll Run',
                             'type': 'select', 'source': 'payroll_runs',
                             'placeholder': 'All runs in the pay period'},
    'compare_run_id': {'key': 'compare_run_id', 'label': 'Compare With', 'type': 'select',
                       'source': 'payroll_runs',
                       'placeholder': 'Select the run to compare against…',
                       'required': True},
    'payment_status': {'key': 'payment_status', 'label': 'Payment Status',
                       'type': 'select', 'source': 'payment_statuses',
                       'placeholder': 'Paid and unpaid'},
    'advice_status': {'key': 'status', 'label': 'Advice Status', 'type': 'select',
                      'source': 'advice_statuses', 'placeholder': 'All statuses'},
    'emergency_status': {'key': 'status', 'label': 'Status', 'type': 'select',
                         'source': 'emergency_statuses', 'placeholder': 'All statuses'},
    'emergency_route': {'key': 'route', 'label': 'Route', 'type': 'select',
                        'source': 'emergency_routes', 'placeholder': 'All routes'},
    'date_basis': {'key': 'date_basis', 'label': 'Dates Are', 'type': 'select',
                   'source': 'emergency_date_bases', 'placeholder': 'When recorded',
                   'default': 'created'},
    'employee_optional': {'key': 'employee_id', 'label': 'Employee', 'type': 'select',
                          'source': 'employees', 'placeholder': 'All employees'},
    'pay_period_optional': {'key': 'pay_period_id', 'label': 'Pay Period',
                            'type': 'select', 'source': 'pay_periods',
                            'placeholder': 'All pay periods'},
}

PERIOD = ['date_from', 'date_to']

#: The scoping filters nearly every list-style report shares.
_WORKFORCE = ['department', 'designation', 'search']

LOAN_REPORTS = [
    {
        'slug': 'loan-register',
        'group': 'position',
        'title': 'Loan Register',
        'subtitle': 'Portfolio',
        'description': ('Every loan on the book with principal, recovered, outstanding and '
                        'status, broken down by status, loan type, purpose and department.'),
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': ['loan_type_id', 'loan_status', 'purpose'] + _WORKFORCE
                   + PERIOD + ['include_settled'],
    },
    {
        'slug': 'loan-exposure',
        'group': 'position',
        'title': 'Exposure & Affordability',
        'subtitle': 'Risk',
        'description': ('Installment as a share of monthly salary and outstanding as a salary '
                        'multiple, per employee, with over-threshold flags rolled up by '
                        'department, designation and loan type.'),
        'icon': 'solar:chart-square-broken',
        'orientation': 'landscape',
        'filters': ['loan_type_id'] + _WORKFORCE + ['only_over_threshold'],
    },
    {
        'slug': 'loan-pay-period',
        'group': 'recovery',
        'title': 'Pay Period Deduction Sheet',
        'subtitle': 'Payroll',
        'description': ('What payroll deducted (or is due to deduct) for one pay period, '
                        'per employee, including the loans deliberately skipped on that run '
                        'and why the sheet is short.'),
        'icon': 'solar:calendar-mark-broken',
        'orientation': 'landscape',
        'filters': ['pay_period_id'] + _WORKFORCE,
    },
    {
        'slug': 'loan-recovery-schedule',
        'group': 'recovery',
        'title': 'Forward Recovery Schedule',
        'subtitle': 'Cash Flow',
        'description': ('Committed recovery for each pay period ahead, banded by period with '
                        'a subtotal per band — what the loan book will return, and when.'),
        'icon': 'solar:calendar-broken',
        'orientation': 'landscape',
        'filters': ['periods_ahead', 'loan_type_id'] + _WORKFORCE,
    },
    {
        'slug': 'loan-arrears',
        'group': 'control',
        'title': 'Arrears & Defaulters',
        'subtitle': 'Exception',
        'description': ('Expected-to-date against actually recovered, with the shortfall aged '
                        'in pay periods and payroll-skipped periods separated from genuine '
                        'arrears.'),
        'icon': 'solar:danger-triangle-broken',
        'orientation': 'landscape',
        'filters': ['ageing_bucket', 'loan_type_id'] + _WORKFORCE
                   + ['as_of_date', 'include_skipped'],
    },
    {
        'slug': 'loan-approval-pipeline',
        'group': 'control',
        'title': 'Approval Pipeline',
        'subtitle': 'Workflow',
        'description': ('Loan applications awaiting approval: which signatory layer each one '
                        'sits at, who owns that layer, and how long it has been waiting.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': ['loan_type_id'] + _WORKFORCE + PERIOD,
    },
    {
        'slug': 'loan-statement',
        'group': 'individual',
        'title': 'Loan Statement',
        'subtitle': 'Agreement',
        'description': ('One loan end to end: terms, the repayment ledger to date and the '
                        'expected schedule for what remains.'),
        'icon': 'solar:document-text-broken',
        'orientation': 'portrait',
        'filters': ['loan_id'],
    },
    {
        'slug': 'loan-employee-history',
        'group': 'individual',
        'title': 'Employee Loan History',
        'subtitle': 'Borrower',
        'description': ('Every loan one employee has ever held, with repayment conduct and '
                        'current total exposure.'),
        'icon': 'solar:user-hand-up-broken',
        'orientation': 'portrait',
        'filters': ['employee_id', 'include_settled'],
    },
]

ADVANCE_REPORTS = [
    {
        'slug': 'emergency-payout-register',
        'group': 'control',
        'title': 'Emergency Payout Register',
        'subtitle': 'Emergency',
        'description': ('Every emergency advance and early payout: amount against the predicted '
                        'maximum, the route it took, what has been paid out and recovered, by '
                        'status, route and pay period.'),
        'icon': 'solar:siren-rounded-broken',
        'orientation': 'landscape',
        'filters': ['emergency_status', 'emergency_route', 'pay_period_optional',
                    'employee_optional'] + _WORKFORCE + ['date_basis'] + PERIOD,
    },
    {
        'slug': 'advance-register',
        'group': 'position',
        'title': 'Advance Register',
        'subtitle': 'Portfolio',
        'description': ('Every salary advance with amount, recovered, outstanding and status, '
                        'broken down by status, purpose and department.'),
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': ['advance_status', 'purpose'] + _WORKFORCE + PERIOD + ['include_settled'],
    },
    {
        'slug': 'advance-exposure',
        'group': 'position',
        'title': 'Exposure & Affordability',
        'subtitle': 'Risk',
        'description': ('Recovery installment as a share of monthly salary and outstanding as '
                        'a salary multiple, per employee, with over-threshold flags.'),
        'icon': 'solar:chart-square-broken',
        'orientation': 'landscape',
        'filters': _WORKFORCE + ['only_over_threshold'],
    },
    {
        'slug': 'advance-pay-period',
        'group': 'recovery',
        'title': 'Pay Period Recovery Sheet',
        'subtitle': 'Payroll',
        'description': 'What payroll recovered (or is due to recover) for one pay period, per employee.',
        'icon': 'solar:calendar-mark-broken',
        'orientation': 'landscape',
        'filters': ['pay_period_id'] + _WORKFORCE,
    },
    {
        'slug': 'advance-recovery-schedule',
        'group': 'recovery',
        'title': 'Forward Recovery Schedule',
        'subtitle': 'Cash Flow',
        'description': ('Committed recovery for each pay period ahead, banded by period with '
                        'a subtotal per band.'),
        'icon': 'solar:calendar-broken',
        'orientation': 'landscape',
        'filters': ['periods_ahead'] + _WORKFORCE,
    },
    {
        'slug': 'advance-arrears',
        'group': 'control',
        'title': 'Arrears & Defaulters',
        'subtitle': 'Exception',
        'description': ('Expected-to-date against actually recovered, with the shortfall aged '
                        'in pay periods.'),
        'icon': 'solar:danger-triangle-broken',
        'orientation': 'landscape',
        'filters': ['ageing_bucket'] + _WORKFORCE + ['as_of_date'],
    },
    {
        'slug': 'advance-approval-pipeline',
        'group': 'control',
        'title': 'Approval Pipeline',
        'subtitle': 'Workflow',
        'description': ('Advance applications awaiting approval: which signatory layer each '
                        'sits at and how long it has been waiting.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': _WORKFORCE + PERIOD,
    },
    {
        'slug': 'advance-statement',
        'group': 'individual',
        'title': 'Advance Statement',
        'subtitle': 'Agreement',
        'description': ('One advance end to end: terms, the recovery ledger to date and the '
                        'expected schedule for what remains.'),
        'icon': 'solar:document-text-broken',
        'orientation': 'portrait',
        'filters': ['advance_id'],
    },
    {
        'slug': 'advance-employee-history',
        'group': 'individual',
        'title': 'Employee Advance History',
        'subtitle': 'Borrower',
        'description': ('Every salary advance one employee has taken, with recovery conduct '
                        'and current outstanding.'),
        'icon': 'solar:user-hand-up-broken',
        'orientation': 'portrait',
        'filters': ['employee_id', 'include_settled'],
    },
]

PAYROLL_REPORTS = [
    {
        'slug': 'payroll-register',
        'group': 'payroll_run',
        'title': 'Payroll Register',
        'subtitle': 'Run',
        'description': ('Every employee in one run with earnings, each deduction as its own '
                        'column, and net pay — the definitive record of what the run paid.'),
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': ['payroll_run_id'] + _WORKFORCE,
    },
    {
        'slug': 'payroll-location-summary',
        'group': 'payroll_run',
        'title': 'Location Breakdown',
        'subtitle': 'Sites',
        'description': ('Payroll totalled per location with each location\'s departments '
                        'nested underneath and subtotalled.'),
        'icon': 'solar:map-point-broken',
        'orientation': 'landscape',
        'filters': ['payroll_run_optional', 'pay_period_id'] + _WORKFORCE,
    },
    {
        'slug': 'payroll-pay-period',
        'group': 'payroll_period',
        'title': 'Pay Period Summary',
        'subtitle': 'Consolidated',
        'description': ('Every payroll run in one pay period, consolidated, with deductions '
                        'by family and net pay by location.'),
        'icon': 'solar:calendar-mark-broken',
        'orientation': 'landscape',
        'filters': ['pay_period_id'] + _WORKFORCE,
    },
    {
        'slug': 'payroll-comparison',
        'group': 'payroll_period',
        'title': 'Payroll Comparison',
        'subtitle': 'Movement',
        'description': ('One run against another: movement per component, and the joiners, '
                        'leavers and pay changes that account for it.'),
        'icon': 'solar:transfer-horizontal-broken',
        'orientation': 'landscape',
        'filters': ['payroll_run_id', 'compare_run_id'] + _WORKFORCE,
    },
    {
        'slug': 'payroll-deduction-summary',
        'group': 'payroll_money',
        'title': 'Deduction Summary',
        'subtitle': 'Deductions',
        'description': ('What came out of payroll, by family and by description, in the '
                        'order the deductions are actually applied.'),
        'icon': 'solar:minus-square-broken',
        'orientation': 'landscape',
        'filters': ['payroll_run_optional', 'pay_period_id'] + _WORKFORCE,
    },
    {
        'slug': 'payroll-tax-summary',
        'group': 'payroll_money',
        'title': 'Tax Summary',
        'subtitle': 'Withholding',
        'description': ('Tax withheld per employee with the effective rate against total '
                        'income, rolled up by component and department.'),
        'icon': 'solar:bill-list-broken',
        'orientation': 'landscape',
        'filters': ['payroll_run_optional', 'pay_period_id'] + _WORKFORCE,
    },
    {
        'slug': 'payroll-disbursement',
        'group': 'payroll_money',
        'title': 'Disbursement Report',
        'subtitle': 'Payments',
        'description': ('Who has been paid and who has not, by location and by payment '
                        'method — the outstanding batch, between disbursements.'),
        'icon': 'solar:dollar-minimalistic-broken',
        'orientation': 'landscape',
        'filters': ['payroll_run_optional', 'pay_period_id', 'payment_status'] + _WORKFORCE,
    },
    {
        'slug': 'bank-advice-register',
        'group': 'payroll_money',
        'title': 'Bank Advice Register',
        'subtitle': 'Instructions',
        'description': ('Every salary instruction given to a bank, by bank and by status — '
                        'and which of them the bank is still waiting to be paid against.'),
        'icon': 'solar:letter-broken',
        'orientation': 'landscape',
        # No workforce filters: the register is one row per *letter*, not per
        # employee, so filtering by department would silently drop whole advices
        # rather than narrowing them.
        'filters': ['advice_status', 'pay_period_optional'] + PERIOD,
    },
    {
        'slug': 'payroll-employee-history',
        'group': 'payroll_individual',
        'title': 'Employee Payroll History',
        'subtitle': 'Employee',
        'description': ('Every pay period one employee was paid in: earnings, deductions, net '
                        'pay, and what has been paid and is still due.'),
        'icon': 'solar:user-id-broken',
        'orientation': 'landscape',
        'filters': ['employee_id'] + PERIOD,
    },
]

MODULES = {
    'loan': LOAN_REPORTS,
    'advance': ADVANCE_REPORTS,
    'payroll': PAYROLL_REPORTS,
}


def catalogue(module='loan'):
    """Groups with that module's reports attached, ready for the hub to render.

    Groups with no reports are dropped rather than rendered empty — the two
    modules share the group vocabulary but need not both fill every group.
    """
    reports = MODULES.get(module, [])
    by_group = {}
    for report in reports:
        by_group.setdefault(report['group'], []).append({
            **report,
            'filters': [FILTER_DEFINITIONS[name] for name in report['filters']
                        if name in FILTER_DEFINITIONS],
        })
    return [{**group, 'reports': by_group[group['key']]}
            for group in GROUPS if by_group.get(group['key'])]


def report_slugs(module='loan'):
    return [report['slug'] for report in MODULES.get(module, [])]
