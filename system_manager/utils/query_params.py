"""
Helpers for reading list-shaped query parameters.

The filter bars in the UI are multi-select: picking three plants sends
`?location_id=20,19,1`. A view that reads such a parameter and puts it straight
into `filter(field_id=value)` fails -- with a 400 on an integer column, or worse,
a silent empty result on a char one -- so the value has to be split first.
"""


def csv_params(value):
    """
    Split a comma-separated query parameter into a list of trimmed values.

    Returns `[]` for None, an empty string, or a string of nothing but commas and
    whitespace, so callers can treat "no filter" and "an unusable filter" the same
    way: `if ids: queryset = queryset.filter(...)`.

    Single values need no special casing -- `"5"` becomes `["5"]`, which an
    `__in` lookup handles exactly like an equality test.
    """
    if not value:
        return []
    if isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = str(value).split(',')
    return [str(item).strip() for item in items if str(item).strip()]


def csv_int_params(value):
    """
    `csv_params`, restricted to whole numbers.

    Use for primary-key columns, where a non-numeric element is not a filter the
    database can evaluate -- it would raise mid-query, after the view has already
    decided the request was valid. Non-numeric elements are dropped.
    """
    return [int(item) for item in csv_params(value) if item.lstrip('-').isdigit()]
