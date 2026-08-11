"""
Helpers for incremental + paginated sync pull endpoints.

``updated_since`` lets ERP fetch only rows changed since its last successful pull
(the high-water-mark cursor it keeps), so the reconciliation sweep stops
re-transferring whole tables. Models without a modified-timestamp field simply
fall back to a full response — the parameter is ignored, never an error.
"""

from django.core.paginator import Paginator

# Field names we treat as a row's "last modified" timestamp, in priority order.
_CANDIDATE_TS_FIELDS = ('updated_at', 'modified', 'updated', 'last_modified', 'modified_at')

DEFAULT_PAGE_SIZE = 500
MAX_PAGE_SIZE = 2000


def timestamp_field(model):
    """Return the model's modified-timestamp field name, or None if it has none."""
    names = {f.name for f in model._meta.get_fields()}
    for candidate in _CANDIDATE_TS_FIELDS:
        if candidate in names:
            return candidate
    return None


def apply_incremental(qs, updated_since):
    """Filter ``qs`` to rows modified at/after ``updated_since`` when possible."""
    if not updated_since:
        return qs
    field = timestamp_field(qs.model)
    if not field:
        return qs
    return qs.filter(**{f"{field}__gte": updated_since})


def paginate(qs, request, order='pk'):
    """
    Apply ``updated_since`` then page the queryset per the request's ``page`` /
    ``page_size`` params.

    Returns ``(page_object_list, meta)`` where ``meta`` carries pagination info to
    put in the response envelope. Absent a ``page`` param the whole (incremental)
    queryset is returned so existing full-sync callers keep working.
    """
    updated_since = request.query_params.get('updated_since')
    qs = apply_incremental(qs, updated_since).order_by(order)

    page_param = request.query_params.get('page')
    if page_param is None:
        total = qs.count()
        return qs, {'count': total, 'total': total, 'page': 1,
                    'page_size': total, 'has_more': False}

    try:
        page_number = max(1, int(page_param))
    except (TypeError, ValueError):
        page_number = 1
    try:
        page_size = int(request.query_params.get('page_size', DEFAULT_PAGE_SIZE))
    except (TypeError, ValueError):
        page_size = DEFAULT_PAGE_SIZE
    page_size = max(1, min(page_size, MAX_PAGE_SIZE))

    paginator = Paginator(qs, page_size)
    page = paginator.get_page(page_number)
    meta = {
        'count': len(page.object_list),
        'total': paginator.count,
        'page': page.number,
        'page_size': page_size,
        'has_more': page.has_next(),
    }
    return page.object_list, meta
