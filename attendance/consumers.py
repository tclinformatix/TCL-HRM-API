"""
Live attendance updates over the websocket that already exists for notifications.

The recompute task broadcasts to ``attendance_company_<id>`` after every rebuild. Without
a consumer joining that group the broadcast goes nowhere, so this is the half that makes
the 60-second poll visible to a user without a page reload.

Deliberately thin: the event carries only the company and the dates that changed, never
attendance data itself. The client re-fetches through the normal REST endpoint, which
already applies that user's permission and location scoping - pushing rows down the socket
would mean re-implementing those checks here and risk leaking another location's data.
"""

import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.core.serializers.json import DjangoJSONEncoder


def _dumps(data):
    return json.dumps(data, cls=DjangoJSONEncoder)


class AttendanceConsumer(AsyncWebsocketConsumer):
    """
    Subscribes a user to attendance changes for the companies they can see.

    Connect to ``ws/attendance/``. Messages are
    ``{"type": "attendance.updated", "company_id": "...", "dates": ["2026-09-01", ...]}``;
    treat one as "refetch the attendance list if you are showing one of those dates".
    """

    async def connect(self):
        user = self.scope.get("user")
        if user is None or user.is_anonymous:
            await self.close()
            return

        self.group_names = [
            f"attendance_company_{company_id}"
            for company_id in await self.get_company_ids(user)
        ]
        if not self.group_names:
            # Authenticated but scoped to no company - nothing to subscribe to.
            await self.close()
            return

        for group in self.group_names:
            await self.channel_layer.group_add(group, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        for group in getattr(self, "group_names", []):
            await self.channel_layer.group_discard(group, self.channel_name)

    async def attendance_updated(self, event):
        """Handles the ``attendance.updated`` type sent by the recompute task."""
        await self.send(text_data=_dumps({
            "type": "attendance.updated",
            "company_id": event.get("company_id"),
            "dates": event.get("dates", []),
        }))

    @database_sync_to_async
    def get_company_ids(self, user):
        """
        Companies this user may watch.

        Uses the same helper the REST layer scopes by, so a socket can never surface a
        company the user's own endpoints would refuse.
        """
        from system_manager.utils.private_user_data import PrivateUserData

        try:
            companies, _locations = PrivateUserData._get_user_company_and_location_by_username(
                user.username
            )
            return [str(company.pk) for company in companies]
        except Exception:
            return []
