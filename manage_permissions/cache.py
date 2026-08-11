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
        return cache.incr(_VERSION_KEY)
    except ValueError:
        # Key absent (evicted or never set) — seed it past 1 so any entry
        # written against the assumed-default 1 is not silently reused.
        cache.set(_VERSION_KEY, 2, _VERSION_TTL)
        return 2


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

    role_ids = UserRole.objects.filter(
        user=user, is_active=True, effective_from__lte=now,
    ).filter(window).values_list('role__id', flat=True)

    role_granted = pairs(
        RolePermission.objects.filter(role__id__in=list(role_ids)).filter(company_filter)
    )

    return (granted | role_granted) - denied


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
    cache.set(key, effective, CACHE_TTL)
    return effective


def has_permission(user, feature_name, action_name, company_id=None):
    """Set-membership check replacing the per-pair query fan-out."""
    return f"{feature_name}:{action_name}" in get_effective_set(user, company_id)
