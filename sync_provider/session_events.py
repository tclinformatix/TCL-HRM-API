"""
Tell ERP that a login has ended.

ERP caches token validations and permission answers per login (``sid``). When
a user logs out here, this call lets ERP drop that login straight away instead
of honouring its cached answer until the cache entry expires.

Best effort and off the request thread: logout must not wait for, or fail
because of, ERP. If the call is lost, ERP still stops accepting the token
within its own cache lifetime, because HRM's validate-token refuses a revoked
session.
"""

import json
import logging
import threading

import requests

logger = logging.getLogger(__name__)

SESSION_REVOKED_PATH = 'auth/session-revoked/'
TIMEOUT_SECONDS = 3


def _post(sid):
    from signatory_bridge.client import _erp_api_base, _sign

    try:
        url = _erp_api_base() + SESSION_REVOKED_PATH
        body = json.dumps({'sid': sid})
        response = requests.post(url, data=body, headers=_sign(body), timeout=TIMEOUT_SECONDS)
        if response.status_code >= 300:
            logger.warning("ERP refused session-revoked for %s: HTTP %s", sid, response.status_code)
    except Exception as e:
        logger.warning("Could not tell ERP that session %s ended: %s", sid, e)


def notify_erp_session_revoked(sid):
    if not sid:
        return
    threading.Thread(target=_post, args=(sid,), daemon=True).start()
