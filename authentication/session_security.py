"""
Session security for HRM logins: which tokens are still good, and how often
someone may knock.

Tokens
------
Every token pair carries two extra claims:

* ``sid`` — one id per login, kept through every refresh of that login. Logout
  puts it on a denylist, which ends that login everywhere at once: the access
  token stops working here, refresh is refused, and ERP (which caches its
  answers per ``sid``) drops its copy.
* ``auth_version`` — the user's ``HRMUser.auth_version`` when the login began.
  Changing or resetting the password, blocking or deactivating the user bumps
  the number, which retires every login the user has.

A token without the claims (issued before this module existed) is treated as
``auth_version`` 0 with no ``sid``, so existing sessions keep working until the
first bump or until they expire.

Rate limits
-----------
Fixed-window counters in the cache. They fail open: if the cache is down the
request goes through, since refusing every login would be worse.
"""

import hashlib
import hmac
import logging
import secrets
import uuid
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone
from rest_framework import exceptions
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

logger = logging.getLogger(__name__)

SID_CLAIM = 'sid'
AUTH_VERSION_CLAIM = 'auth_version'
SCOPE_CLAIM = 'scope'
# A token that may only be used to change a default password.
PASSWORD_CHANGE_SCOPE = 'password_change'

REVOKED_SID_KEY = 'auth:revoked_sid:{}'

MAX_CODE_ATTEMPTS = 5
CODE_LIFETIME_MINUTES = 60


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

def new_session_id():
    return uuid.uuid4().hex


def issue_tokens(user, sid=None):
    """A refresh token (and, through it, an access token) for a fresh login."""
    refresh = RefreshToken.for_user(user)
    refresh[SID_CLAIM] = sid or new_session_id()
    refresh[AUTH_VERSION_CLAIM] = user.auth_version
    # For the frontend's menu/guards only (signed, so it cannot be edited the way
    # a localStorage flag could). The server never trusts this claim: every
    # check re-reads the user.
    refresh['super_user'] = bool(user.is_superuser)
    return refresh


def issue_password_change_token(user):
    """
    A short-lived access token that only the change-password endpoint accepts.

    Returned instead of a normal login while the account still has its default
    password. There is no refresh token: if it lapses, the user logs in again.
    """
    token = AccessToken.for_user(user)
    token.set_exp(lifetime=timezone.timedelta(minutes=10))
    token[SCOPE_CLAIM] = PASSWORD_CHANGE_SCOPE
    token[SID_CLAIM] = new_session_id()
    token[AUTH_VERSION_CLAIM] = user.auth_version
    return token


# How long a rotated-out refresh token may still be exchanged for its successor.
ROTATED_REFRESH_KEY = 'auth:rotated_refresh:{}'
ROTATION_GRACE_SECONDS = 60


def remember_rotation(old_refresh, new_refresh):
    """
    Record which token replaced ``old_refresh``, for ROTATION_GRACE_SECONDS.

    Refresh rotation blacklists the old token, but every tab of a browser
    shares the one cookie: two tabs (or a retry whose first answer was lost)
    that refresh together both send the old token, and the second used to be
    refused, which signed out every tab. Within the grace window the second
    caller gets the successor instead.
    """
    try:
        jti = old_refresh[jwt_settings.JTI_CLAIM]
        cache.set(ROTATED_REFRESH_KEY.format(jti), str(new_refresh), ROTATION_GRACE_SECONDS)
    except Exception:
        logger.warning("Could not record refresh rotation", exc_info=True)


def rotation_successor(raw_refresh, max_hops=3):
    """
    The live refresh token that ``raw_refresh`` was recently rotated into, or
    None. The signature and expiry of ``raw_refresh`` are verified first, so an
    unsigned or expired token never reaches the cache.
    """
    from rest_framework_simplejwt.state import token_backend

    current = raw_refresh
    for _ in range(max_hops):
        try:
            payload = token_backend.decode(current, verify=True)
        except Exception:
            return None
        if payload.get(jwt_settings.TOKEN_TYPE_CLAIM) != 'refresh':
            return None
        try:
            successor = cache.get(ROTATED_REFRESH_KEY.format(payload.get(jwt_settings.JTI_CLAIM)))
        except Exception:
            return None
        if not successor:
            return None
        try:
            return RefreshToken(successor)
        except Exception:
            # Rotated again since; follow the chain.
            current = successor
    return None


def _refresh_lifetime_seconds():
    return int(jwt_settings.REFRESH_TOKEN_LIFETIME.total_seconds())


def revoke_session(sid):
    """Deny every token of one login until the longest of them has expired."""
    if not sid:
        return
    try:
        cache.set(REVOKED_SID_KEY.format(sid), 1, _refresh_lifetime_seconds())
    except Exception:
        logger.error("Could not record revoked session %s", sid, exc_info=True)


def is_session_revoked(sid):
    if not sid:
        return False
    try:
        return bool(cache.get(REVOKED_SID_KEY.format(sid)))
    except Exception:
        # Revocation still happens through blacklisting and auth_version; only
        # the logout-of-this-login check is lost while the cache is down.
        logger.warning("Revoked-session check unavailable", exc_info=True)
        return False


def bump_auth_version(user):
    """Retire every token the user holds."""
    type(user).objects.filter(pk=user.pk).update(auth_version=F('auth_version') + 1)
    user.refresh_from_db(fields=['auth_version'])
    invalidate_user_caches(user)
    # No login is left, so no device should get this account's pushes.
    from notification.utils.devices import deactivate_for_user
    deactivate_for_user(user)


def invalidate_user_caches(user):
    """Drop what other layers cached about this user's identity and grants."""
    try:
        from manage_permissions import cache as permission_cache
        permission_cache.invalidate_user(user.pk)
    except Exception:
        logger.warning("Permission cache invalidation failed for %s", user.pk, exc_info=True)


def token_rejection_reason(user, token):
    """
    Why this token must not be honoured for this user, or None if it is fine.

    Shared by the DRF authenticator, the refresh endpoint and the service
    validate-token endpoint, so the three cannot drift apart.
    """
    if not user.is_active:
        return 'user_inactive'
    if getattr(user, 'is_blocked', False):
        return 'user_blocked'
    if int(token.get(AUTH_VERSION_CLAIM, 0) or 0) != user.auth_version:
        return 'token_revoked'
    if is_session_revoked(token.get(SID_CLAIM)):
        return 'session_revoked'
    return None


class HRMJWTAuthentication(JWTAuthentication):
    """
    simplejwt's authenticator plus the checks above.

    A password-change token is refused everywhere except the endpoints listed in
    ``PASSWORD_CHANGE_ALLOWED_PATHS``.
    """

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        reason = token_rejection_reason(user, validated_token)
        if reason:
            raise exceptions.AuthenticationFailed(
                'Your session has ended. Please sign in again.', code=reason,
            )
        return user

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, token = result
        if token.get(SCOPE_CLAIM) == PASSWORD_CHANGE_SCOPE:
            allowed = getattr(settings, 'PASSWORD_CHANGE_ALLOWED_PATHS', ())
            if request.path not in allowed:
                raise exceptions.PermissionDenied(
                    'You must change your password before continuing.',
                    code='password_change_required',
                )
        return user, token


# ---------------------------------------------------------------------------
# Refresh-token cookie
# ---------------------------------------------------------------------------

def refresh_cookie_name():
    return getattr(settings, 'AUTH_REFRESH_COOKIE_NAME', 'hrm_refresh')


def set_refresh_cookie(response, refresh_token):
    response.set_cookie(
        refresh_cookie_name(),
        str(refresh_token),
        max_age=_refresh_lifetime_seconds(),
        httponly=True,
        secure=getattr(settings, 'AUTH_REFRESH_COOKIE_SECURE', True),
        samesite=getattr(settings, 'AUTH_REFRESH_COOKIE_SAMESITE', 'Lax'),
        path=getattr(settings, 'AUTH_REFRESH_COOKIE_PATH', '/api/auth/'),
        domain=getattr(settings, 'AUTH_REFRESH_COOKIE_DOMAIN', None),
    )


def clear_refresh_cookie(response):
    response.delete_cookie(
        refresh_cookie_name(),
        path=getattr(settings, 'AUTH_REFRESH_COOKIE_PATH', '/api/auth/'),
        domain=getattr(settings, 'AUTH_REFRESH_COOKIE_DOMAIN', None),
        samesite=getattr(settings, 'AUTH_REFRESH_COOKIE_SAMESITE', 'Lax'),
    )


def refresh_token_from_request(request):
    """The refresh token from the HttpOnly cookie, or from the body while the
    old frontend (which keeps it in storage) is still deployed."""
    token = request.COOKIES.get(refresh_cookie_name())
    if token:
        return token
    if getattr(settings, 'AUTH_ACCEPT_REFRESH_IN_BODY', True):
        return request.data.get('refresh')
    return None


def token_payload(refresh, extra=None):
    """Response body for a login or refresh; the refresh token itself goes in
    the cookie and is echoed here only during the frontend transition."""
    body = {'access': str(refresh.access_token)}
    if getattr(settings, 'AUTH_RETURN_REFRESH_IN_BODY', True):
        body['refresh'] = str(refresh)
    if extra:
        body.update(extra)
    return body


def cookie_request_is_same_origin(request):
    """
    CSRF guard for the endpoints that act on the refresh cookie.

    A cross-site form cannot set a custom header, and a cross-origin script
    that tries is stopped by CORS preflight, so requiring one is enough. The
    Origin, when sent, must also be one we serve.
    """
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return False
    origin = request.headers.get('Origin')
    if not origin:
        return True
    allowed = set(
        getattr(settings, 'AUTH_TRUSTED_ORIGINS', None)
        or getattr(settings, 'CORS_ALLOWED_ORIGINS', None)
        or []
    )
    return not allowed or origin in allowed or _origin_is_same_host(request, origin)


def _origin_is_same_host(request, origin):
    """
    True when the page is served from this API's own host on another port
    (frontend :3000, API :8000). That is the same site, the only place a
    SameSite cookie is sent from anyway.

    Without this, the allowlist had to name every address a dev machine is
    reached by; when its LAN IP changed, every refresh from the new address was
    refused as cross-site and the user was signed out on each token expiry.
    """
    try:
        origin_host = urlsplit(origin).hostname
        request_host = urlsplit(f'//{request.get_host()}').hostname
    except Exception:
        return False
    return bool(origin_host) and origin_host == request_host


# ---------------------------------------------------------------------------
# Rate limits
# ---------------------------------------------------------------------------

def _limits_enabled():
    return getattr(settings, 'AUTH_RATE_LIMITS_ENABLED', True)


def _limit_key(scope, key):
    digest = hashlib.sha256(str(key).lower().encode('utf-8')).hexdigest()
    return f"auth_rl:{scope}:{digest}"


def rate_limit_exceeded(scope, key, limit, window):
    """Count one attempt; True when this attempt is over the limit."""
    if not _limits_enabled() or not key:
        return False
    cache_key = _limit_key(scope, key)
    try:
        cache.add(cache_key, 0, window)
        count = cache.incr(cache_key)
    except Exception:
        logger.warning("Rate limit cache unavailable for %s", scope, exc_info=True)
        return False
    return count > limit


def limit_reached(scope, key, limit):
    """True if earlier attempts already used up the limit (does not count one)."""
    if not _limits_enabled() or not key:
        return False
    try:
        return (cache.get(_limit_key(scope, key)) or 0) >= limit
    except Exception:
        return False


def clear_limit(scope, key):
    if not key:
        return
    try:
        cache.delete(_limit_key(scope, key))
    except Exception:
        pass


def auth_limit(name):
    """(limit, window_seconds) for one named limit, overridable in settings."""
    defaults = {
        # Every login attempt from one IP. Generous: an office behind one NAT
        # logs in all at once in the morning.
        'login_ip': (60, 60),
        # Failed passwords for one identifier; the lockout.
        'login_failures': (10, 15 * 60),
        # Code checks (verify email, reset confirm) from one IP.
        'code_ip': (20, 15 * 60),
        # Emails we send on someone's behalf (reset, resend verification).
        'email_ip': (10, 60 * 60),
        'email_identifier': (3, 60 * 60),
        'refresh_ip': (120, 60),
    }
    configured = getattr(settings, 'AUTH_RATE_LIMITS', {}) or {}
    return configured.get(name, defaults[name])


def too_many_requests(message='Too many attempts. Please wait and try again.'):
    from rest_framework.response import Response
    from rest_framework import status
    return Response({'error': message}, status=status.HTTP_429_TOO_MANY_REQUESTS)


# ---------------------------------------------------------------------------
# One-time codes
# ---------------------------------------------------------------------------

def generate_code(user, purpose):
    """
    A fresh 6-digit code for one purpose; earlier unused codes for the same
    purpose stop working, so only the newest email is valid.
    """
    from .models import VerificationCode

    VerificationCode.objects.filter(
        user=user, is_used=False, purpose__in=(purpose, VerificationCode.PURPOSE_LEGACY),
    ).update(is_used=True)
    code = f"{secrets.randbelow(1_000_000):06d}"
    VerificationCode.objects.create(
        user=user,
        code=code,
        purpose=purpose,
        expires_at=timezone.now() + timezone.timedelta(minutes=CODE_LIFETIME_MINUTES),
    )
    return code


def consume_code(user, code, purpose):
    """
    True if ``code`` is the user's current code for ``purpose``; it is then used up.

    Each wrong guess counts against the current code, which is burnt after
    MAX_CODE_ATTEMPTS, so six digits cannot be walked through.
    """
    from .models import VerificationCode

    current = (
        VerificationCode.objects
        .filter(
            user=user, is_used=False, expires_at__gt=timezone.now(),
            purpose__in=(purpose, VerificationCode.PURPOSE_LEGACY),
        )
        .order_by('-created_at')
        .first()
    )
    if current is None:
        return False

    if hmac.compare_digest(str(current.code), str(code or '')):
        current.is_used = True
        current.save(update_fields=['is_used'])
        return True

    current.attempts = F('attempts') + 1
    current.save(update_fields=['attempts'])
    current.refresh_from_db(fields=['attempts'])
    if current.attempts >= MAX_CODE_ATTEMPTS:
        current.is_used = True
        current.save(update_fields=['is_used'])
    return False


# ---------------------------------------------------------------------------
# Default passwords
# ---------------------------------------------------------------------------

def default_password_for(employee):
    """The initial password new accounts get: ``{company prefix}@{employee id}``."""
    return f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"


def set_default_password(user, employee):
    """Give a new account its initial password and require it to be changed."""
    user.set_password(default_password_for(employee))
    user.must_change_password = True
