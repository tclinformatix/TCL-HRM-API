"""
Grant-all and revoke-all across many employees or roles, with a restore point.

Everything here writes through the M2M *through* tables with `bulk_create` and
raw deletes rather than `.add()` / `.remove()`:

  * "Every employee x the whole catalogue" is ~650k rows. `.add()` per user is a
    round trip and an `m2m_changed` signal per user.
  * `signals.py` connects post_save / post_delete for every sender, which turns
    off Django's fast-delete path — `.delete()` on a through table would SELECT
    and signal each row one at a time.
  * Each of those signals schedules its own cache invalidation, reaching Redis
    once per user. One `bump_version()` after commit retires every entry at once.

Every write is preceded, inside the same transaction, by a snapshot of the
subjects it touches, stored on a `PermissionBulkOperation`. Undo writes that
snapshot back verbatim, so what it restores is exactly what the write replaced.
"""
import logging
import uuid

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..cache import bump_version
from ..constants import BULK_CONFIRMATION_PHRASES, DEFAULT_EMPLOYEE_ROLE
from ..models import (
    Permission,
    PermissionBulkOperation,
    Role,
    RolePermission,
    UserPermission,
    UserRole,
)

logger = logging.getLogger(__name__)

GRANT = 'GRANT'
DENY = 'DENY'

UserPermissionThrough = UserPermission.permission.through
RolePermissionThrough = RolePermission.permission.through
UserRoleThrough = UserRole.role.through

_BATCH_SIZE = 5000


class BulkOperationError(Exception):
    """A bulk request refused as a whole; `status` maps onto the HTTP response."""

    def __init__(self, message, status=400, details=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.details = details or {}


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------

def _bump_version_safely():
    try:
        bump_version()
    except Exception:
        # The write has already committed. A failed bump only delays the cache
        # catching up (the TTL is the backstop); raising here would turn a
        # successful change into a 500 after the fact.
        logger.exception("Permission cache version bump failed after a bulk operation")


def schedule_cache_refresh():
    transaction.on_commit(_bump_version_safely)


def _raw_delete(queryset):
    """
    DELETE without the ORM collector.

    `signals.py` listens to post_delete for every sender, which disables the
    fast-delete path; through rows have no signal worth sending, and the cache
    is refreshed once for the whole operation instead.
    """
    return queryset._raw_delete(queryset.db) or 0


def _iso(value):
    return value.isoformat() if value else None


def grantable_permissions():
    """Every permission a grant-all hands out: active pairs on active features."""
    return Permission.objects.filter(
        is_active=True, action__isnull=False, feature__is_active=True,
    )


def confirmation_phrase(operation, target_all):
    """The phrase a caller must type back, or None when no phrase is required."""
    return BULK_CONFIRMATION_PHRASES.get(operation) if target_all else None


def _fill_through(through, owner_field, owner_ids, permission_ids):
    """Insert every (owner, permission) pair not already present; returns rows added."""
    if not owner_ids or not permission_ids:
        return 0

    held = {}
    for owner_id, permission_id in through.objects.filter(
        **{f'{owner_field}__in': owner_ids}
    ).values_list(owner_field, 'permission_id'):
        held.setdefault(owner_id, set()).add(permission_id)

    wanted = set(permission_ids)
    added, batch = 0, []
    for owner_id in owner_ids:
        for permission_id in wanted - held.get(owner_id, set()):
            batch.append(through(**{owner_field: owner_id, 'permission_id': permission_id}))
            if len(batch) >= _BATCH_SIZE:
                through.objects.bulk_create(batch, ignore_conflicts=True)
                added += len(batch)
                batch = []
    if batch:
        through.objects.bulk_create(batch, ignore_conflicts=True)
        added += len(batch)
    return added


def _permission_ids_for_keys(keys):
    """{'feature:action': permission_id} for the keys that still exist."""
    pairs = {tuple(key.split(':', 1)) for key in keys if ':' in key}
    if not pairs:
        return {}
    found = {}
    for permission_id, feature, action in Permission.objects.filter(
        feature__name__in={f for f, _ in pairs}, action__name__in={a for _, a in pairs},
    ).values_list('id', 'feature__name', 'action__name'):
        if (feature, action) in pairs:
            found[f"{feature}:{action}"] = permission_id
    return found


# ---------------------------------------------------------------------------
# Targets
# ---------------------------------------------------------------------------

def resolve_target_users(user_ids=None, all_employees=False, actor=None,
                         exclude_actor=False, scope=None):
    """
    Resolve who a bulk request acts on.

    Args:
        user_ids: usernames, employee ids or HRMUser pks.
        all_employees: every active, currently employed user instead.
        actor: the requesting user.
        exclude_actor: skip the actor (a revoke must never lock its author out).
        scope: optional Q over HRMUser — the caller's data scope. Nobody may
            act on an employee they cannot otherwise see.

    Returns:
        (users, skipped) where skipped is [{'id', 'reason'}]. Superusers are
        always skipped: they hold everything implicitly, so a grant is noise and
        a revoke would misleadingly suggest they lost access.
    """
    from authentication.models import HRMUser

    skipped = []

    if all_employees:
        queryset = HRMUser.objects.filter(
            is_active=True,
            employee_profile__isnull=False,
            employee_profile__employee_status='Active',
        )
        if scope is not None:
            queryset = queryset.filter(scope)
        users = list(queryset.select_related('employee_profile').order_by('username'))
    else:
        identifiers, seen = [], set()
        for raw in user_ids or []:
            value = str(raw).strip() if raw is not None else ''
            if value and value not in seen:
                seen.add(value)
                identifiers.append(value)
        if not identifiers:
            return [], []

        pk_candidates = []
        for value in identifiers:
            try:
                pk_candidates.append(uuid.UUID(value))
            except ValueError:
                pass

        found = list(
            HRMUser.objects.filter(
                Q(username__in=identifiers)
                | Q(employee_profile__employee_id__in=identifiers)
                | Q(pk__in=pk_candidates)
            ).select_related('employee_profile').distinct().order_by('username')
        )

        matched = set()
        for user in found:
            matched.update({user.username, str(user.pk)})
            if user.employee_profile_id:
                matched.add(str(user.employee_profile_id))
        skipped += [{'id': value, 'reason': 'User not found'}
                    for value in identifiers if value not in matched]

        if scope is not None and found:
            in_scope = set(
                HRMUser.objects.filter(pk__in=[u.pk for u in found]).filter(scope)
                .values_list('pk', flat=True)
            )
            skipped += [{'id': u.username, 'reason': 'Outside your data scope'}
                        for u in found if u.pk not in in_scope]
            found = [u for u in found if u.pk in in_scope]
        users = found

    kept = []
    for user in users:
        if user.is_superuser:
            skipped.append({'id': user.username, 'reason': 'Superuser — already holds everything'})
        elif exclude_actor and actor is not None and user.pk == getattr(actor, 'pk', None):
            skipped.append({'id': user.username, 'reason': 'Your own account'})
        else:
            kept.append(user)
    return kept, skipped


def resolve_target_roles(role_ids=None, all_roles=False, include_system_roles=False):
    """
    Resolve which roles a bulk request acts on. System roles — the default
    employee role among them — are skipped unless explicitly included.
    """
    skipped = []
    if all_roles:
        roles = list(Role.objects.filter(is_active=True).order_by('name'))
    else:
        wanted = {str(value).strip() for value in (role_ids or []) if value not in (None, '')}
        numeric = [int(value) for value in wanted if value.isdigit()]
        roles = list(Role.objects.filter(pk__in=numeric).order_by('name'))
        found = {str(role.pk) for role in roles}
        skipped += [{'id': value, 'reason': 'Role not found'} for value in sorted(wanted - found)]

    kept = []
    for role in roles:
        if role.is_system_role and not include_system_roles:
            skipped.append({
                'id': role.pk, 'name': role.name,
                'reason': 'System role — include system roles to change it',
            })
        else:
            kept.append(role)
    return kept, skipped


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

def snapshot_users(users):
    """Direct grants, denies, bucket windows and roles for each user."""
    state = {
        str(user.pk): {'username': user.username, 'buckets': {}, 'grant': [], 'deny': [], 'roles': []}
        for user in users
    }
    user_ids = [user.pk for user in users]
    if not user_ids:
        return {'users': state}

    for user_id, permission_type, is_active, effective_from, effective_to in (
        UserPermission.objects.filter(user_id__in=user_ids).order_by()
        .values_list('user_id', 'permission_type', 'is_active', 'effective_from', 'effective_to')
    ):
        state[str(user_id)]['buckets'][permission_type] = {
            'is_active': is_active,
            'effective_from': _iso(effective_from),
            'effective_to': _iso(effective_to),
        }

    for user_id, permission_type, feature, action in (
        UserPermissionThrough.objects.filter(userpermission__user_id__in=user_ids)
        .values_list('userpermission__user_id', 'userpermission__permission_type',
                     'permission__feature__name', 'permission__action__name')
    ):
        if feature and action:
            bucket = 'grant' if permission_type == GRANT else 'deny'
            state[str(user_id)][bucket].append(f"{feature}:{action}")

    for user_id, role_id in UserRoleThrough.objects.filter(
        userrole__user_id__in=user_ids,
    ).values_list('userrole__user_id', 'role_id'):
        state[str(user_id)]['roles'].append(role_id)

    for entry in state.values():
        entry['grant'].sort()
        entry['deny'].sort()
        entry['roles'].sort()
    return {'users': state}


def snapshot_roles(roles):
    """Permission keys for each role."""
    state = {str(role.pk): {'name': role.name, 'permissions': []} for role in roles}
    role_ids = [role.pk for role in roles]
    if not role_ids:
        return {'roles': state}

    for role_id, feature, action in RolePermissionThrough.objects.filter(
        rolepermission__role_id__in=role_ids,
    ).values_list('rolepermission__role_id', 'permission__feature__name', 'permission__action__name'):
        if feature and action:
            state[str(role_id)]['permissions'].append(f"{feature}:{action}")

    for entry in state.values():
        entry['permissions'].sort()
    return {'roles': state}


# ---------------------------------------------------------------------------
# Writers — users
# ---------------------------------------------------------------------------

def _ensure_user_buckets(user_ids, permission_type, assigned_by=None, reason=None):
    """
    {user_id: bucket_id}, creating and re-activating buckets as needed.

    The legacy remove endpoint leaves an emptied bucket inactive with an expired
    window. Granting into it would otherwise have no effect whatsoever — the
    permissions land, and every check ignores them.
    """
    now = timezone.now()

    def current():
        return dict(
            UserPermission.objects.filter(user_id__in=user_ids, permission_type=permission_type)
            .order_by().values_list('user_id', 'id')
        )

    buckets = current()
    missing = [user_id for user_id in user_ids if user_id not in buckets]
    if missing:
        UserPermission.objects.bulk_create([
            UserPermission(user_id=user_id, permission_type=permission_type, assigned_by=assigned_by,
                           reason=reason, is_active=True, effective_from=now)
            for user_id in missing
        ], ignore_conflicts=True)
        buckets = current()

    scoped = UserPermission.objects.filter(user_id__in=user_ids, permission_type=permission_type)
    scoped.filter(Q(is_active=False) | Q(effective_to__lt=now)).update(
        is_active=True, effective_to=None, updated_at=now,
    )
    scoped.filter(effective_from__gt=now).update(effective_from=now, updated_at=now)
    # .update() sends no signal; re-opened buckets change effective sets.
    schedule_cache_refresh()
    return buckets


def ensure_active_bucket(user, permission_type, assigned_by=None, reason=None):
    """Single-user form of `_ensure_user_buckets`, returning the bucket row."""
    bucket_id = _ensure_user_buckets([user.pk], permission_type, assigned_by, reason)[user.pk]
    return UserPermission.objects.get(pk=bucket_id)


def grant_all_to_users(users, lift_denies=False, assigned_by=None, reason=None):
    user_ids = [user.pk for user in users]
    summary = {'subjects': len(user_ids), 'permissions_total': 0, 'granted': 0,
               'denies_lifted': 0, 'still_denied': 0}
    if not user_ids:
        return summary

    permission_ids = list(grantable_permissions().values_list('id', flat=True))
    summary['permissions_total'] = len(permission_ids)

    buckets = _ensure_user_buckets(user_ids, GRANT, assigned_by, reason)
    summary['granted'] = _fill_through(
        UserPermissionThrough, 'userpermission_id', list(buckets.values()), permission_ids,
    )

    deny_bucket_ids = list(
        UserPermission.objects.filter(user_id__in=user_ids, permission_type=DENY)
        .order_by().values_list('id', flat=True)
    )
    deny_rows = UserPermissionThrough.objects.filter(userpermission_id__in=deny_bucket_ids)
    if lift_denies:
        summary['denies_lifted'] = _raw_delete(deny_rows)
    else:
        # A DENY still wins over the new grants; say so rather than let the
        # caller believe everyone now has everything.
        summary['still_denied'] = deny_rows.count()
    return summary


def revoke_all_from_users(users, include_roles=True, include_defaults=False):
    user_ids = [user.pk for user in users]
    summary = {'subjects': len(user_ids), 'grants_removed': 0, 'roles_removed': 0,
               'default_role_kept': bool(include_roles and not include_defaults)}
    if not user_ids:
        return summary

    grant_bucket_ids = list(
        UserPermission.objects.filter(user_id__in=user_ids, permission_type=GRANT)
        .order_by().values_list('id', flat=True)
    )
    summary['grants_removed'] = _raw_delete(
        UserPermissionThrough.objects.filter(userpermission_id__in=grant_bucket_ids)
    )

    # DENY rows are left alone on purpose: a deny only ever narrows access, and
    # dropping it here could hand back something a later grant should not reach.
    if include_roles:
        user_role_ids = list(
            UserRole.objects.filter(user_id__in=user_ids).order_by().values_list('id', flat=True)
        )
        role_rows = UserRoleThrough.objects.filter(userrole_id__in=user_role_ids)
        if not include_defaults:
            default_role = Role.objects.filter(name=DEFAULT_EMPLOYEE_ROLE).first()
            if default_role is not None:
                role_rows = role_rows.exclude(role_id=default_role.pk)
        summary['roles_removed'] = _raw_delete(role_rows)
    return summary


def assign_role_to_users(users, role):
    """Add `role` to every user; returns counts. Inactive assignments are reported, not revived."""
    user_ids = [user.pk for user in users]
    summary = {'subjects': len(user_ids), 'assigned': 0, 'already_held': 0, 'inactive_assignments': 0}
    if not user_ids:
        return summary

    def current():
        return dict(UserRole.objects.filter(user_id__in=user_ids).order_by().values_list('user_id', 'id'))

    user_roles = current()
    missing = [user_id for user_id in user_ids if user_id not in user_roles]
    if missing:
        UserRole.objects.bulk_create(
            [UserRole(user_id=user_id, is_active=True) for user_id in missing], ignore_conflicts=True,
        )
        user_roles = current()

    held = set(
        UserRoleThrough.objects.filter(userrole_id__in=user_roles.values(), role_id=role.pk)
        .values_list('userrole_id', flat=True)
    )
    rows = [UserRoleThrough(userrole_id=user_role_id, role_id=role.pk)
            for user_role_id in user_roles.values() if user_role_id not in held]
    UserRoleThrough.objects.bulk_create(rows, batch_size=_BATCH_SIZE, ignore_conflicts=True)

    summary['assigned'] = len(rows)
    summary['already_held'] = len(held)
    summary['inactive_assignments'] = UserRole.objects.filter(
        user_id__in=user_ids, is_active=False,
    ).count()
    return summary


# ---------------------------------------------------------------------------
# Writers — roles
# ---------------------------------------------------------------------------

def _ensure_role_rows(role_ids, granted_by=None):
    def current():
        return dict(RolePermission.objects.filter(role_id__in=role_ids).order_by().values_list('role_id', 'id'))

    rows = current()
    missing = [role_id for role_id in role_ids if role_id not in rows]
    if missing:
        RolePermission.objects.bulk_create(
            [RolePermission(role_id=role_id, granted_by=granted_by) for role_id in missing],
            ignore_conflicts=True,
        )
        rows = current()
    return rows


def grant_all_to_roles(roles, granted_by=None):
    role_ids = [role.pk for role in roles]
    summary = {'subjects': len(role_ids), 'permissions_total': 0, 'granted': 0}
    if not role_ids:
        return summary

    permission_ids = list(grantable_permissions().values_list('id', flat=True))
    summary['permissions_total'] = len(permission_ids)
    rows = _ensure_role_rows(role_ids, granted_by)
    summary['granted'] = _fill_through(
        RolePermissionThrough, 'rolepermission_id', list(rows.values()), permission_ids,
    )
    return summary


def revoke_all_from_roles(roles):
    role_ids = [role.pk for role in roles]
    summary = {'subjects': len(role_ids), 'permissions_removed': 0}
    if not role_ids:
        return summary

    row_ids = list(RolePermission.objects.filter(role_id__in=role_ids).order_by().values_list('id', flat=True))
    summary['permissions_removed'] = _raw_delete(
        RolePermissionThrough.objects.filter(rolepermission_id__in=row_ids)
    )
    return summary


def set_role_permissions(role, permission_ids, granted_by=None):
    """Make `role` hold exactly `permission_ids`; returns counts."""
    row_id = _ensure_role_rows([role.pk], granted_by)[role.pk]
    removed = _raw_delete(
        RolePermissionThrough.objects.filter(rolepermission_id=row_id)
        .exclude(permission_id__in=list(permission_ids))
    )
    added = _fill_through(RolePermissionThrough, 'rolepermission_id', [row_id], list(permission_ids))
    return {'added': added, 'removed': removed}


# ---------------------------------------------------------------------------
# Previews (dry run) — counts only, nothing written
# ---------------------------------------------------------------------------

def preview_user_operation(operation, users, options):
    user_ids = [user.pk for user in users]
    preview = {'subjects': len(user_ids)}
    if not user_ids:
        return preview

    grant_rows = UserPermissionThrough.objects.filter(
        userpermission__user_id__in=user_ids, userpermission__permission_type=GRANT,
    )
    deny_rows = UserPermissionThrough.objects.filter(
        userpermission__user_id__in=user_ids, userpermission__permission_type=DENY,
    )

    if operation == PermissionBulkOperation.GRANT_ALL:
        total = grantable_permissions().count()
        held = grant_rows.filter(permission__in=grantable_permissions()).count()
        preview.update({
            'permissions_total': total,
            'to_grant': max(0, total * len(user_ids) - held),
            'denies': deny_rows.count(),
            'denies_lifted': deny_rows.count() if options.get('lift_denies') else 0,
        })
    elif operation == PermissionBulkOperation.REVOKE_ALL:
        role_rows = UserRoleThrough.objects.filter(userrole__user_id__in=user_ids)
        default_role = Role.objects.filter(name=DEFAULT_EMPLOYEE_ROLE).first()
        default_rows = role_rows.filter(role_id=default_role.pk).count() if default_role else 0
        roles_to_remove = 0
        if options.get('include_roles', True):
            roles_to_remove = role_rows.count() - (0 if options.get('include_defaults') else default_rows)
        preview.update({
            'grants_to_remove': grant_rows.count(),
            'roles_to_remove': roles_to_remove,
            'default_role_holders': default_rows,
            'denies_kept': deny_rows.count(),
        })
    return preview


def preview_role_operation(operation, roles):
    role_ids = [role.pk for role in roles]
    preview = {'subjects': len(role_ids)}
    if not role_ids:
        return preview

    rows = RolePermissionThrough.objects.filter(rolepermission__role_id__in=role_ids)
    if operation == PermissionBulkOperation.GRANT_ALL:
        total = grantable_permissions().count()
        held = rows.filter(permission__in=grantable_permissions()).count()
        preview.update({'permissions_total': total, 'to_grant': max(0, total * len(role_ids) - held)})
    elif operation == PermissionBulkOperation.REVOKE_ALL:
        preview.update({'permissions_to_remove': rows.count()})
    return preview


# ---------------------------------------------------------------------------
# Recording and undo
# ---------------------------------------------------------------------------

def _subject_name(subject):
    """'Jane Doe (TCL10001)' for a user, the name for a role."""
    profile = getattr(subject, 'employee_profile', None)
    if profile is not None:
        full_name = ' '.join(filter(None, [profile.employee_first_name, profile.employee_last_name]))
        return f"{full_name} ({subject.username})" if full_name else subject.username
    return getattr(subject, 'name', None) or getattr(subject, 'username', None) or str(subject)


@transaction.atomic
def record_operation(operation, target_type, subjects, write, *, skipped=None, options=None,
                     actor=None, reason=None, target_all=False):
    """
    Snapshot `subjects`, run `write(subjects)`, and store both as a restore point.

    `write` returns the summary dict. All three steps share one transaction, so a
    failed write leaves neither a half-applied change nor an orphaned snapshot.
    """
    if target_type == PermissionBulkOperation.TARGET_USER:
        snapshot = snapshot_users(subjects)
    else:
        snapshot = snapshot_roles(subjects)

    summary = write(subjects) or {}
    summary.setdefault('subjects', len(subjects))
    summary['subject_names'] = [_subject_name(subject) for subject in subjects[:25]]
    summary['skipped'] = skipped or []

    operation_row = PermissionBulkOperation.objects.create(
        operation=operation,
        target_type=target_type,
        target_all=target_all,
        options=options or {},
        snapshot=snapshot,
        summary=summary,
        reason=reason or None,
        performed_by=actor if getattr(actor, 'is_authenticated', False) else None,
    )
    schedule_cache_refresh()
    return operation_row


def restore_users(state):
    """Write a user snapshot back exactly. Returns counts and any keys that no longer exist."""
    from authentication.models import HRMUser

    requested = []
    for key in state:
        try:
            requested.append(uuid.UUID(key))
        except ValueError:
            continue
    present = list(HRMUser.objects.filter(pk__in=requested).values_list('pk', flat=True))
    result = {'subjects': len(present), 'missing_users': len(requested) - len(present), 'unrestorable': []}
    if not present:
        return result

    all_keys = {key for user_id in present for key in state[str(user_id)]['grant'] + state[str(user_id)]['deny']}
    permission_ids = _permission_ids_for_keys(all_keys)
    result['unrestorable'] = sorted(all_keys - set(permission_ids))
    now = timezone.now()

    for permission_type, list_name in ((GRANT, 'grant'), (DENY, 'deny')):
        needs_bucket = [
            user_id for user_id in present
            if state[str(user_id)]['buckets'].get(permission_type) or state[str(user_id)][list_name]
        ]
        existing = dict(
            UserPermission.objects.filter(user_id__in=present, permission_type=permission_type)
            .order_by().values_list('user_id', 'id')
        )
        missing = [user_id for user_id in needs_bucket if user_id not in existing]
        if missing:
            UserPermission.objects.bulk_create([
                UserPermission(user_id=user_id, permission_type=permission_type, is_active=True, effective_from=now)
                for user_id in missing
            ], ignore_conflicts=True)
            existing = dict(
                UserPermission.objects.filter(user_id__in=present, permission_type=permission_type)
                .order_by().values_list('user_id', 'id')
            )

        # Windows, batched by identical values.
        groups = {}
        for user_id, bucket_id in existing.items():
            saved = state[str(user_id)]['buckets'].get(permission_type)
            if saved:
                signature = (saved['is_active'], saved['effective_from'], saved['effective_to'])
                groups.setdefault(signature, []).append(bucket_id)
        for (is_active, effective_from, effective_to), bucket_ids in groups.items():
            UserPermission.objects.filter(id__in=bucket_ids).update(
                is_active=is_active,
                effective_from=parse_datetime(effective_from) if effective_from else now,
                effective_to=parse_datetime(effective_to) if effective_to else None,
                updated_at=now,
            )
            schedule_cache_refresh()

        _raw_delete(UserPermissionThrough.objects.filter(userpermission_id__in=list(existing.values())))
        rows = [
            UserPermissionThrough(userpermission_id=existing[user_id], permission_id=permission_ids[key])
            for user_id in present if user_id in existing
            for key in state[str(user_id)][list_name] if key in permission_ids
        ]
        UserPermissionThrough.objects.bulk_create(rows, batch_size=_BATCH_SIZE, ignore_conflicts=True)

    valid_roles = set(Role.objects.values_list('pk', flat=True))
    needs_user_role = [user_id for user_id in present if state[str(user_id)]['roles']]
    user_roles = dict(UserRole.objects.filter(user_id__in=present).order_by().values_list('user_id', 'id'))
    missing = [user_id for user_id in needs_user_role if user_id not in user_roles]
    if missing:
        UserRole.objects.bulk_create(
            [UserRole(user_id=user_id, is_active=True) for user_id in missing], ignore_conflicts=True,
        )
        user_roles = dict(UserRole.objects.filter(user_id__in=present).order_by().values_list('user_id', 'id'))

    _raw_delete(UserRoleThrough.objects.filter(userrole_id__in=list(user_roles.values())))
    UserRoleThrough.objects.bulk_create([
        UserRoleThrough(userrole_id=user_roles[user_id], role_id=role_id)
        for user_id in present if user_id in user_roles
        for role_id in state[str(user_id)]['roles'] if role_id in valid_roles
    ], batch_size=_BATCH_SIZE, ignore_conflicts=True)
    return result


def restore_roles(state):
    """Write a role snapshot back exactly."""
    role_ids = [int(key) for key in state if str(key).isdigit()]
    present = list(Role.objects.filter(pk__in=role_ids).values_list('pk', flat=True))
    result = {'subjects': len(present), 'missing_roles': len(role_ids) - len(present), 'unrestorable': []}
    if not present:
        return result

    all_keys = {key for role_id in present for key in state[str(role_id)]['permissions']}
    permission_ids = _permission_ids_for_keys(all_keys)
    result['unrestorable'] = sorted(all_keys - set(permission_ids))

    rows = _ensure_role_rows(present)
    _raw_delete(RolePermissionThrough.objects.filter(rolepermission_id__in=list(rows.values())))
    RolePermissionThrough.objects.bulk_create([
        RolePermissionThrough(rolepermission_id=rows[role_id], permission_id=permission_ids[key])
        for role_id in present if role_id in rows
        for key in state[str(role_id)]['permissions'] if key in permission_ids
    ], batch_size=_BATCH_SIZE, ignore_conflicts=True)
    return result


def _subject_keys(operation_row):
    snapshot = operation_row.snapshot or {}
    return (
        {f"user:{key}" for key in (snapshot.get('users') or {})}
        | {f"role:{key}" for key in (snapshot.get('roles') or {})}
    )


def find_conflicts(operation_row):
    """
    Later operations, still in effect, that touched any of the same subjects.

    An undo of an operation that itself came later cancels out with it — after
    "grant all, revoke all, undo the revoke", the state is exactly what the
    grant left behind, so undoing the grant must not be blocked by that undo.
    """
    mine = _subject_keys(operation_row)
    conflicts = []
    later = (
        PermissionBulkOperation.objects
        .filter(created_at__gt=operation_row.created_at, undone_at__isnull=True)
        .exclude(pk=operation_row.pk)
        .exclude(operation=PermissionBulkOperation.UNDO, undo_of__created_at__gt=operation_row.created_at)
        .order_by('created_at')
    )
    for other in later:
        if mine & _subject_keys(other):
            conflicts.append({
                'id': other.pk,
                'operation': other.operation,
                'created_at': _iso(other.created_at),
            })
    return conflicts


@transaction.atomic
def undo_operation(operation_row, actor=None, force=False):
    """
    Restore an operation's snapshot and record the undo as an operation of its own.

    Refuses when a later operation touched the same subjects, unless `force`:
    restoring an older snapshot would silently discard that later change too.
    """
    from authentication.models import HRMUser

    operation_row = PermissionBulkOperation.objects.select_for_update().get(pk=operation_row.pk)
    if operation_row.is_undone:
        raise BulkOperationError('This operation has already been undone.', status=409)

    conflicts = find_conflicts(operation_row)
    if conflicts and not force:
        raise BulkOperationError(
            f"{len(conflicts)} later operation(s) changed the same subjects. "
            "Undo those first, or force this undo to discard them as well.",
            status=409,
            details={'conflicts': conflicts},
        )

    snapshot = operation_row.snapshot or {}
    users_state = snapshot.get('users') or {}
    roles_state = snapshot.get('roles') or {}

    # Snapshot the present first, so the undo is itself reversible.
    current = {}
    if users_state:
        user_pks = []
        for key in users_state:
            try:
                user_pks.append(uuid.UUID(key))
            except ValueError:
                continue
        current.update(snapshot_users(list(HRMUser.objects.filter(pk__in=user_pks))))
    if roles_state:
        role_pks = [int(key) for key in roles_state if str(key).isdigit()]
        current.update(snapshot_roles(list(Role.objects.filter(pk__in=role_pks))))

    summary = {
        'subjects': len(users_state) + len(roles_state),
        'subject_names': (
            [state.get('username') for state in users_state.values()]
            + [state.get('name') for state in roles_state.values()]
        )[:25],
    }
    if users_state:
        summary['users'] = restore_users(users_state)
    if roles_state:
        summary['roles'] = restore_roles(roles_state)

    actor = actor if getattr(actor, 'is_authenticated', False) else None
    operation_row.undone_at = timezone.now()
    operation_row.undone_by = actor
    operation_row.save(update_fields=['undone_at', 'undone_by'])

    undo_row = PermissionBulkOperation.objects.create(
        operation=PermissionBulkOperation.UNDO,
        target_type=operation_row.target_type,
        target_all=operation_row.target_all,
        options={'undid': operation_row.pk, 'undid_operation': operation_row.operation, 'forced': bool(force)},
        snapshot=current,
        summary=summary,
        reason=f"Undo of operation #{operation_row.pk}",
        performed_by=actor,
        undo_of=operation_row,
    )
    schedule_cache_refresh()
    return undo_row
