from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from employee.models import EmployeeBasicInformation

from .middleware import employee_status_cache_key
from .models import HRMUser


@receiver(post_save, sender=EmployeeBasicInformation)
@receiver(post_delete, sender=EmployeeBasicInformation)
def forget_employee_status(sender, instance, **kwargs):
    """Deactivating an employee must lock them out now, not when the cache expires."""
    key = employee_status_cache_key(instance.employee_id)
    cache.delete(key)
    # Again after commit, so a request that read the old row meanwhile cannot leave
    # the old status cached.
    transaction.on_commit(lambda: cache.delete(key))


@receiver(pre_save, sender=HRMUser)
def remember_access_flags(sender, instance, **kwargs):
    """Keep the stored block/active flags so post_save can see what changed,
    and never let a save lower auth_version."""
    if instance.pk is None or instance._state.adding:
        instance._previous_access_flags = None
        return
    stored = (
        HRMUser.objects.filter(pk=instance.pk)
        .values_list('is_blocked', 'is_active', 'auth_version').first()
    )
    if stored is None:
        instance._previous_access_flags = None
        return
    instance._previous_access_flags = stored[:2]
    # auth_version only ever goes up. An instance loaded before a revocation
    # and saved afterwards would otherwise write the old number back and
    # quietly bring the revoked tokens back to life.
    if (instance.auth_version or 0) < stored[2]:
        instance.auth_version = stored[2]


@receiver(post_save, sender=HRMUser)
def end_sessions_when_access_removed(sender, instance, created, **kwargs):
    """
    Blocking or deactivating a login ends every session it has, now.

    Without this a blocked user's tokens kept working until they expired: the
    DRF authenticator refuses a blocked user, but ERP's cached validation and
    the refresh token did not know.
    """
    previous = getattr(instance, '_previous_access_flags', None)
    if created or not previous:
        return
    was_blocked, was_active = previous
    if (instance.is_blocked and not was_blocked) or (was_active and not instance.is_active):
        from .session_security import bump_auth_version
        bump_auth_version(instance)
