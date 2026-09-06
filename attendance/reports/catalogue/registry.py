"""
The attendance report catalogue — one declaration per report.

The hub renders its group nav, its cards and every filter panel from what it
finds here, so adding a report is a backend-only change plus its report folder.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report, and is validated against the caller's grant by
``AnalyticsContext`` before a single row is read.
"""

from hr_reports.catalogue import PERIOD, WORKFORCE, build_catalogue, merge_filters, slugs

FILTER_DEFINITIONS = merge_filters({
    'exception_type': {'key': 'exception_type', 'label': 'Exception Type',
                       'type': 'select', 'source': 'exception_types',
                       'placeholder': 'All exception types'},
    'late_threshold': {'key': 'late_threshold', 'label': 'Late From (minutes)',
                       'type': 'select', 'source': 'late_thresholds',
                       'placeholder': '1 minute', 'default': '1'},
})

REPORTS = [
    {
        'slug': 'attendance-register',
        'group': 'register',
        'title': 'Attendance Register',
        'subtitle': 'Daily',
        'description': ('Every employee, every day: status, punches, hours, overtime '
                        'and lateness, with a subtotal per person. Days with no record '
                        'are named as holiday, weekly off or an outright gap rather '
                        'than left blank.'),
        'icon': 'solar:calendar-broken',
        'orientation': 'landscape',
        'filters': ['location'] + WORKFORCE + PERIOD,
    },
    {
        'slug': 'attendance-summary',
        # 'position' in the shared vocabulary: an attendance summary answers
        # "where does this stand" for a period.
        'group': 'position',
        'title': 'Attendance Summary',
        'subtitle': 'Per Employee',
        'description': ('One row per employee for the period — working days owed, days '
                        'credited and the attendance rate — rolled up by department and '
                        'location, with the share of the period that was actually '
                        'recorded stated beside it.'),
        'icon': 'solar:chart-square-broken',
        'orientation': 'landscape',
        'filters': ['location'] + WORKFORCE + PERIOD,
    },
    {
        'slug': 'attendance-exception',
        'group': 'exception',
        'title': 'Attendance Exceptions',
        'subtitle': 'Control',
        'description': ('Absences, half-punched days, late arrivals and records the '
                        'system does not fully trust — plus the owed working days that '
                        'were never recorded at all.'),
        'icon': 'solar:danger-triangle-broken',
        'orientation': 'landscape',
        'filters': ['exception_type', 'late_threshold', 'location'] + WORKFORCE + PERIOD,
    },
]


def catalogue():
    return build_catalogue(REPORTS, FILTER_DEFINITIONS)


def report_slugs():
    return slugs(REPORTS)
