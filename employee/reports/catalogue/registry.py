"""
The employee report catalogue — one declaration per report.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report and is validated against the caller's grant before a
single row is read.
"""

from hr_reports.catalogue import PERIOD, WORKFORCE, build_catalogue, merge_filters, slugs

FILTER_DEFINITIONS = merge_filters()

REPORTS = [
    {
        'slug': 'employee-master',
        'group': 'register',
        'title': 'Employee Master',
        'subtitle': 'Roster',
        'description': ('The roster: company, location, department, designation, '
                        'employment status, hiring and joining dates and tenure, '
                        'summarised by each of those dimensions.'),
        'icon': 'solar:users-group-rounded-broken',
        'orientation': 'landscape',
        'filters': ['location', 'employee_status'] + WORKFORCE + ['as_of_date'],
    },
    {
        'slug': 'headcount-movement',
        'group': 'position',
        'title': 'Headcount Movement',
        'subtitle': 'Joiners & Leavers',
        'description': ('Opening headcount, joiners, leavers and closing headcount '
                        'month by month, with every joiner and leaver named — derived '
                        'from the dates on the employee record, and explicit about who '
                        'could not be placed on the timeline.'),
        'icon': 'solar:transfer-horizontal-broken',
        'orientation': 'portrait',
        'filters': ['location'] + WORKFORCE + PERIOD,
    },
    {
        'slug': 'profile-completeness',
        'group': 'structure',
        'title': 'Profile Completeness',
        'subtitle': 'Data Quality',
        'description': ('Which employee records are missing their personal, contact, '
                        'emergency contact, educational or nationality sub-record — '
                        'with bank details shown as a payroll prerequisite rather than '
                        'a profile defect.'),
        'icon': 'solar:clipboard-check-broken',
        'orientation': 'landscape',
        'filters': ['location'] + WORKFORCE,
    },
    {
        'slug': 'org-structure',
        'group': 'structure',
        'title': 'Org Structure',
        'subtitle': 'Reporting Lines',
        'description': ('Who reports to whom, span of control per manager, and the '
                        'structural faults — employees with no line at all, lines with '
                        'a vacant manager, and reporting cycles.'),
        'icon': 'solar:hierarchy-square-broken',
        'orientation': 'landscape',
        'filters': ['location'] + WORKFORCE,
    },
]


def catalogue():
    return build_catalogue(REPORTS, FILTER_DEFINITIONS)


def report_slugs():
    return slugs(REPORTS)
