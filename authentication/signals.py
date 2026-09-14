from django.core.cache import cache
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from employee.models import EmployeeBasicInformation

from .middleware import employee_status_cache_key


@receiver(post_save, sender=EmployeeBasicInformation)
@receiver(post_delete, sender=EmployeeBasicInformation)
def forget_employee_status(sender, instance, **kwargs):
    """Deactivating an employee must lock them out now, not when the cache expires."""
    key = employee_status_cache_key(instance.employee_id)
    cache.delete(key)
    # Again after commit, so a request that read the old row meanwhile cannot leave
    # the old status cached.
    transaction.on_commit(lambda: cache.delete(key))
