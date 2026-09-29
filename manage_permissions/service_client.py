"""
Signed outbound calls to sibling services.

HRM already signs requests to ERP for the sync outbox, and ERP verifies them
with the same HMAC scheme it uses in the other direction. Rather than add a
fourth implementation of `HMAC-SHA256(service:timestamp:body)` to this codebase,
this reuses the one that is already proven on the wire —
`sync_provider.delivery._sign`. If that signing ever changes, both directions
change together, which is the property that matters.

Requests are POSTs with a JSON body even when semantically a read: the
signature covers the body, and every verifier on the other side is already
exercised against POST. A GET with an empty body would be signing `''`, which
is a needlessly different path to keep working.
"""
import json
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 15


class ServiceRequestError(Exception):
    """A sibling service could not be reached, or refused the request."""


def service_base_urls():
    """
    {service_name: base_url} for every configured sibling.

    Falls back to deriving ERP's base from ERP_WEBHOOK_URL, which every
    environment already sets for the sync outbox. That means reconciliation
    works out of the box wherever HRM->ERP sync already works, instead of
    needing a new environment variable added in four settings files before
    anyone can run it once.

    A service with no URL is dropped rather than raising: adding a second
    service must never be able to break reconciliation of the first.

    That last promise was not kept while the ERP fallback ran only when
    PERMISSION_REGISTRY_SERVICES was *entirely* empty -- naming any other
    service in the setting silently stopped ERP being reconciled at all. The
    derivation is a default for ERP now, not an either/or, so an explicit
    entry still wins and a second service costs ERP nothing.
    """
    configured = dict(getattr(settings, 'PERMISSION_REGISTRY_SERVICES', {}) or {})

    if not configured.get('erp_service'):
        derived = _base_from_webhook(getattr(settings, 'ERP_WEBHOOK_URL', None))
        if derived:
            configured['erp_service'] = derived

    return {name: url.rstrip('/') for name, url in configured.items() if url}


def _base_from_webhook(webhook_url):
    """
    'https://host/api/sync_consumer/webhook/' -> 'https://host'

    Split on the '/api/' mount point rather than counting path segments, so a
    service hosted under a sub-path still resolves correctly.
    """
    if not webhook_url:
        return None
    base, separator, _rest = webhook_url.partition('/api/')
    return base if separator else None


def post_signed(url, payload=None, timeout=DEFAULT_TIMEOUT):
    """
    POST `payload` to `url` with service credentials. Returns the decoded body.

    Raises ServiceRequestError on any failure — transport, non-2xx, or a body
    that is not JSON — so a caller never has to distinguish "empty response"
    from "the service said it has nothing", which is the ambiguity that made
    the old ERP fallback path silently return empty lists.
    """
    from sync_provider.delivery import _sign

    if not getattr(settings, 'SERVICE_AUTH_SECRET', None):
        raise ServiceRequestError('SERVICE_AUTH_SECRET is not configured')

    body = json.dumps(payload or {})

    try:
        response = requests.post(url, data=body, headers=_sign(body), timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise ServiceRequestError(f"{type(exc).__name__}: {exc}") from exc

    if not 200 <= response.status_code < 300:
        detail = (response.text or '')[:200]
        raise ServiceRequestError(f"HTTP {response.status_code}: {detail}")

    try:
        return response.json()
    except ValueError as exc:
        raise ServiceRequestError(f"Response was not JSON: {exc}") from exc


def get_json(url, timeout=DEFAULT_TIMEOUT):
    """Unauthenticated GET, for sources that are not services (the menu route)."""
    try:
        response = requests.get(url, timeout=timeout)
    except requests.exceptions.RequestException as exc:
        raise ServiceRequestError(f"{type(exc).__name__}: {exc}") from exc

    if not 200 <= response.status_code < 300:
        raise ServiceRequestError(f"HTTP {response.status_code}")

    try:
        return response.json()
    except ValueError as exc:
        raise ServiceRequestError(f"Response was not JSON: {exc}") from exc
