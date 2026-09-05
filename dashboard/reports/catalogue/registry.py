"""
The approval report catalogue.

One report today. It has its own hub and its own feature rather than living on
the payroll or employee hub, because an approval workload spans every module --
leave, investments, transfers, increments, resignations -- and belongs to none
of them.
"""

from hr_reports.catalogue import build_catalogue, merge_filters, slugs

FILTER_DEFINITIONS = merge_filters({
    'workflow': {'key': 'workflow', 'label': 'Workflow', 'type': 'select',
                 'source': 'workflows', 'placeholder': 'All workflows'},
})

REPORTS = [
    {
        'slug': 'approval-workload',
        'group': 'exception',
        'title': 'Approval Workload',
        'subtitle': 'Bottlenecks',
        'description': ('Who the organisation is waiting on, across every approval '
                        'workflow, with how long each item has been waiting. Counted '
                        'the same way each approver\'s own queue is, so a name here is '
                        'somebody who can action the item today.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': ['workflow', 'location', 'department'],
    },
]


def catalogue():
    return build_catalogue(REPORTS, FILTER_DEFINITIONS)


def report_slugs():
    return slugs(REPORTS)
