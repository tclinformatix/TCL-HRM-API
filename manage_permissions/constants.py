"""
Action label lookup.

These used to live on `Action.name` as `choices`, which meant every new verb
needed a code edit *and* a migration — 26 of this app's migrations were named
`NNNN_alter_action_name`. Actions are now created from the decorator registry
(`manage.py sync_permissions`), so this is only a source of nice display names
for the verbs we already know about. Unknown verbs get a humanised fallback.
"""

ACTION_LABELS = {
    'assign': 'Assign',
    'view': 'View',
    'pending_request': 'Pending Request',
    'create': 'Create',
    'calculate': 'Calculate',
    'update': 'Update',
    'delete': 'Delete',
    'export': 'Export',
    'import': 'Import',
    'approve': 'Approve',
    'finalize': 'Finalize',
    'mark-as-pay': 'Mark As Pay',
    'disburse': 'Disburse',
    'hold': 'Hold Salary',
    'release-hold': 'Release Salary Hold',
    'receive': 'Record Payment Received',
    'void': 'Void Payment',
    'reject': 'Reject',
    'analysis': 'Analysis',
    'generate': 'Generate',
    'preview': 'Preview',
    'reverse': 'Reverse',
    'return-item': 'Return Item',
    'excel_export': 'Excel Export',
    'bulk_upload': 'Bulk Upload',
    'override': 'Override',
    'export-system-generated': 'Export System Generated',
    'view_salary_appraisals': 'View Salary Appraisals',
    'view_salary_requests': 'View Salary Requests',
    'lock_unlock_attendance': 'Lock Unlock Attendance',
    'create_hrm_user': 'Create HRM User',
    'location-permission': 'Location Permission',
    'audit-view': 'Audit View',
    'account_code_edit': 'Account Code Edit',
    'audit-view-model': 'Audit View Model',
    'submit': 'Submit',
    'resubmit': 'Resubmit',
    'remove': 'Remove',
    'cancel': 'Cancel',
    'publish': 'Publish',
    're-draft': 'Re-Draft',
    'revise': 'Revise',
    'freeze': 'Freeze',
    'baseline': 'Baseline',
    'sync-actuals': 'Sync Actuals',
    'simulate': 'Simulate',
    # AP/AR money movement. Posting to the GL and releasing funds are distinct,
    # high-consequence capabilities and are kept separately grantable rather than
    # folded under 'approve'.
    'post': 'Post',
    'release': 'Release',
    'allocate': 'Allocate',
    # Whole-catalogue access changes. Kept apart from create/update so the
    # ability to hand out (or strip) everything at once is granted deliberately.
    'grant-all': 'Grant All',
    'revoke-all': 'Revoke All',
}

# The verbs the UI offers as a one-click preset when granting a whole module.
STANDARD_ACTION_SET = ('view', 'create', 'update', 'delete')

# Column order for the permission matrix, most-reached-for first.
#
# Alphabetical ordering pushed `view` and `update` behind `account_code_edit`,
# `allocate` and `analysis`, so the four verbs that account for ~60% of all
# permission rows sat off to the right of a very wide grid.
#
# Ordered by what an admin actually toggles, not by raw frequency: `audit-view`
# and `audit-view-model` are the 5th and 6th most common actions but are
# generated alongside their feature and rarely changed by hand, so they are
# pushed to the end rather than given prime columns.
ACTION_PRIORITY = (
    # everyday CRUD
    'view', 'create', 'update', 'delete',
    # workflow transitions
    'approve', 'reject', 'submit', 'resubmit', 'cancel',
    # getting data in and out
    'export', 'excel_export', 'import',
)

# Rendered last, after the alphabetical tail.
ACTION_DEPRIORITISED = ('audit-view', 'audit-view-model')


def action_sort_key(name):
    """
    Sort key implementing ACTION_PRIORITY, then alphabetical, then the
    de-prioritised tail.

    Actions are created dynamically from decorators, so an unknown verb must
    sort sensibly rather than raise or vanish — it lands in the alphabetical
    middle band.
    """
    if name in ACTION_PRIORITY:
        return (0, ACTION_PRIORITY.index(name), '')
    if name in ACTION_DEPRIORITISED:
        return (2, ACTION_DEPRIORITISED.index(name), '')
    return (1, 0, str(name))

# Actions whose consequences are irreversible or financial. The cross-service
# cache must never satisfy these from a stale fallback entry.
HIGH_CONSEQUENCE_ACTIONS = frozenset({
    'delete', 'approve', 'reject', 'post', 'release', 'reverse',
    'finalize', 'mark-as-pay', 'freeze', 'baseline', 'override',
    # Stopping or restarting someone's salary is financial, and must never be
    # satisfied from a stale cache entry.
    'hold', 'release-hold',
})


# Phrases a caller must type back before a bulk change may target everyone.
# Checked server-side: a UI-only guard is one crafted request away from wiping
# every employee's access.
BULK_CONFIRMATION_PHRASES = {
    'GRANT_ALL': 'GRANT ALL',
    'REVOKE_ALL': 'REVOKE ALL',
}

# The role every employee holds by default. It already existed as an ordinary
# role that 459 of 501 users happened to hold; `seed_default_permissions` marks
# it a system role and new employees receive it on creation.
DEFAULT_EMPLOYEE_ROLE = 'General Employee'

# What an employee can do on day one: their own workspace, attendance, leave,
# loans, advances and requests — never anything that lists other people.
#
# Deliberately absent: `employees:view` and `employee-hierarchy:view` (org-wide
# data), and create/update/delete on `employee-investment` (view only).
DEFAULT_PERMISSION_SET = {
    # Workspace, own dashboard and payslip download all ride on analytics:view.
    'analytics': ('view',),
    'dashboards': ('view',),
    'my-attendance-report': ('view', 'export'),
    # Leave: apply, history, balance, cancel.
    'my-leave-requests': ('view', 'create', 'update', 'cancel', 'export'),
    'leave-management': ('view',),
    'leave-policy': ('view',),
    # Loans and advances.
    'my-loans': ('view', 'create', 'update', 'submit', 'delete'),
    'my-advances': ('view', 'create', 'update', 'submit', 'delete'),
    'loan': ('view',),
    'loan-types': ('view',),
    'loan-calculator': ('view', 'calculate'),
    # Attendance and holidays.
    'attendance': ('view',),
    'attendance-regularization-request': ('view', 'create', 'update', 'delete', 'submit'),
    'holiday': ('view',),
    'workshifts': ('view',),
    # Own payslips and payroll history.
    'my-payroll': ('view', 'export'),
    # Early payouts and HR self-requests.
    'my-payroll-payment-collection': ('view', 'create', 'update', 'delete', 'submit', 'export'),
    'employee-resignation': ('view', 'create', 'update', 'delete'),
    'employee-investment': ('view',),
    'employee-investment-request': ('view', 'create', 'update', 'cancel', 'submit'),
    'employee-working-location-transfer-request': ('view', 'create', 'update', 'cancel', 'submit'),
    # ERP asset requests.
    'my-asset-requests': ('view', 'create', 'update', 'delete', 'submit', 'resubmit'),
    'my-asset-return-requests': ('view', 'create', 'update', 'delete'),
    # Legacy self-service routes still in use.
    'employee-leave': ('view', 'create', 'update', 'delete'),
    'employee-loan-request': ('view', 'create', 'update', 'delete', 'submit'),
    'employee-salary-advance-request': ('view', 'create', 'update', 'delete', 'submit'),
    'employee-salary-advance': ('view', 'create', 'update', 'delete', 'submit'),
}


def humanise_action(name):
    """Display label for an action slug, known or not."""
    if name in ACTION_LABELS:
        return ACTION_LABELS[name]
    return str(name).replace('_', ' ').replace('-', ' ').title()
