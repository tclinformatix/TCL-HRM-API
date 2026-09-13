"""
Feature x action matrix: read the grid, apply a staged diff.

The old API forced the frontend to work in `permission_id`s, which meant it had
to fetch all features, all actions and all permissions and join them in the
browser to figure out what a checkbox meant. Everything here is keyed by
`(feature, action)` names instead, so a caller never handles a permission ID.

Two entry points:
  * `build_matrix(...)`  — the grid plus, per cell, where the access comes from.
  * `apply_matrix_diff(...)` — one transaction for a whole staged set of
    grants and revokes.
"""
import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..constants import action_sort_key
from .util_bulk_permissions import ensure_active_bucket
from ..models import (
    Action,
    Feature,
    Permission,
    Role,
    RolePermission,
    UserPermission,
    UserRole,
)

logger = logging.getLogger(__name__)

# Cell states the UI renders.
STATE_GRANTED = 'granted'        # explicitly granted at this scope
STATE_INHERITED = 'inherited'    # comes from a role (user scope only)
STATE_DENIED = 'denied'          # explicit DENY overrides everything
STATE_NONE = 'none'              # grantable, not granted
STATE_UNAVAILABLE = 'unavailable'  # no Permission row exists for this pair


def _active_window(prefix=''):
    now = timezone.now()
    field = f"{prefix}effective_to"
    return Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__gte": now})


def _permission_keys(queryset):
    """{'feature:action'} for a queryset of assignment rows."""
    return {
        f"{feature}:{action}"
        for feature, action in queryset.values_list(
            'permission__feature__name', 'permission__action__name'
        )
        if feature and action
    }


def _grant_company_filter(company_id):
    """
    Scope a grant to a company.

    Company lives on the grant row, not on the Permission definition — the old
    `permission__company` form was applied in a second `.filter()` over a
    multi-valued relation, which Django turns into an independent join, so it
    matched any unrelated permission the subject held in that company. Empty
    `companies` means the grant applies everywhere.
    """
    if not company_id:
        return Q()
    return Q(companies__isnull=True) | Q(companies__id=company_id)


def role_permission_keys(role_id, company_id=None):
    return _permission_keys(
        RolePermission.objects.filter(role_id=role_id)
        .filter(_grant_company_filter(company_id))
    )


def user_direct_keys(user_id, permission_type, company_id=None):
    now = timezone.now()
    return _permission_keys(
        UserPermission.objects.filter(
            user_id=user_id, permission_type=permission_type,
            is_active=True, effective_from__lte=now,
        ).filter(_active_window()).filter(_grant_company_filter(company_id))
    )


def user_role_keys(user_id, company_id=None):
    now = timezone.now()
    role_ids = UserRole.objects.filter(
        user_id=user_id, is_active=True, effective_from__lte=now,
    ).filter(_active_window()).values_list('role__id', flat=True)

    return _permission_keys(
        RolePermission.objects.filter(role__id__in=list(role_ids))
        .filter(_grant_company_filter(company_id))
    )


SEARCH_MATCH = 'match'            # the feature itself matched the search
SEARCH_DESCENDANT = 'descendant'  # sits under a feature whose name/label matched
SEARCH_ANCESTOR = 'ancestor'      # shown only so a match is not orphaned


def _feature_tree():
    """
    `{id: (parent_id, name, label)}` for every feature, in one query.

    Ancestry used to be walked through `feature.parent_feature`, which
    `select_related` only pre-loads one level deep — every deeper step was a
    query, repeated for each sort key and each row.
    """
    return {
        feature_id: (parent_id, name, description or name)
        for feature_id, parent_id, name, description in Feature.objects.values_list(
            'id', 'parent_feature_id', 'name', 'description',
        )
    }


def _visible_features(search=None, feature_names=None, include_inactive=False, tree=None):
    """
    The features a grid shows, plus why each is there when searching.

    Returns:
        (queryset, search_match) — `search_match` maps feature id to
        SEARCH_MATCH / SEARCH_DESCENDANT / SEARCH_ANCESTOR, and is empty when
        there is no search.

    Searching a feature's name or label brings its whole subtree with it:
    searching "dashboard" is a request to manage dashboards, and the old filter
    kept `dashboards` but dropped `hr-analytics`, `analytics` and every other
    row under it because their own names do not contain the term. A feature
    found only through one of its actions does not pull in children —
    searching "view" would otherwise return everything.
    """
    queryset = Feature.objects.all() if include_inactive else Feature.objects.filter(is_active=True)

    if feature_names:
        queryset = queryset.filter(name__in=feature_names)

    search_match = {}
    term = (search or '').strip()
    if term:
        tree = tree if tree is not None else _feature_tree()
        candidates = Feature.objects.all() if include_inactive else Feature.objects.filter(is_active=True)

        named = set(
            candidates.filter(Q(name__icontains=term) | Q(description__icontains=term))
            .values_list('id', flat=True)
        )
        # Searching an action name must surface the features that expose it —
        # the old UI matched feature names only, so searching "approve" found
        # nothing at all.
        by_action = set(
            candidates.filter(
                Q(permissions__action__name__icontains=term)
                | Q(permissions__action__display_name__icontains=term),
                permissions__is_active=True,
            ).values_list('id', flat=True)
        )

        for feature_id in named | by_action:
            search_match[feature_id] = SEARCH_MATCH

        children = {}
        for feature_id, (parent_id, _, _) in tree.items():
            if parent_id:
                children.setdefault(parent_id, []).append(feature_id)

        stack, seen = list(named), set(named)
        while stack:
            for child_id in children.get(stack.pop(), []):
                if child_id in seen:
                    continue
                seen.add(child_id)
                search_match.setdefault(child_id, SEARCH_DESCENDANT)
                stack.append(child_id)

        # Keep ancestors so a matched row isn't orphaned in the tree.
        for feature_id in list(search_match):
            parent_id, guard = tree.get(feature_id, (None,))[0], set()
            while parent_id and parent_id not in guard:
                guard.add(parent_id)
                search_match.setdefault(parent_id, SEARCH_ANCESTOR)
                parent_id = tree.get(parent_id, (None,))[0]

        queryset = queryset.filter(id__in=list(search_match))

    return queryset.order_by('name'), search_match


def build_matrix(scope, subject_id, company_id=None, search=None, feature_names=None, compact=False):
    """
    Build the grid for a role or a user.

    Args:
        scope: 'role' or 'user'.
        subject_id: Role pk, or HRMUser pk.
        company_id: optional company scope.
        search: free text over feature name, label and action name.
        feature_names: restrict to these feature keys.
        compact: cells as `{action: state}` with unavailable cells omitted.
            The full shape repeats `{'state': 'unavailable', 'source': None}`
            for most of ~9,000 cells and weighs ~800KB; `source` follows from
            `state` (inherited = role, anything else = direct).

    Returns:
        {'scope', 'subject', 'company_id', 'actions': [...],
         'features': [{'id','name','label','parent','depth','search_match',
                       'cells': {action: {'state','source'}} | {action: state}}],
         'totals': {...}}
    """
    tree = _feature_tree()
    queryset, search_match = _visible_features(search=search, feature_names=feature_names, tree=tree)
    features = list(queryset)
    feature_ids = [f.id for f in features]

    # Which (feature, action) pairs are grantable at all.
    grantable = {}
    for feature_name, action_name, action_id in Permission.objects.filter(
        feature_id__in=feature_ids, is_active=True, action__isnull=False,
    ).values_list('feature__name', 'action__name', 'action__id'):
        grantable.setdefault(feature_name, {})[action_name] = action_id

    if scope == 'role':
        subject = Role.objects.filter(pk=subject_id).first()
        direct = role_permission_keys(subject_id, company_id)
        inherited, denied = set(), set()
        subject_payload = {'id': subject.pk, 'name': subject.name} if subject else None
    else:
        from authentication.models import HRMUser
        subject = HRMUser.objects.filter(pk=subject_id).first()
        direct = user_direct_keys(subject_id, 'GRANT', company_id)
        denied = user_direct_keys(subject_id, 'DENY', company_id)
        inherited = user_role_keys(subject_id, company_id)
        subject_payload = {'id': subject.pk, 'name': subject.username} if subject else None

    # Column set: only actions that appear somewhere in the visible features,
    # so a narrow search doesn't render 28 mostly-empty columns.
    used_action_names = {a for actions in grantable.values() for a in actions}
    action_rows = Action.objects.filter(name__in=used_action_names)
    # Priority order, applied AFTER the search-dependent column filter above so
    # the leading columns are stable no matter which subset is showing.
    columns = [
        {'id': a.id, 'name': a.name, 'label': a.label}
        for a in sorted(action_rows, key=lambda a: action_sort_key(a.name))
    ]

    ancestry_cache = {}

    def ancestry(feature_id):
        """(depth, module_id) from the in-memory tree; a root is its own module."""
        if feature_id in ancestry_cache:
            return ancestry_cache[feature_id]
        depth, current, seen = 0, feature_id, {feature_id}
        parent_id = tree.get(current, (None,))[0]
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            depth += 1
            current = parent_id
            parent_id = tree.get(current, (None,))[0]
        ancestry_cache[feature_id] = (depth, current)
        return depth, current

    def module_label(feature_id):
        module_id = ancestry(feature_id)[1]
        return (tree.get(module_id, (None, '', ''))[2] or '').lower()

    # Group by module: modules alphabetical, each immediately followed by its
    # own children alphabetically.
    #
    # The previous flat `.order_by('name')` interleaved unrelated subtrees, so a
    # child rarely sat anywhere near its parent while the UI still indented rows
    # by `depth` — the indentation implied a hierarchy the order contradicted.
    features = sorted(
        features,
        key=lambda f: (
            module_label(f.id),
            ancestry(f.id)[1],
            0 if not f.parent_feature_id else 1,   # module row leads its group
            (f.label or f.name).lower(),
        ),
    )

    rows = []
    granted_count = denied_count = 0

    for feature in features:
        available = grantable.get(feature.name, {})
        cells = {}
        for column in columns:
            action_name = column['name']
            key = f"{feature.name}:{action_name}"

            if action_name not in available:
                if not compact:
                    cells[action_name] = {'state': STATE_UNAVAILABLE, 'source': None}
                continue

            if key in denied:
                state, source = STATE_DENIED, 'direct'
                denied_count += 1
            elif key in direct:
                state, source = STATE_GRANTED, 'direct'
                granted_count += 1
            elif key in inherited:
                state, source = STATE_INHERITED, 'role'
                granted_count += 1
            else:
                state, source = STATE_NONE, None

            cells[action_name] = state if compact else {'state': state, 'source': source}

        depth, module_id = ancestry(feature.id)
        _, module_name, module_display = tree.get(module_id, (None, feature.name, feature.label))
        rows.append({
            'id': feature.id,
            'name': feature.name,
            'label': feature.label,
            'parent': tree[feature.parent_feature_id][1] if feature.parent_feature_id in tree else None,
            'parent_id': feature.parent_feature_id,
            'depth': depth,
            'source': feature.source,
            # Which module heading this row belongs under. Kept as flat fields
            # rather than nesting `features`, because the frontend's
            # toggleColumn/toggleRow/cellState all iterate it as a flat array.
            'module': module_name,
            'module_label': module_display,
            'is_module_root': not feature.parent_feature_id,
            'search_match': search_match.get(feature.id),
            'cells': cells,
        })

    return {
        'scope': scope,
        'subject': subject_payload,
        'company_id': company_id,
        'actions': columns,
        'features': rows,
        'totals': {
            'features': len(rows),
            'actions': len(columns),
            'granted': granted_count,
            'denied': denied_count,
        },
    }


def resolve_permissions(pairs):
    """
    Turn [{'feature','action'}] into Permission rows.

    Returns (permissions, unknown) so a caller can report exactly which pairs
    were not grantable rather than failing the whole request opaquely.
    """
    wanted = {(p.get('feature'), p.get('action')) for p in pairs if p.get('feature') and p.get('action')}
    if not wanted:
        return [], []

    features = {f for f, _ in wanted}
    actions = {a for _, a in wanted}

    found = {}
    for permission in Permission.objects.filter(
        feature__name__in=features, action__name__in=actions,
    ).select_related('feature', 'action'):
        found[(permission.feature.name, permission.action.name)] = permission

    permissions = [found[pair] for pair in wanted if pair in found]
    unknown = [{'feature': f, 'action': a} for f, a in sorted(wanted - set(found))]
    return permissions, unknown


@transaction.atomic
def apply_role_matrix_diff(role, grants, revokes, company_ids=None, granted_by=None):
    """Apply a staged set of role grants/revokes in one transaction."""
    to_grant, unknown_grants = resolve_permissions(grants or [])
    to_revoke, unknown_revokes = resolve_permissions(revokes or [])

    role_permission, _ = RolePermission.objects.get_or_create(
        role=role, defaults={'granted_by': granted_by},
    )

    if company_ids:
        for permission in to_grant:
            permission.company.add(*company_ids)

    if to_grant:
        role_permission.permission.add(*to_grant)
    if to_revoke:
        role_permission.permission.remove(*to_revoke)

    return {
        'granted': to_grant,
        'revoked': to_revoke,
        'unknown': unknown_grants + unknown_revokes,
    }


@transaction.atomic
def apply_user_matrix_diff(user, grants, revokes, denies=None, undenies=None,
                           company_ids=None, assigned_by=None, reason=None):
    """
    Apply a staged set of direct user grants/denies.

    GRANT and DENY live in separate buckets (one row each per user), so a cell
    moving from granted to denied is a remove from one and an add to the other.
    """
    to_grant, unknown_grants = resolve_permissions(grants or [])
    to_revoke, unknown_revokes = resolve_permissions(revokes or [])
    to_deny, unknown_denies = resolve_permissions(denies or [])
    to_undeny, unknown_undenies = resolve_permissions(undenies or [])

    def bucket(permission_type):
        # Not a plain get_or_create: the legacy remove endpoint leaves an
        # emptied bucket inactive with an expired window, and grants added to
        # it were silently ignored by every check.
        row = ensure_active_bucket(user, permission_type, assigned_by=assigned_by, reason=reason)
        if reason and row.reason != reason:
            row.reason = reason
            row.save(update_fields=['reason'])
        return row

    if to_grant or to_revoke:
        grant_row = bucket('GRANT')
        if company_ids:
            for permission in to_grant:
                permission.company.add(*company_ids)
        if to_grant:
            grant_row.permission.add(*to_grant)
        if to_revoke:
            grant_row.permission.remove(*to_revoke)

    if to_deny or to_undeny:
        deny_row = bucket('DENY')
        if to_deny:
            deny_row.permission.add(*to_deny)
            # A cell cannot be both granted and denied; the deny wins, so drop
            # any direct grant for the same pair rather than leaving a
            # contradiction the UI would have to explain.
            grant_row = UserPermission.objects.filter(user=user, permission_type='GRANT').first()
            if grant_row:
                grant_row.permission.remove(*to_deny)
        if to_undeny:
            deny_row.permission.remove(*to_undeny)

    return {
        'granted': to_grant,
        'revoked': to_revoke,
        'denied': to_deny,
        'undenied': to_undeny,
        'unknown': unknown_grants + unknown_revokes + unknown_denies + unknown_undenies,
    }


def effective_access(user, company_id=None):
    """
    Everything this user can actually do, and why.

    This is the answer to "what does this person have, and where did it come
    from?" — a question the previous UI could not answer on any screen.
    """
    now = timezone.now()

    denied = user_direct_keys(user.pk, 'DENY', company_id)
    granted = user_direct_keys(user.pk, 'GRANT', company_id)

    role_rows = UserRole.objects.filter(
        user=user, is_active=True, effective_from__lte=now,
    ).filter(_active_window()).prefetch_related('role')

    # Which role supplied each key, so the UI can name it.
    role_source = {}
    role_names = []
    for user_role in role_rows:
        for role in user_role.role.all():
            role_names.append(role.name)
            for key in role_permission_keys(role.pk, company_id):
                role_source.setdefault(key, role.name)

    reasons = dict(
        UserPermission.objects.filter(user=user, is_active=True)
        .exclude(reason__isnull=True).exclude(reason='')
        .values_list('permission_type', 'reason')
    )

    entries = []
    for key in sorted(set(granted) | set(role_source) | set(denied)):
        feature_name, _, action_name = key.partition(':')
        if key in denied:
            entries.append({
                'feature': feature_name, 'action': action_name,
                'allowed': False, 'source': 'direct_deny',
                'source_detail': reasons.get('DENY') or 'Explicitly denied',
            })
        elif key in granted:
            entries.append({
                'feature': feature_name, 'action': action_name,
                'allowed': True, 'source': 'direct_grant',
                'source_detail': reasons.get('GRANT') or 'Direct assignment',
            })
        else:
            entries.append({
                'feature': feature_name, 'action': action_name,
                'allowed': True, 'source': 'role',
                'source_detail': f"Role: {role_source[key]}",
            })

    # Label plus ancestor path, so the panel's search can match a parent the
    # same way the grid does: searching "dashboard" finds what sits under it.
    tree = _feature_tree()
    by_name = {name: (feature_id, parent_id, label) for feature_id, (parent_id, name, label) in tree.items()}
    for entry in entries:
        info = by_name.get(entry['feature'])
        entry['feature_label'] = info[2] if info else entry['feature']
        path, parent_id, guard = [], info[1] if info else None, set()
        while parent_id and parent_id in tree and parent_id not in guard:
            guard.add(parent_id)
            parent_parent, parent_name, parent_label = tree[parent_id]
            path.append({'name': parent_name, 'label': parent_label})
            parent_id = parent_parent
        entry['feature_path'] = list(reversed(path))

    return {
        'user': {'id': user.pk, 'username': user.username},
        'company_id': company_id,
        'roles': sorted(set(role_names)),
        'totals': {
            'allowed': sum(1 for e in entries if e['allowed']),
            'denied': sum(1 for e in entries if not e['allowed']),
            'from_roles': sum(1 for e in entries if e['source'] == 'role'),
            'direct': sum(1 for e in entries if e['source'] == 'direct_grant'),
        },
        'permissions': entries,
    }
