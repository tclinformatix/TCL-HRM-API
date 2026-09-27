"""
Authenticate WebSocket connections.

Browsers cannot put an Authorization header on a WebSocket, so the credential
has to travel in the URL, where proxies and servers log it. The frontend now
sends a single-use ticket instead of its JWT: it is fetched just before
connecting (``POST /api/auth/ws-ticket/``), lives for a minute and is deleted
on first use, so a logged URL is worthless.

``?token=<access token>`` is still accepted while older frontends are
deployed. Either way the user must pass the same checks as an HTTP request:
active, not blocked, employed, and the login not logged out or revoked.
"""

import secrets
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.middleware import BaseMiddleware
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from rest_framework_simplejwt.tokens import AccessToken

User = get_user_model()

WS_TICKET_KEY = 'ws_ticket:{}'
WS_TICKET_TTL_SECONDS = 60


def issue_ws_ticket(user, token):
    """A one-minute, single-use ticket standing in for ``token`` on a WebSocket URL."""
    ticket = secrets.token_urlsafe(32)
    cache.set(WS_TICKET_KEY.format(ticket), {'token': str(token)}, WS_TICKET_TTL_SECONDS)
    return ticket


def _redeem_ticket(ticket):
    key = WS_TICKET_KEY.format(ticket)
    data = cache.get(key)
    if data is None:
        return None
    cache.delete(key)
    return data.get('token')


def _user_for_token(token_key):
    from authentication.session_security import (
        PASSWORD_CHANGE_SCOPE, SCOPE_CLAIM, token_rejection_reason,
    )
    from authentication.views import employee_is_active

    try:
        token = AccessToken(token_key)
    except Exception:
        return AnonymousUser()
    if token.get(SCOPE_CLAIM) == PASSWORD_CHANGE_SCOPE:
        return AnonymousUser()
    user = User.objects.filter(id=token.get('user_id')).first()
    if user is None or token_rejection_reason(user, token) or not employee_is_active(user):
        return AnonymousUser()
    return user


@database_sync_to_async
def get_user_from_credentials(ticket, token_key):
    if ticket:
        token_key = _redeem_ticket(ticket)
    if not token_key:
        return AnonymousUser()
    return _user_for_token(token_key)


def _origin_allowed(scope):
    """With CORS_ALLOWED_ORIGINS configured, only those sites may open a socket."""
    allowed = getattr(settings, 'CORS_ALLOWED_ORIGINS', None) or []
    if not allowed or getattr(settings, 'CORS_ALLOW_ALL_ORIGINS', False):
        return True
    headers = dict(scope.get('headers') or [])
    origin = headers.get(b'origin', b'').decode('latin-1')
    return not origin or origin in allowed


class JWTAuthMiddleware(BaseMiddleware):
    async def __call__(self, scope, receive, send):
        if not _origin_allowed(scope):
            scope["user"] = AnonymousUser()
            return await super().__call__(scope, receive, send)

        params = parse_qs(scope.get("query_string", b"").decode())
        ticket = params.get("ticket", [None])[0]
        token_key = params.get("token", [None])[0]
        if ticket or token_key:
            scope["user"] = await get_user_from_credentials(ticket, token_key)
        else:
            scope["user"] = AnonymousUser()
        return await super().__call__(scope, receive, send)
