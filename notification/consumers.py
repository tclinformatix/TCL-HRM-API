import json
from django.core.serializers.json import DjangoJSONEncoder
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from .models import UserNotification
from .serializers import UserNotificationSerializer


def _dumps(data):
    return json.dumps(data, cls=DjangoJSONEncoder)


class NotificationConsumer(AsyncWebsocketConsumer):

    async def connect(self):
        user = self.scope["user"]
        if user.is_anonymous:
            await self.close()
            return

        self.group_name = f"notifications_{user.id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        data = await self.get_unread_notifications(user)
        await self.send(text_data=_dumps({"type": "initial", "notifications": data}))

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data):
        payload = json.loads(text_data)
        action = payload.get("action")

        if action == "fetch_all":
            data = await self.get_all_notifications(self.scope["user"])
            await self.send(text_data=_dumps({"type": "all_notifications", "notifications": data}))

        elif action == "fetch_unread":
            data = await self.get_unread_notifications(self.scope["user"])
            await self.send(text_data=_dumps({"type": "unread_notifications", "notifications": data}))

    async def send_notification(self, event):
        await self.send(text_data=_dumps({
            "type": "new_notification",
            "notification": event["notification"],
        }))

    @database_sync_to_async
    def get_unread_notifications(self, user):
        qs = UserNotification.objects.filter(notification_to=user, read=False).select_related("notification")
        return UserNotificationSerializer(qs, many=True).data

    @database_sync_to_async
    def get_all_notifications(self, user):
        qs = UserNotification.objects.filter(notification_to=user).select_related("notification")
        return UserNotificationSerializer(qs, many=True).data
