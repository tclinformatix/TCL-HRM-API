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
}

# The verbs the UI offers as a one-click preset when granting a whole module.
STANDARD_ACTION_SET = ('view', 'create', 'update', 'delete')

# Actions whose consequences are irreversible or financial. The cross-service
# cache must never satisfy these from a stale fallback entry.
HIGH_CONSEQUENCE_ACTIONS = frozenset({
    'delete', 'approve', 'reject', 'post', 'release', 'reverse',
    'finalize', 'mark-as-pay', 'freeze', 'baseline', 'override',
})


def humanise_action(name):
    """Display label for an action slug, known or not."""
    if name in ACTION_LABELS:
        return ACTION_LABELS[name]
    return str(name).replace('_', ' ').replace('-', ' ').title()
