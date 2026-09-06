"""
The shared half of the four workforce report catalogues.

Each module (attendance, leave, employee, approvals) declares its own reports in
its own ``catalogue/registry.py``. What they share is the vocabulary: the same
group names in the same order, and the same filter descriptors for the filters
that mean the same thing everywhere.

That sharing is the point. "Department" must be one control with one key across
all four hubs, because the dashboard's export buttons map a single dashboard
filter onto whichever report the button points at -- and a module that spelled
it ``dept_id`` would silently drop the narrowing rather than fail, producing a
document over a wider population than the chart it came from.

The groups follow the questions an HR manager asks in the order they ask them:
*what happened*, *where does it stand*, *what needs chasing*, *is the data
sound*.
"""

GROUPS = [
    {'key': 'register', 'label': 'Registers',
     'description': 'The row-per-record documents: what happened, in full, for a period.',
     'icon': 'solar:clipboard-list-broken'},
    {'key': 'position', 'label': 'Position & Balance',
     'description': 'Where things stand as at a date — balances, entitlements and what they are worth.',
     'icon': 'solar:chart-square-broken'},
    {'key': 'exception', 'label': 'Control & Exception',
     'description': 'What is wrong, late, missing or waiting on somebody.',
     'icon': 'solar:shield-warning-broken'},
    {'key': 'structure', 'label': 'Structure & Data Quality',
     'description': 'The shape of the workforce, and whether the records describing it are complete.',
     'icon': 'solar:users-group-two-rounded-broken'},
]

#: Filters that mean the same thing in every workforce module. ``source`` names
#: a key in the module's ``catalogue/utils/`` payload, which is what the hub
#: populates a ``select`` from. ``company_id`` is implicit on every report.
COMMON_FILTERS = {
    'department': {'key': 'department', 'label': 'Department', 'type': 'select',
                   'source': 'departments', 'placeholder': 'All departments'},
    'designation': {'key': 'designation', 'label': 'Designation', 'type': 'select',
                    'source': 'designations', 'placeholder': 'All designations'},
    'location': {'key': 'location', 'label': 'Location', 'type': 'select',
                 'source': 'locations', 'placeholder': 'All permitted locations'},
    'employee_status': {'key': 'employee_status', 'label': 'Employment Status',
                        'type': 'select', 'source': 'employee_statuses',
                        'placeholder': 'Currently employed only'},
    'employee_id': {'key': 'employee_id', 'label': 'Employee', 'type': 'select',
                    'source': 'employees', 'placeholder': 'Select an employee…',
                    'required': True},
    'search': {'key': 'search', 'label': 'Employee Search', 'type': 'text',
               'placeholder': 'Name or employee ID'},
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},
    'year': {'key': 'year', 'label': 'Year', 'type': 'select', 'source': 'years',
             'placeholder': 'Current year'},
}

#: The period pair, as one name. Spelled out in every report's ``filters`` list
#: so a reader of the registry can see whether a report reads a window at all --
#: which is exactly the fact the dashboard's export mapping depends on.
PERIOD = ['date_from', 'date_to']

#: The scoping filters nearly every employee-per-row report shares.
WORKFORCE = ['department', 'designation', 'search']


def build_catalogue(reports, filter_definitions):
    """
    Groups with their reports attached, ready for the hub to render.

    Groups with no reports are dropped rather than rendered empty: the four
    modules share one group vocabulary and none of them fills all of it.
    """
    by_group = {}
    for report in reports:
        by_group.setdefault(report['group'], []).append({
            **report,
            'filters': [filter_definitions[name] for name in report['filters']
                        if name in filter_definitions],
        })
    return [{**group, 'reports': by_group[group['key']]}
            for group in GROUPS if by_group.get(group['key'])]


def merge_filters(*extra):
    """``COMMON_FILTERS`` plus a module's own, later definitions winning."""
    merged = dict(COMMON_FILTERS)
    for mapping in extra:
        merged.update(mapping or {})
    return merged


def slugs(reports):
    return [report['slug'] for report in reports]
