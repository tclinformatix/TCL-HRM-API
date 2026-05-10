import json
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.core.serializers.json import DjangoJSONEncoder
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
    # Convert to plain dict so msgpack can serialize it (UUIDs → strings)
    data = json.loads(json.dumps(UserNotificationSerializer(instance).data, cls=DjangoJSONEncoder))

    async_to_sync(channel_layer.group_send)(
        group_name,
        {"type": "send_notification", "notification": data},
    )
