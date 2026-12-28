"""
Client HRM code calls to drive ERP's signatory engine for any task_type.

Signs requests exactly the way sync_provider/delivery.py already does for the
existing HRM -> ERP webhook channel — HMAC-SHA256 over
``service_name:timestamp:body`` using settings.SERVICE_NAME /
settings.SERVICE_AUTH_SECRET, verified by ERP's sync_consumer.authentication.
ServiceAuthentication. Deliberately NOT built on microservice_auth.ServiceClient:
that reads a separate per-service-pair secret / DB-registered Service row,
which is a different (unrelated) auth channel from the one this project's
sync already relies on. Reusing the working scheme means no new secret or
DB row is needed — only SERVICE_AUTH_SECRET, already shared for sync.
"""

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.core.cache import cache

from authentication.utils.service_signing import sign_headers

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 45

# get_erp_company_uuid is called from HRM's common user/company payload on every
# app load. The mapping never changes once ERP has synced the company.
COMPANY_UUID_CACHE_TTL = 60 * 60 * 24
COMPANY_UUID_MISS_TTL = 60
COMPANY_UUID_ERROR_TTL = 30

# The bulk read serves a whole list page; allow more than a single read.
BULK_READ_TIMEOUT = 20
BULK_CHUNK_SIZE = 200

# Ceiling for the read-only getters, which run inline in a request/response
# cycle rather than in a background job — same reasoning as
# get_erp_company_uuid's timeout=5 below. What matters here is how long a user
# will sit on a details page, not how long ERP might want; a signatory strip
# that fails to load degrades to "no signatories", while a 45s wait does not
# degrade to anything. The mutating calls keep DEFAULT_TIMEOUT: abandoning one
# of those risks a half-written approval chain.
READ_TIMEOUT = 8

# How long to stop calling ERP after a read fails. Without this every field on
# every record re-pays the full timeout, so one unreachable ERP turned a loan
# details page into a 42-second wait (two reads x 21s) on every single load.
BREAKER_COOLDOWN = 60

_breaker_lock = threading.Lock()
# endpoint-independent: ERP is either reachable or it is not, and a per-endpoint
# breaker would let each new endpoint pay the timeout again.
_breaker_open_until = 0.0


def _breaker_is_open():
    with _breaker_lock:
        return time.monotonic() < _breaker_open_until


def _breaker_trip():
    global _breaker_open_until
    with _breaker_lock:
        _breaker_open_until = time.monotonic() + BREAKER_COOLDOWN


def _breaker_reset():
    global _breaker_open_until
    with _breaker_lock:
        _breaker_open_until = 0.0


class ERPSignatoryError(Exception):
    """A signatory call to ERP failed.

    ``status_code`` is ERP's HTTP status when ERP actually answered, and ``None`` when the
    call never got that far (transport error, or the breaker was open). Callers need the
    difference: a 4xx is ERP rejecting a configuration — the user's to fix — while an
    outage is not. Without it every failure reached the user as "Internal Server Error",
    which hid an actionable message behind one that reads like a crash.
    """

    def __init__(self, message, response=None, status_code=None):
        self.message = message
        self.response = response
        self.status_code = status_code
        super().__init__(message)


def _sign(body, method='POST', params=None):
    """Same HMAC scheme as sync_provider/delivery.py._sign — must stay identical."""
    headers = sign_headers(
        settings.SERVICE_NAME, settings.SERVICE_AUTH_SECRET, body, method=method, params=params,
    )
    headers['Content-Type'] = 'application/json'
    return headers


def _erp_api_base():
    """
    Derive ERP's API root from ERP_WEBHOOK_URL (already configured and
    working for the sync channel) instead of requiring a new setting —
    e.g. 'http://127.0.0.1:4000/api/sync_consumer/webhook/' -> 'http://127.0.0.1:4000/api/'.
    """
    webhook_url = getattr(settings, 'ERP_WEBHOOK_URL', None)
    if not webhook_url:
        raise ERPSignatoryError("ERP_WEBHOOK_URL is not configured.")
    parts = urlsplit(webhook_url)
    return f"{parts.scheme}://{parts.netloc}/api/"


def get_erp_company_uuid(reference_id, timeout=5):
    """
    Look up ERP's CompanyModelSnapShot uuid for HRM company `reference_id`.

    Never raises: display code (e.g. system_manager.utils.common.Common)
    just wants the uuid to show alongside HRM's own id, and should fall back
    to None on any failure (ERP down, timeout, company not yet synced) rather
    than break the page that's requesting it. Uses a short timeout for the
    same reason — this runs inline in a request/response cycle, not a
    background job like ERPSignatoryClient's other calls.
    """
    if reference_id is None:
        return None

    # '' marks a recent miss or failure, so an unsynced company or an unreachable
    # ERP is not asked again on every request.
    cache_key = f"erp_company_uuid:{reference_id}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None

    url = _erp_api_base() + 'sync_consumer/company/lookup/'
    params = {'reference_id': reference_id}
    headers = _sign('', 'GET', params)

    try:
        response = requests.get(url, headers=headers, params=params, timeout=timeout)
        payload = response.json()
    except (requests.exceptions.RequestException, ValueError) as e:
        logger.warning("ERP company lookup failed for reference_id=%s: %s", reference_id, e)
        cache.set(cache_key, '', COMPANY_UUID_ERROR_TTL)
        return None

    uuid = payload.get('data', {}).get('uuid') if response.ok and payload.get('success') else None
    if uuid:
        cache.set(cache_key, uuid, COMPANY_UUID_CACHE_TTL)
    else:
        cache.set(cache_key, '', COMPANY_UUID_MISS_TTL)
    return uuid


class ERPSignatoryClient:

    def _call(self, method, endpoint, data=None, params=None, timeout=None, read_only=False):
        """
        read_only: this call only reads, so it may be short-circuited by the
        breaker and may trip it. Writes always attempt the call — skipping one
        because a read failed a moment ago would silently drop an approval.
        """
        if read_only and _breaker_is_open():
            raise ERPSignatoryError(
                "ERP signatory service is unavailable (recent failure); not retrying yet."
            )

        url = _erp_api_base() + endpoint.lstrip('/')
        body = json.dumps(data) if data else ''
        if method == 'get':
            headers = _sign(body, 'GET', params)
        else:
            headers = _sign(body)
        timeout = timeout or DEFAULT_TIMEOUT

        try:
            if method == 'get':
                response = requests.get(url, headers=headers, params=params, timeout=timeout)
            else:
                response = requests.post(url, data=body, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException as e:
            logger.warning("ERP signatory request transport error: %s %s -> %s", method, url, e)
            if read_only:
                _breaker_trip()
            raise ERPSignatoryError(f"Could not reach ERP: {e}")

        # A 5xx means ERP is up but broken, which costs the caller just as much
        # wall clock as being down. 4xx is a per-request answer, not an outage.
        if read_only:
            if response.status_code >= 500:
                _breaker_trip()
            else:
                _breaker_reset()

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        if not response.ok:
            error = payload.get('error') if isinstance(payload, dict) else None
            raise ERPSignatoryError(
                error or f"ERP responded {response.status_code}: {response.text[:500]}",
                response=payload, status_code=response.status_code)
        if isinstance(payload, dict) and payload.get('success') is False:
            raise ERPSignatoryError(
                payload.get('error', 'ERP signatory request failed'),
                response=payload, status_code=response.status_code)
        return payload

    def create_approvals(self, task_type, hrm_object_id, company_id, submitter_employee_id=None,
                          auto_approve_by_submitter=False,
                          line_manager_employee_ids=None, department_head_employee_ids=None,
                          project_manager_employee_ids=None,
                          status='pending', payload=None, replace_stale=False):
        """
        line_manager_employee_ids / department_head_employee_ids /
        project_manager_employee_ids: who HRM resolved as the current line
        manager(s) / department head(s) / project manager(s) for this task —
        used only if the ERP engine has allow_line_manager_first_signatory /
        allow_department_head_first_signatory / allow_project_manager_first_signatory
        enabled respectively.

        company_id/status/payload create-or-update the HRMTaskSnapshot on
        ERP's side synchronously, in this same call — there's no separate
        "push the snapshot first" step, since that would depend on the async
        outbox delivery landing before this call runs, which isn't guaranteed.

        replace_stale: archive a chain ERP already holds under this id instead of
        refusing. ERP knows a record only by (task_type, hrm_object_id), so a chain left
        by an earlier record with the same id, or by a submit HRM rolled back, blocks a
        new one. Pass True only while holding the row lock on a record that is still a
        draft: then no chain found can belong to a live submission.
        """
        body = {
            'task_type': task_type,
            'hrm_object_id': hrm_object_id,
            'company_id': company_id,
            'submitter_employee_id': submitter_employee_id,
            'auto_approve_by_submitter': auto_approve_by_submitter,
            'line_manager_employee_ids': line_manager_employee_ids or [],
            'department_head_employee_ids': department_head_employee_ids or [],
            'project_manager_employee_ids': project_manager_employee_ids or [],
            'status': status,
            'payload': payload or {},
            'replace_stale': replace_stale,
        }
        return self._call('post', 'sync_consumer/hrm-signatory/create-approvals/', data=body)

    def import_approvals(self, task_type, hrm_object_id, company_id, layers,
                          submitter_employee_id=None, status='pending', payload=None):
        """
        One-time data-migration call: writes each layer's actual historical
        state (status, who acted, when, comments) directly, instead of
        create_approvals's always-fresh-Pending chain. See
        ERP's HRMSignatoryImportApprovalsView for the exact `layers` shape:
        [{"sequence": int, "role_type": str, "approver_employee_ids": [str],
          "status": "Pending"|"Approved"|"Rejected"|"Bypassed",
          "action_by_employee_id": str|None, "comments": str,
          "action_at": iso-datetime-str|None}, ...]
        """
        body = {
            'task_type': task_type,
            'hrm_object_id': hrm_object_id,
            'company_id': company_id,
            'submitter_employee_id': submitter_employee_id,
            'status': status,
            'payload': payload or {},
            'layers': layers,
        }
        return self._call('post', 'sync_consumer/hrm-signatory/import-approvals/', data=body)

    def approve(self, approval_pk, employee_id, comments=''):
        """approval_pk is ERP's own ERPSignatoryApproval.pk — the caller
        already knows which specific row to act on (e.g. from an earlier
        get_signatory_details call)."""
        payload = {'approval_pk': approval_pk, 'employee_id': employee_id, 'comments': comments}
        return self._call('post', 'sync_consumer/hrm-signatory/approve/', data=payload)

    def reject(self, approval_pk, employee_id, comments=''):
        payload = {'approval_pk': approval_pk, 'employee_id': employee_id, 'comments': comments}
        return self._call('post', 'sync_consumer/hrm-signatory/reject/', data=payload)

    def override_approve(self, task_type, task_content_type_id, task_object_id, employee_id, comments=''):
        """Same shape as ERP's own native override-approve endpoint —
        task_content_type_id/task_object_id identify the task directly."""
        payload = {'task_type':task_type,'task_content_type_id': task_content_type_id, 'task_object_id': task_object_id,
                   'employee_id': employee_id, 'comments': comments}
        return self._call('post', 'sync_consumer/hrm-signatory/override-approve/', data=payload)

    def override_reject(self, task_type, task_content_type_id, task_object_id, employee_id, comments=''):
        payload = {'task_type':task_type,'task_content_type_id': task_content_type_id, 'task_object_id': task_object_id,
                   'employee_id': employee_id, 'comments': comments}
        return self._call('post', 'sync_consumer/hrm-signatory/override-reject/', data=payload)

    def check_existing_layers(self, task_type, hrm_object_id):
        """
        Returns True/False — whether an approval chain already exists for
        this task. Same (task_type, hrm_object_id) identifiers as
        create_approvals (not task_content_type_id/task_object_id — those
        are ERP-internal ids that don't exist until after a first
        create_approvals call). Use this to branch create_approvals vs
        reset_approvals on resubmission, e.g.:

            if client.check_existing_layers('payroll_run', payroll_run.pk):
                client.reset_approvals('payroll_run', payroll_run.pk)
            else:
                client.create_approvals('payroll_run', payroll_run.pk, ...)
        """
        params = {'task_type': task_type, 'hrm_object_id': hrm_object_id}
        result = self._call(
            'get', 'sync_consumer/hrm-signatory/check-existing-layers/', params=params,
            timeout=READ_TIMEOUT, read_only=True,
        )
        return bool(result.get('exists'))

    def reset_approvals(self, task_type, hrm_object_id):
        """
        Starts a fresh approval round for resubmission — marks the current
        round historical (retrievable via get_signatory_history) and creates
        a new Pending round with the same layer structure. Same
        (task_type, hrm_object_id) identifiers as create_approvals — not
        title/description; ERP notifies HRM's registered handler
        (on_layer_advanced) on success, which builds its own notification
        content, same as after a normal create_approvals/approve/reject.
        """
        payload = {'task_type': task_type, 'hrm_object_id': hrm_object_id}
        return self._call('post', 'sync_consumer/hrm-signatory/reset-approvals/', data=payload)

    def get_signatory_details(self, task_type, hrm_object_id, employee_id=None, all_false=None):
        params = {'task_type': task_type, 'hrm_object_id': hrm_object_id}
        if employee_id:
            params['employee_id'] = employee_id
        if all_false is not None:
            params['all_false'] = 'true' if all_false else 'false'
        return self._call(
            'get', 'sync_consumer/hrm-signatory/signatory-details/', params=params,
            timeout=READ_TIMEOUT, read_only=True,
        )

    def get_signatory_history(self, task_type, hrm_object_id):
        params = {'task_type': task_type, 'hrm_object_id': hrm_object_id}
        return self._call(
            'get', 'sync_consumer/hrm-signatory/signatory-history/', params=params,
            timeout=READ_TIMEOUT, read_only=True,
        )

    def get_signatory_bulk(self, task_type, hrm_object_ids, employee_id=None, all_false=None,
                           include=('details', 'history')):
        """One ERP call for the signatory reads of many records; see fetch_signatory_bulk."""
        body = {
            'task_type': task_type,
            'hrm_object_ids': [str(object_id) for object_id in hrm_object_ids],
            'include': list(include),
        }
        if employee_id:
            body['employee_id'] = employee_id
        if all_false is not None:
            body['all_false'] = bool(all_false)
        return self._call(
            'post', 'sync_consumer/hrm-signatory/bulk/', data=body,
            timeout=BULK_READ_TIMEOUT, read_only=True,
        )

    def can_employee_action(self, task_type, hrm_object_id, employee_id):
        params = {'task_type': task_type, 'hrm_object_id': hrm_object_id, 'employee_id': employee_id}
        return self._call(
            'get', 'sync_consumer/hrm-signatory/can-employee-action/', params=params,
            timeout=READ_TIMEOUT, read_only=True,
        )

    def get_employee_task_ids(self, task_type, employee_id, company_id=None):
        """
        Bulk membership lookup: hrm_object_ids of every task_type record
        where employee_id is a signatory at any layer (any sequence, current
        round) — not just whose turn it is right now. Lets a list endpoint
        filter a whole queryset with one ERP call instead of one per record.

        Returns a list of hrm_object_id strings.
        """
        params = {'task_type': task_type, 'employee_id': employee_id}
        if company_id:
            params['company_id'] = company_id
        result = self._call(
            'get', 'sync_consumer/hrm-signatory/employee-tasks/', params=params,
            timeout=READ_TIMEOUT, read_only=True,
        )
        return result.get('hrm_object_ids') or []

    def get_final_signatories(self, task_type, company_id):
        """
        Employee ids of the last layer of the company's active engine for
        ``task_type`` — who signs last (the managing director, for salary
        advances). An empty list when no engine is configured.
        """
        params = {'task_type': task_type, 'company_id': company_id}
        result = self._call(
            'get', 'sync_consumer/hrm-signatory/final-signatories/', params=params,
            timeout=READ_TIMEOUT, read_only=True,
        )
        return result.get('employee_ids') or []

    def delete_approvals(self, task_type, hrm_object_id):
        """
        Deletes the approval chain + HRMTaskSnapshot on ERP's side. Raises
        ERPSignatoryError if any layer was already approved — real approval
        history isn't silently dropped just because the HRM record is being
        deleted.
        """
        payload = {'task_type': task_type, 'hrm_object_id': hrm_object_id}
        return self._call('post', 'sync_consumer/hrm-signatory/delete-approvals/', data=payload)


def fetch_signatory_bulk(task_type, hrm_object_ids, employee_id=None, all_false=None,
                         include=('details', 'history')):
    """
    Signatory reads for many records of one task_type: ``{str(pk): {part: payload}}``.

    A part is exactly what the matching single call returns, or None where that call
    would have failed. Returns None when the bulk call itself fails — ERP unreachable,
    or an ERP that predates the endpoint — so callers fall back to per-record reads.
    """
    keys = list(dict.fromkeys(str(object_id) for object_id in hrm_object_ids))
    if not keys:
        return {}

    client = ERPSignatoryClient()
    results = {}
    for start in range(0, len(keys), BULK_CHUNK_SIZE):
        chunk = keys[start:start + BULK_CHUNK_SIZE]
        try:
            response = client.get_signatory_bulk(task_type, chunk, employee_id, all_false, include)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory bulk read failed for %s (%s records): %s", task_type, len(chunk), e)
            return None
        except Exception:
            logger.exception("Unexpected error in ERP signatory bulk read for %s", task_type)
            return None
        for key, parts in (response.get('results') or {}).items():
            results[str(key)] = {
                part: None if isinstance(payload, dict) and payload.get('success') is False else payload
                for part, payload in (parts or {}).items()
            }
    return results


def fetch_details_and_history(task_type, hrm_object_id, employee_id=None, all_false=None):
    """
    Both read calls at once, returned as ``(details, history)``.

    Every serializer that exposes a signatory strip needs both, and neither
    depends on the other — running them one after the other simply doubled the
    wait the page inherits from ERP. Threads are safe here: these are pure
    ``requests`` I/O and touch no ORM, so nothing opens a database connection
    off the main thread.

    Never raises. A signatory strip is supplementary to the record it decorates;
    a caller that cannot reach ERP should render the record without it, which is
    what the SerializerMethodFields already did individually.
    """
    client = ERPSignatoryClient()

    def _safe(label, fn):
        try:
            return fn()
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-%s failed for %s %s: %s", label, task_type, hrm_object_id, e)
        except Exception:
            logger.exception(
                "Unexpected error fetching ERP signatory-%s for %s %s", label, task_type, hrm_object_id
            )
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        details_future = pool.submit(
            _safe, 'details',
            lambda: client.get_signatory_details(task_type, hrm_object_id, employee_id, all_false),
        )
        history_future = pool.submit(
            _safe, 'history',
            lambda: client.get_signatory_history(task_type, hrm_object_id),
        )
        return details_future.result(), history_future.result()
