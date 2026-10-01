"""
The role list and the "what happens if this role is deleted" preview.

Both answer from the through tables with a fixed number of queries: a role can
carry 1,300 permissions and 450 members, so nothing here loads one member, or
one permission, at a time.
"""
from collections import defaultdict

from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from ..cache import INACTIVE_FILTER
from ..constants import humanise_action
from ..models import Permission, Role, RolePermission, UserPermission, UserRole
from ..serializers import RoleSerializer, with_role_counts

UserRoleThrough = UserRole.role.through
RolePermissionThrough = RolePermission.permission.through
UserPermissionThrough = UserPermission.permission.through

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
IMPACT_MEMBER_LIMIT = 50


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _truthy(value):
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


# ----------------------------------------------------------------------------
# list


def search_roles(queryset, search):
    """Match the search text against a role's name or its description."""
    search = (search or '').strip()
    if not search:
        return queryset
    return queryset.filter(Q(name__icontains=search) | Q(description__icontains=search))


def alphabetical(queryset):
    # Lower(): Postgres sorts 'Zebra' before 'alpha' under a C collation.
    return queryset.order_by(Lower('name'), 'pk')


def role_summary():
    """Totals across every role, whatever the search or page — for the tiles."""
    rows = list(with_role_counts(Role.objects.all()).values_list(
        'is_active', 'is_system_role', 'users_count_val',
    ))
    active = sum(1 for is_active, _, _ in rows if is_active)
    system = sum(1 for _, is_system, _ in rows if is_system)
    return {
        'total': len(rows),
        'active': active,
        'inactive': len(rows) - active,
        'system': system,
        'custom': len(rows) - system,
        'members_assigned': sum(users for is_active, _, users in rows if is_active),
        'unassigned': sum(1 for is_active, _, users in rows if is_active and not users),
    }


def list_roles(params):
    """
    The role list.

    Without `page`/`page_size` this is the plain array of active roles that the
    role pickers have always read. With either, it is one page of every role —
    inactive ones included, since the management screen is where a role gets
    switched back on — in the module's `{count, page, page_size, results}` shape.
    """
    paged = params.get('page') is not None or params.get('page_size') is not None
    search = params.get('search')

    if not paged:
        queryset = Role.objects.all() if _truthy(params.get('include_inactive')) \
            else Role.objects.filter(is_active=True)
        queryset = alphabetical(with_role_counts(search_roles(queryset, search)))
        return RoleSerializer(queryset, many=True).data

    queryset = search_roles(Role.objects.all(), search)

    status_filter = (params.get('status') or '').strip().lower()
    if status_filter == 'active':
        queryset = queryset.filter(is_active=True)
    elif status_filter == 'inactive':
        queryset = queryset.filter(is_active=False)

    type_filter = (params.get('type') or '').strip().lower()
    if type_filter == 'system':
        queryset = queryset.filter(is_system_role=True)
    elif type_filter == 'custom':
        queryset = queryset.filter(is_system_role=False)

    total = queryset.count()
    page_size = max(1, min(MAX_PAGE_SIZE, _int_or_none(params.get('page_size')) or DEFAULT_PAGE_SIZE))
    total_pages = max(1, -(-total // page_size))
    # Clamp rather than 404: deleting the last row of the last page should land
    # on the new last page, not on an error.
    page = min(max(1, _int_or_none(params.get('page')) or 1), total_pages)
    offset = (page - 1) * page_size

    rows = alphabetical(with_role_counts(queryset))[offset:offset + page_size]
    return {
        'count': total,
        'page': page,
        'page_size': page_size,
        'total_pages': total_pages,
        'results': RoleSerializer(rows, many=True).data,
        'summary': role_summary(),
    }


# ----------------------------------------------------------------------------
# delete impact


def _member_name(user):
    profile = getattr(user, 'employee_profile', None)
    if profile is not None:
        full_name = ' '.join(filter(None, [
            profile.employee_first_name,
            getattr(profile, 'employee_middle_name', None),
            profile.employee_last_name,
        ]))
        if full_name:
            return full_name
    return user.username


def _group_by_feature(permission_ids, permissions):
    """[{feature, label, actions: [label, ...]}] for a set of permission ids."""
    grouped = {}
    for permission_id in permission_ids:
        permission = permissions[permission_id]
        entry = grouped.setdefault(permission['feature'], {
            'feature': permission['feature'],
            'label': permission['feature_label'],
            'actions': [],
        })
        entry['actions'].append(permission['action_label'])
    for entry in grouped.values():
        entry['actions'].sort()
    return sorted(grouped.values(), key=lambda entry: entry['label'].lower())


def role_delete_impact(role, scope=None, member_limit=IMPACT_MEMBER_LIMIT):
    """
    Who loses what if `role` is deleted.

    A member loses a permission only when nothing else gives it to them: not
    another active role, not a direct grant. A permission they are explicitly
    denied was never theirs, so it is not counted as a loss either. This is the
    company-agnostic view — the same one `build_effective_set` takes when no
    company is named.

    `scope` is the caller's data scope (see `user_scope_q`). The counts cover
    every member; names are only listed for members the caller may see.
    """
    from authentication.models import HRMUser

    now = timezone.now()
    window = Q(effective_to__isnull=True) | Q(effective_to__gte=now)

    permissions = {
        row['id']: {
            'feature': row['feature__name'],
            'feature_label': row['feature__description'] or row['feature__name'],
            'action_label': row['action__display_name'] or humanise_action(row['action__name']),
        }
        for row in Permission.objects.filter(role_permissions__role=role)
        .exclude(INACTIVE_FILTER)
        .values('id', 'feature__name', 'feature__description', 'action__name', 'action__display_name')
        .distinct()
    }
    permission_ids = set(permissions)

    assignments = UserRole.objects.filter(role=role)
    total_assignments = assignments.count()
    effective = dict(
        assignments.filter(is_active=True, effective_from__lte=now).filter(window)
        .values_list('pk', 'user_id')
    )
    user_ids = set(effective.values())

    result = {
        'role': {
            'id': role.pk,
            'name': role.name,
            'is_active': role.is_active,
            'is_system_role': role.is_system_role,
        },
        'can_delete': not role.is_system_role,
        'blocked_reason': 'System roles cannot be deleted' if role.is_system_role else None,
        'permissions_count': len(permission_ids),
        'members_count': len(user_ids),
        # Assignments that are switched off, expired or not started yet. They
        # disappear with the role but take no access away today.
        'dormant_members_count': total_assignments - len(effective),
        'affected_count': 0,
        'unaffected_count': len(user_ids),
        'permissions_lost_total': 0,
        'hidden_members_count': 0,
        'members_truncated': False,
        'members': [],
    }

    # An inactive role grants nothing already, so deleting it costs nobody anything.
    if not role.is_active or not permission_ids or not user_ids:
        return result

    # What each member's *other* active roles still give them.
    other_roles = defaultdict(set)
    for userrole_id, role_id in UserRoleThrough.objects.filter(
        userrole_id__in=list(effective), role__is_active=True,
    ).exclude(role_id=role.pk).values_list('userrole_id', 'role_id'):
        other_roles[effective[userrole_id]].add(role_id)

    other_role_ids = set().union(*other_roles.values()) if other_roles else set()
    role_grants = defaultdict(set)
    if other_role_ids:
        for role_id, permission_id in RolePermissionThrough.objects.filter(
            rolepermission__role_id__in=other_role_ids, permission_id__in=permission_ids,
        ).values_list('rolepermission__role_id', 'permission_id'):
            role_grants[role_id].add(permission_id)

    # Direct grants keep a permission; direct denies mean it was never held.
    direct = defaultdict(set)
    for user_id, permission_id in UserPermissionThrough.objects.filter(
        userpermission__user_id__in=user_ids, userpermission__is_active=True,
        userpermission__effective_from__lte=now, permission_id__in=permission_ids,
    ).filter(
        Q(userpermission__effective_to__isnull=True) | Q(userpermission__effective_to__gte=now)
    ).values_list('userpermission__user_id', 'permission_id'):
        direct[user_id].add(permission_id)

    users = HRMUser.objects.filter(pk__in=user_ids).select_related('employee_profile')
    visible_ids = set(
        (users.filter(scope) if scope is not None else users).values_list('pk', flat=True)
    )

    members = []
    affected = 0
    lost_total = 0
    for user in users:
        if user.is_superuser:
            lost = set()  # superusers bypass permission checks entirely
        else:
            kept = set(direct.get(user.pk, ()))
            for role_id in other_roles.get(user.pk, ()):
                kept |= role_grants.get(role_id, set())
            lost = permission_ids - kept

        if lost:
            affected += 1
            lost_total += len(lost)
        if user.pk not in visible_ids:
            continue

        profile = getattr(user, 'employee_profile', None)
        members.append({
            'id': user.username,
            'employee_id': getattr(profile, 'employee_id', None) or user.username,
            'name': _member_name(user),
            'is_superuser': user.is_superuser,
            'lost_count': len(lost),
            'kept_count': len(permission_ids) - len(lost),
            '_lost': lost,
        })

    members.sort(key=lambda member: (-member['lost_count'], member['name'].lower()))
    shown = members[:max(0, member_limit)]
    for member in shown:
        member['lost'] = _group_by_feature(member.pop('_lost'), permissions)

    result.update({
        'affected_count': affected,
        'unaffected_count': len(user_ids) - affected,
        'permissions_lost_total': lost_total,
        'hidden_members_count': len(user_ids) - len(members),
        'members_truncated': len(members) > len(shown),
        'members': shown,
    })
    return result
