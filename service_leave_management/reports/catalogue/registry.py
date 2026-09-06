"""
The leave report catalogue — one declaration per report.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report and is validated against the caller's grant before a
single row is read.
"""

from hr_reports.catalogue import PERIOD, WORKFORCE, build_catalogue, merge_filters, slugs

FILTER_DEFINITIONS = merge_filters({
    'leave_policy': {'key': 'leave_policy', 'label': 'Leave Type', 'type': 'select',
                     'source': 'leave_policies', 'placeholder': 'All leave types'},
    'leave_status': {'key': 'leave_status', 'label': 'Status', 'type': 'select',
                     'source': 'leave_statuses', 'placeholder': 'All statuses'},
})

REPORTS = [
    {
        'slug': 'leave-register',
        'group': 'register',
        'title': 'Leave Register',
        'subtitle': 'Requests',
        'description': ('Every leave request whose dates overlap the period — type, '
                        'dates, days, status, replacement and reason — summarised by '
                        'leave type, status and department.'),
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': ['leave_policy', 'leave_status', 'location'] + WORKFORCE + PERIOD,
    },
    {
        'slug': 'leave-balance',
        'group': 'position',
        'title': 'Leave Balance',
        'subtitle': 'Entitlement',
        'description': ('Entitlement, carry-forward, days used and days available per '
                        'employee per leave type for a year, taken from the leave '
                        'module\'s own balance rule rather than recomputed — plus the '
                        'balances that have not been opened yet and what that means.'),
        'icon': 'solar:wallet-money-broken',
        'orientation': 'landscape',
        'filters': ['year', 'leave_policy', 'location'] + WORKFORCE,
    },
    {
        'slug': 'leave-liability',
        'group': 'position',
        'title': 'Leave Liability',
        'subtitle': 'Encashment',
        'description': ('What the unused encashable leave on the books would cost to '
                        'pay out, at the same per-day rate an approved encashment is '
                        'actually paid at. Only earned leave is encashable, so only '
                        'earned leave carries a liability.'),
        'icon': 'solar:dollar-minimalistic-broken',
        'orientation': 'landscape',
        'filters': ['year', 'location'] + WORKFORCE,
    },
]


def catalogue():
    return build_catalogue(REPORTS, FILTER_DEFINITIONS)


def report_slugs():
    return slugs(REPORTS)
