from django.db.models.signals import post_save
from django.dispatch import receiver
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from .models import UserNotification
from .serializers import UserNotificationSerializer


@receiver(post_save, sender=UserNotification)
def notify_user_on_new_notification(sender, instance, created, **kwargs):
    if not created:
        return

    channel_layer = get_channel_layer()
    group_name = f"notifications_{instance.notification_to_id}"
    data = UserNotificationSerializer(instance).data

    async_to_sync(channel_layer.group_send)(
        group_name,
        {"type": "send_notification", "notification": data},
    )
