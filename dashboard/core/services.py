"""
Where the other service lives.

The workspace calls two hosts: HRM serves its own tabs, and the frontend calls
ERP directly for ERP tabs with the same JWT (ERP already validates HRM tokens).
So the manifest has to tell the client ERP's public origin.

Derived rather than newly required. `signatory_bridge/client.py::_erp_api_base`
already derives ERP's API root from `ERP_WEBHOOK_URL`, which is configured and
working in every environment because the sync channel depends on it. An explicit
`ERP_PUBLIC_BASE_URL` overrides it, for the case where the browser reaches ERP at
a different address than the HRM server does -- a container network, or a reverse
proxy in front of both.
"""
import logging
from urllib.parse import urlsplit

from django.conf import settings

logger = logging.getLogger(__name__)

HRM = 'hrm'
ERP = 'erp'


def erp_public_base_url():
    """
    ERP's origin as the BROWSER should address it, or `None` if unknown.

    `None` is a valid answer and the frontend handles it by hiding ERP tabs --
    better than emitting a URL that resolves inside the server's network and
    fails in every user's browser.
    """
    explicit = getattr(settings, 'ERP_PUBLIC_BASE_URL', None)
    if explicit:
        return explicit.rstrip('/')

    webhook_url = getattr(settings, 'ERP_WEBHOOK_URL', None)
    if not webhook_url:
        logger.warning(
            'Neither ERP_PUBLIC_BASE_URL nor ERP_WEBHOOK_URL is configured; '
            'ERP dashboard tabs will be omitted from the manifest.'
        )
        return None

    parts = urlsplit(webhook_url)
    if not parts.scheme or not parts.netloc:
        logger.warning('ERP_WEBHOOK_URL is not a usable absolute URL: %r', webhook_url)
        return None
    return f"{parts.scheme}://{parts.netloc}"


def base_urls():
    """
    Service name -> origin, for the manifest.

    HRM is `None` on purpose: the client is already talking to HRM, so a
    relative path is correct and cannot break behind a proxy that rewrites the
    host.
    """
    return {HRM: None, ERP: erp_public_base_url()}
