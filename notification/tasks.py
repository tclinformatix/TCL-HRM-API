from celery import shared_task
from datetime import timedelta
from django.utils import timezone

from .models import FCMDevice
from .utils.service import notification_service


@shared_task(ignore_result=True)
def send_push_notification_task(user_notification_id):
    """Push one user notification to all of its recipient's active devices."""
    return notification_service.deliver_push(user_notification_id)


@shared_task(ignore_result=True)
def purge_inactive_fcm_devices(days=30):
    """
    Drop device tokens not seen for `days` days: switched off, or still on but
    stale (FCM treats an install that hasn't connected for a month as
    inactive, and an Android one expires after 270 days).
    """
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = FCMDevice.objects.filter(updated_at__lt=cutoff).delete()
    return deleted
