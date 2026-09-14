"""
HRM -> ERP webhook delivery.

Single place that builds the signed envelope and POSTs it to the ERP webhook.
Used by the outbox delivery Celery task. The wire format (HMAC scheme +
envelope) is kept byte-for-byte compatible with what ERP's ``ServiceAuthentication``
verifies, so this must remain the only producer of the request body.
"""

import hashlib
import hmac
import json
import logging
import threading
import time

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Bumped when the envelope shape changes so ERP can branch on it.
SCHEMA_VERSION = 1

# Delivery timeout (seconds) for the outbound POST to ERP.
DELIVERY_TIMEOUT = 10

# A batch carries up to a few hundred events; ERP only validates and queues them.
BATCH_DELIVERY_TIMEOUT = 30

_local = threading.local()


def _session():
    """Keep-alive session per worker thread, instead of a new connection per event."""
    session = getattr(_local, 'session', None)
    if session is None:
        session = _local.session = requests.Session()
    return session


def batch_webhook_url(webhook_url):
    """ERP's batch receiver sits under the single-event webhook path."""
    return webhook_url.rstrip('/') + '/batch/'


def build_envelope(entity_type, entity_id, action, data):
    """Assemble the webhook envelope ERP expects (with a schema version)."""
    return {
        'schema_version': SCHEMA_VERSION,
        'entity_type': entity_type,
        'entity_id': str(entity_id),
        'action': action,
        'data': data,
        'timestamp': str(int(time.time())),
    }


def _sign(body):
    """HMAC-SHA256 over ``service_name:timestamp:body`` — matches ERP's verifier."""
    service_name = settings.SERVICE_NAME
    service_secret = settings.SERVICE_AUTH_SECRET
    timestamp = str(int(time.time()))
    message = f"{service_name}:{timestamp}:{body}"
    signature = hmac.new(
        service_secret.encode(), message.encode(), hashlib.sha256
    ).hexdigest()
    return {
        'Content-Type': 'application/json',
        'X-Service-Name': service_name,
        'X-Service-Signature': signature,
        'X-Timestamp': timestamp,
    }


def deliver_envelope(envelope):
    """
    POST a pre-built envelope to the ERP webhook.

    Returns ``(ok, status_code, error)``. ``ok`` is True only on a 2xx response.
    Never raises — network/HTTP failures are returned as ``(False, code, error)``
    so the caller (the outbox task) can decide on retry vs dead-letter.
    """
    webhook_url = getattr(settings, 'ERP_WEBHOOK_URL', None)
    if not webhook_url:
        return False, None, 'ERP_WEBHOOK_URL is not configured'

    return _post_signed(webhook_url, json.dumps(envelope), DELIVERY_TIMEOUT)


def deliver_batch(envelopes):
    """
    POST many pre-built envelopes to ERP's batch webhook in one signed request.

    Same return contract as ``deliver_envelope``. A 404/405 means ERP predates the
    batch receiver; the caller falls back to single deliveries.
    """
    webhook_url = getattr(settings, 'ERP_WEBHOOK_URL', None)
    if not webhook_url:
        return False, None, 'ERP_WEBHOOK_URL is not configured'

    body = json.dumps({'schema_version': SCHEMA_VERSION, 'events': envelopes})
    return _post_signed(batch_webhook_url(webhook_url), body, BATCH_DELIVERY_TIMEOUT)


def _post_signed(url, body, timeout):
    headers = _sign(body)

    try:
        response = _session().post(url, data=body, headers=headers, timeout=timeout)
    except requests.exceptions.RequestException as e:
        logger.warning("Sync webhook transport error -> ERP: %s", e)
        return False, None, str(e)

    if 200 <= response.status_code < 300:
        return True, response.status_code, None

    error = f"ERP responded {response.status_code}: {response.text[:500]}"
    logger.warning("Sync webhook rejected by ERP: %s", error)
    return False, response.status_code, error
