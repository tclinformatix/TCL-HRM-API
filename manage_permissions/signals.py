"""
Cache invalidation for permission changes.

Every write that can alter someone's effective access must retire the cached
sets, or a revocation silently doesn't take effect. Two strategies:

  * User-scoped models (UserPermission, UserRole, UserExtendedPermission) →
    invalidate that user here, and bump the version for ERP's sake.
  * Everything else (Feature, Permission, Role, RolePermission,
    RoleExtendedPermission) → bump the global version. A single role edit can
    fan out to thousands of users; enumerating them on every save is worse than
    retiring the whole cache, which is one INCR.

All handlers run through `transaction.on_commit` so a rolled-back transaction
never invalidates, and so the bump lands after the write is visible to other
connections.
"""
import logging

from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from .cache import bump_version, invalidate_user
from .models import (
    Feature,
    Permission,
    Role,
    RoleExtentededPermission,
    RolePermission,
    UserExtentededPermission,
    UserPermission,
    UserRole,
)

logger = logging.getLogger(__name__)

GLOBAL_MODELS = (Feature, Permission, Role, RolePermission, RoleExtentededPermission)
USER_MODELS = (UserPermission, UserRole, UserExtentededPermission)


def _on_commit(func):
    try:
        transaction.on_commit(func)
    except Exception:
        logger.exception("Failed to schedule permission cache invalidation")


@receiver(post_save)
@receiver(post_delete)
def _invalidate_on_write(sender, instance, **kwargs):
    if sender in GLOBAL_MODELS:
        _on_commit(bump_version)
    elif sender in USER_MODELS:
        user_id = getattr(instance, 'user_id', None)
        if user_id:
            _on_commit(lambda: invalidate_user(user_id))
        # Also bump: ERP keys its own cache on the version only, so without it
        # a change to one user's grants kept serving the old answer there for
        # the cache TTL (or an hour, from its fallback copy). These edits are
        # rare enough that retiring every entry costs nothing noticeable.
        _on_commit(bump_version)


@receiver(m2m_changed)
def _invalidate_on_m2m(sender, instance, action, **kwargs):
    # Only the mutating half of the signal matters; pre_* would invalidate
    # before the change is visible.
    if action not in {'post_add', 'post_remove', 'post_clear'}:
        return

    model = type(instance)
    if model in GLOBAL_MODELS:
        _on_commit(bump_version)
    elif model in USER_MODELS:
        user_id = getattr(instance, 'user_id', None)
        if user_id:
            _on_commit(lambda: invalidate_user(user_id))
        _on_commit(bump_version)  # see _invalidate_on_write
