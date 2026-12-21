"""
FCM devices, tied to login sessions.

A device is registered when the client logs in (its FID rides along in the
login body, or in a later token refresh) and is switched off when that
login's session ends: logout, password change, or any revocation of every
session the user holds.

Devices are addressed by Firebase Installation ID (`fid`), as delivered by the
client's FirebaseMessaging register()/onRegistered(). Registration tokens
(`fcm_token`, from the deprecated getToken()/onNewToken()) are not accepted.
Only send `fid` from onRegistered(): an FID read straight from Firebase
Installations is not registered for messaging.
"""
import logging

from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.settings import api_settings as jwt_settings

from ..models import FCMDevice

logger = logging.getLogger(__name__)

DEVICE_FIELDS = ('fid', 'device_type', 'device_id', 'device_name', 'app_version')
VALID_DEVICE_TYPES = {choice for choice, _ in FCMDevice.DEVICE_TYPES}


def _clean(value, max_length):
    if value is None:
        return None
    value = str(value).strip()
    return value[:max_length] or None


def device_payload(data):
    """The device fields a client sent with a login or refresh, if any."""
    if not hasattr(data, 'get'):
        return {}
    return {field: data.get(field) for field in DEVICE_FIELDS if data.get(field) not in (None, '')}


def has_push_target(device):
    """True when a device payload carries an FID FCM can send to."""
    return bool(device.get('fid'))


def register_device(user, sid, *, fid=None, device_type=None, device_id=None,
                    device_name=None, app_version=None, active=True):
    """
    Record `fid` as one of `user`'s devices, under login session `sid`.

    Never raises: a malformed device payload must not break the login it came
    with. Returns the device, or None when nothing was registered.
    """
    fid = _clean(fid, 255)
    if not fid or user is None:
        return None

    device_type = (_clean(device_type, 10) or '').lower()
    if device_type not in VALID_DEVICE_TYPES:
        logger.info("FID ignored for user %s: invalid device_type %r", user.pk, device_type)
        return None

    device_id = _clean(device_id, 255) or fid
    sid = _clean(sid, 64)
    try:
        with transaction.atomic():
            if sid:
                # One login session is one client: an FID it registered
                # before (the FID was reset) is superseded.
                FCMDevice.objects.filter(sid=sid, is_active=True) \
                    .exclude(fid=fid).update(is_active=False)
            if device_id:
                # Same install, new FID: the old one is dead.
                FCMDevice.objects.filter(user=user, device_id=device_id, is_active=True) \
                    .exclude(fid=fid).update(is_active=False)
            # An FID belongs to one install; on a shared phone it moves to
            # whoever logged in last.
            device, _ = FCMDevice.objects.update_or_create(
                fid=fid,
                defaults={
                    'user': user,
                    'sid': sid,
                    'device_type': device_type,
                    'device_id': device_id,
                    'device_name': _clean(device_name, 255),
                    'app_version': _clean(app_version, 50),
                    'is_active': active,
                },
            )
        return device
    except Exception:
        logger.exception("Failed to register FCM device for user %s", user.pk)
        return None


def deactivate_for_sessions(sids):
    """Switch off the devices registered under these login sessions."""
    sids = [sid for sid in (sids or []) if sid]
    if not sids:
        return 0
    try:
        return FCMDevice.objects.filter(sid__in=sids, is_active=True).update(is_active=False)
    except Exception:
        logger.exception("Failed to deactivate FCM devices for sessions")
        return 0


def deactivate_for_user(user):
    """Switch off every device the user has: all of their sessions ended."""
    try:
        return FCMDevice.objects.filter(user_id=user.pk, is_active=True).update(is_active=False)
    except Exception:
        logger.exception("Failed to deactivate FCM devices for user %s", getattr(user, 'pk', None))
        return 0


def touch_session(sid):
    """The session behind these devices was just refreshed: it is still alive."""
    if not sid:
        return 0
    try:
        return FCMDevice.objects.filter(sid=sid, is_active=True).update(updated_at=timezone.now())
    except Exception:
        logger.exception("Failed to touch FCM devices for a session")
        return 0


def live_device_cutoff():
    """
    Devices last seen before this belong to sessions that can no longer have
    been refreshed (the refresh token outlives no idle period longer than its
    lifetime), i.e. the user is logged out there without having logged out.
    """
    return timezone.now() - jwt_settings.REFRESH_TOKEN_LIFETIME


def move_session(old_sid, new_sid):
    """
    The device behind `old_sid` continues as `new_sid` (password change hands
    the same client fresh tokens), and is switched back on.
    """
    if not old_sid or not new_sid:
        return 0
    try:
        return FCMDevice.objects.filter(sid=old_sid).update(sid=new_sid, is_active=True)
    except Exception:
        logger.exception("Failed to move FCM devices to a new session")
        return 0
