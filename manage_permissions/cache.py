"""
Effective-permission cache.

Before this, every `@require_permission` ran 2-3 joined queries per
(feature, action) pair, on every request, with no caching at all — and the ERP
service cached its own decisions for 5-60 minutes with *no* invalidation path,
so a revocation could take that long to take effect.

Design:

  * One cache entry per (user, company): the user's entire effective permission
    set as `{"feature:action", ...}`, computed in one batch. A decorator check
    becomes set membership.

  * Invalidation is by a global version counter embedded in every key. Bumping
    it retires every entry at once — no key enumeration, no `delete_pattern`, no
    missed keys when a role change fans out to users we can't cheaply identify.
    Per-user deletion is still used for user-scoped changes, as it's cheaper.

  * The TTL is a backstop only. Correctness comes from the version.

The version is also exposed to other services (`permission-check/version/`) so
they can key their own caches by it and drop revocation latency from minutes to
seconds without needing guaranteed webhook delivery.
"""
import logging

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

CACHE_ENABLED = getattr(settings, 'PERMISSION_CACHE_ENABLED', True)
CACHE_TTL = getattr(settings, 'PERMISSION_CACHE_TTL', 900)

_VERSION_KEY = 'perm:version'
_VERSION_TTL = None  # never expires


def get_version():
    """
    Current global permission version. Created on first read.

    A cache flush resets this to 1, which is safe: every user key embeds the
    version, so old entries become unreachable rather than wrongly reused.
    """
    version = cache.get(_VERSION_KEY)
    if version is None:
        version = 1
        cache.set(_VERSION_KEY, version, _VERSION_TTL)
    return version


def bump_version():
    """
    Retire every cached permission set.

    Used for role/permission/feature-level changes, where the set of affected
    users is not cheaply knowable — a role edit can fan out to thousands.
    """
    try:
        version = cache.incr(_VERSION_KEY)
    except ValueError:
        # Key absent (evicted or never set) — seed it past 1 so any entry
        # written against the assumed-default 1 is not silently reused.
        cache.set(_VERSION_KEY, 2, _VERSION_TTL)
        version = 2
    _broadcast_version(version)
    return version


# Every notifications socket joins this group (notification/consumers.py).
VERSION_GROUP = 'perm_version'


def _broadcast_version(version):
    """
    Push the new version to every open browser tab over the notifications
    WebSocket, so tabs reload their permissions within a second instead of
    polling `permission-check/version/` (which, from every tab behind one
    office address, was steady traffic the host's abuse filter noticed).

    Best effort: the version is already bumped, and a channel-layer outage must
    not turn a saved permission edit into an error. The frontend's slow
    fallback poll catches up.
    """
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is None:
            return
        async_to_sync(layer.group_send)(
            VERSION_GROUP, {'type': 'permission_version', 'version': version},
        )
    except Exception:
        logger.exception("Permission version broadcast failed")


def user_key(user_id, company_id=None):
    return f"perm:v{get_version()}:u:{user_id}:c:{company_id or 'all'}"


def invalidate_user(user_id):
    """Drop one user's entries. Cheaper than a version bump for user-scoped edits."""
    version = get_version()
    # Company scope is part of the key and we don't know which variants exist;
    # delete_many over the shapes we write is enough, and the version bump is
    # the safety net for anything else.
    keys = [f"perm:v{version}:u:{user_id}:c:all"]
    try:
        from business_company.models import Company
        keys += [f"perm:v{version}:u:{user_id}:c:{cid}"
                 for cid in Company.objects.values_list('id', flat=True)]
    except Exception:
        logger.exception("Could not enumerate companies while invalidating user %s", user_id)
    cache.delete_many(keys)


INACTIVE_FILTER = Q(is_active=False) | Q(feature__is_active=False) | Q(action__is_active=False)


def inactive_pairs():
    """
    "feature:action" pairs that are switched off: the Permission, its Feature or
    its Action is inactive. Grants of these confer nothing.

    Deactivating used to be cosmetic — no permission path looked at is_active,
    so a switched-off role or permission kept working, even after logging in
    again. Permission is unique on (feature, action), so removing pairs is exact.
    """
    from .models import Permission
    return {
        f"{feature}:{action}"
        for feature, action in Permission.objects.filter(INACTIVE_FILTER)
        .values_list('feature__name', 'action__name')
        if feature and action
    }


def pair_is_active(feature_name, action_name):
    from .models import Permission
    return not Permission.objects.filter(
        INACTIVE_FILTER, feature__name=feature_name, action__name=action_name,
    ).exists()


def active_role_ids(role_ids):
    """The subset of `role_ids` whose Role is active."""
    from .models import Role
    return list(Role.objects.filter(id__in=list(role_ids), is_active=True).values_list('id', flat=True))


def seconds_until_next_change(user):
    """
    Seconds until one of the user's dated grants starts or ends, or None.

    A grant with a future effective_from (or an effective_to about to pass)
    changes the answer without any write, so no signal fires; the cache entry
    must not outlive that moment.
    """
    from django.db.models import Min
    from .models import UserPermission, UserRole

    now = timezone.now()
    upcoming = []
    for model in (UserPermission, UserRole):
        rows = model.objects.filter(user=user, is_active=True)
        upcoming.append(rows.filter(effective_from__gt=now).aggregate(m=Min('effective_from'))['m'])
        upcoming.append(rows.filter(effective_to__gte=now).aggregate(m=Min('effective_to'))['m'])
    upcoming = [moment for moment in upcoming if moment]
    if not upcoming:
        return None
    return max(1, int((min(upcoming) - now).total_seconds()) + 1)


def build_effective_set(user, company_id=None):
    """
    Compute a user's effective permissions as {"feature:action"}.

    Semantics are identical to the uncached path: a direct DENY beats a direct
    GRANT, which beats a role grant.
    """
    from .models import RolePermission, UserPermission, UserRole

    now = timezone.now()
    window = Q(effective_to__isnull=True) | Q(effective_to__gte=now)
    # Company scope is a property of the grant, not the Permission definition;
    # empty `companies` applies everywhere. See
    # `manage_permission_decorators._check_user_permission_uncached`.
    company_filter = (
        (Q(companies__isnull=True) | Q(companies__id=company_id)) if company_id else Q()
    )

    def pairs(queryset):
        return {
            f"{feature}:{action}"
            for feature, action in queryset.values_list(
                'permission__feature__name', 'permission__action__name'
            )
            if feature and action
        }

    direct = UserPermission.objects.filter(
        user=user, is_active=True, effective_from__lte=now,
    ).filter(window).filter(company_filter)

    denied = pairs(direct.filter(permission_type='DENY'))
    granted = pairs(direct.filter(permission_type='GRANT'))

    role_ids = active_role_ids(UserRole.objects.filter(
        user=user, is_active=True, effective_from__lte=now,
    ).filter(window).values_list('role__id', flat=True))

    role_granted = pairs(
        RolePermission.objects.filter(role__id__in=role_ids).filter(company_filter)
    )

    return (granted | role_granted) - denied - inactive_pairs()


def get_effective_set(user, company_id=None):
    """Cached `build_effective_set`."""
    if not CACHE_ENABLED:
        return build_effective_set(user, company_id)

    key = user_key(user.pk, company_id)
    cached = cache.get(key)
    if cached is not None:
        return cached

    effective = build_effective_set(user, company_id)
    # Sets round-trip fine through django-redis (pickled), but store a list for
    # backends with stricter serializers, and rebuild the set on read.
    ttl = CACHE_TTL
    next_change = seconds_until_next_change(user)
    if next_change is not None:
        ttl = min(ttl, next_change)
    cache.set(key, effective, ttl)
    return effective


def has_permission(user, feature_name, action_name, company_id=None):
    """Set-membership check replacing the per-pair query fan-out."""
    return f"{feature_name}:{action_name}" in get_effective_set(user, company_id)
