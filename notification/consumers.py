import json
from django.core.serializers.json import DjangoJSONEncoder
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from .models import UserNotification
from .serializers import UserNotificationSerializer
from django.core.paginator import Paginator
from django.utils.dateparse import parse_date
from django.db.models import Q
from asgiref.sync import sync_to_async
from manage_permissions.cache import (
    VERSION_GROUP as PERMISSION_VERSION_GROUP,
    get_version as get_permission_version,
)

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
        # Permission changes are pushed here instead of polled (see
        # manage_permissions.cache._broadcast_version).
        await self.channel_layer.group_add(PERMISSION_VERSION_GROUP, self.channel_name)
        await self.accept()

        data = await self.get_notifications(user, page=1, page_size=20)
        await self.send(text_data=_dumps({"type": "initial", "notifications": data}))
        # The current version on every (re)connect, so a tab that was offline
        # while permissions changed catches up without polling.
        version = await sync_to_async(get_permission_version)()
        await self.send(text_data=_dumps({"type": "permission_version", "version": version}))

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)
            await self.channel_layer.group_discard(PERMISSION_VERSION_GROUP, self.channel_name)

    async def permission_version(self, event):
        await self.send(text_data=_dumps({"type": "permission_version", "version": event["version"]}))

    async def receive(self, text_data):
        payload = json.loads(text_data)
        action = payload.get("action")

        # Client heartbeat: keeps Cloudflare from closing an idle socket, which
        # made every open tab reconnect (and fetch a new ws-ticket) every ~100s.
        if action == "ping":
            await self.send(text_data=_dumps({"type": "pong"}))
            return

        try:
            page = max(int(payload.get("page", 1)), 1)
            page_size = min(max(int(payload.get("page_size", 20)), 1), 100)
        except (TypeError, ValueError):
            page = 1
            page_size = 20
        start_date = payload.get("start_date")
        end_date = payload.get("end_date")
        unread_only = payload.get("unread_only", False)
        unread_first = payload.get("unread_first", False)
        search = (payload.get("search") or "").strip()

        if action == "fetch-notifications":
            data = await self.get_notifications(
                self.scope["user"],
                unread_only=unread_only,
                page=page,
                page_size=page_size,
                start_date=start_date,
                end_date=end_date,
                search=search,
                unread_first=unread_first,
            )

            await self.send(text_data=_dumps({
                "type": "notifications",
                "notifications": data
            }))

    async def send_notification(self, event):
        await self.send(text_data=_dumps({
            "type": "new_notification",
            "notification": event["notification"],
        }))

    @database_sync_to_async
    def get_notifications(self,user,unread_only=False,page=1,page_size=20,start_date=None,end_date=None,search=None,unread_first=False):
        qs = (
            UserNotification.objects
            .filter(notification_to=user)
            .select_related("notification")
        )
        unread_count = qs.filter(read=False).count()
        if unread_first:
            qs = qs.order_by("read", "-created_at")
        else:
            qs = qs.order_by("-created_at")

        if unread_only:
            qs = qs.filter(read=False)

        if start_date:
            start_date = parse_date(start_date)
            if start_date:
                qs = qs.filter(created_at__date__gte=start_date)

        if end_date:
            end_date = parse_date(end_date)
            if end_date:
                qs = qs.filter(created_at__date__lte=end_date)

        if search:
            qs = qs.filter(
                Q(notification__title__icontains=search) |
                Q(notification__description__icontains=search) |
                Q(notification__notification_type__icontains=search)
            )

        paginator = Paginator(qs, page_size)
        page_obj = paginator.get_page(page)

        return {
            "count": paginator.count,
            "unread_count":unread_count,
            "total_pages": paginator.num_pages,
            "current_page": page_obj.number,
            "page_size": page_size,
            "next": page_obj.next_page_number()
                if page_obj.has_next() else None,
            "previous": page_obj.previous_page_number()
                if page_obj.has_previous() else None,
            "results": UserNotificationSerializer(
                page_obj.object_list,
                many=True
            ).data,
        }