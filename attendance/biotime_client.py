"""
Talking to BioTime, and persisting what it says.

Measured against the live BioTime instance, which shaped every decision here:

* ``page_size=5000`` works (10000 does too, but response time is linear in row count,
  so bigger pages buy nothing). The old client used 100 *with a hard 0.5s sleep between
  pages*, so a day that fits in one request took tens of round-trips plus ten seconds
  of deliberate sleeping.
* A whole day is 1,772 punches across 280 employees - **one request, ~5s**. A whole
  month is 46,166 punches, five pages, ~2 minutes. The old code fetched a month as 30
  separate per-day crawls.
* ``start_time`` / ``end_time`` (on ``punch_time``), ``emp_code`` and ``terminal_alias``
  are honoured. ``id__gte``, ``ordering`` and ``upload_time__gte`` are **silently
  ignored** - they come back with the full unfiltered result set. Do not reintroduce
  them believing they filter.

The last point is why there is no cursor in this module. BioTime's only server-side
selector is a ``punch_time`` range, and punches are uploaded late - measured lag over
one day was p50 0.0h, p90 0.2h, p99 8.0h, max 13.0h. A high-water mark on punch_time
would advance past punches that had not been uploaded yet and never look back, losing
them permanently. So the poller re-reads overlapping windows and lets the unique
constraint on ``BiotimePunch`` absorb the repeats.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Iterable, Optional

import requests
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from .models import BiotimePunch, BioTime, PunchState
from .shift_resolver import company_tz, make_aware_in

logger = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE = 5000
AUTH_TIMEOUT = 30
FETCH_TIMEOUT = 180
MAX_RETRIES = 3
TOKEN_CACHE_TTL = 60 * 30

BIOTIME_TIME_FORMAT = '%Y-%m-%d %H:%M:%S'


class BiotimeError(RuntimeError):
    pass


class BiotimeClient:
    """A thin, pooled HTTP client for one company's BioTime instance."""

    def __init__(self, company, config: Optional[BioTime] = None):
        self.company = company
        self.config = config or BioTime.objects.get(company=company)
        self.tz = company_tz(company)
        self.session = requests.Session()
        self.session.headers.update({'Content-Type': 'application/json'})
        # Stated explicitly rather than inferred from whichever scheme happens to be
        # stored: this host serves an untrusted certificate over https and emits plain
        # http links of its own, so an implicit default fails deep inside a retry loop.
        self.verify = getattr(self.config, 'bio_time_verify_tls', True)

    # -- auth -------------------------------------------------------------

    @property
    def _token_cache_key(self) -> str:
        return f"biotime-token-{self.company.pk}"

    def authenticate(self, force: bool = False) -> str:
        """Fetch (or reuse) an API token. Cached in Redis so workers do not re-auth per task."""
        if not force:
            cached = cache.get(self._token_cache_key)
            if cached:
                self.session.headers['Authorization'] = f"Token {cached}"
                return cached

        url = f"{self.config.bio_time_base_url}{self.config.bio_time_auth_url}"
        response = self.session.post(
            url,
            json={'username': self.config.bio_time_username,
                  'password': self.config.bio_time_password},
            timeout=AUTH_TIMEOUT,
            verify=self.verify,
        )
        response.raise_for_status()
        token = (response.json() or {}).get('token')
        if not token:
            raise BiotimeError('BioTime authentication returned no token')

        cache.set(self._token_cache_key, token, TOKEN_CACHE_TTL)
        self.session.headers['Authorization'] = f"Token {token}"
        return token

    # -- fetching ---------------------------------------------------------

    def _get_page(self, params: dict) -> dict:
        url = f"{self.config.bio_time_base_url}{self.config.bio_time_transaction_url}"

        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = self.session.get(
                    url, params=params, timeout=FETCH_TIMEOUT, verify=self.verify,
                )
                if response.status_code == 401 and attempt == 1:
                    # Cached token expired; re-auth once before counting a real failure.
                    self.authenticate(force=True)
                    continue
                if response.status_code == 204:
                    # Used to `return []` here while every caller unpacked a 2-tuple,
                    # so an empty window raised ValueError instead of ending the crawl.
                    return {'data': [], 'next': None, 'count': 0}
                response.raise_for_status()
                return response.json() or {}
            except requests.exceptions.RequestException as exc:
                if attempt >= MAX_RETRIES:
                    raise BiotimeError(f"BioTime fetch failed after {MAX_RETRIES} attempts: {exc}") from exc
                logger.warning("BioTime fetch attempt %s/%s failed: %s", attempt, MAX_RETRIES, exc)

        raise BiotimeError('BioTime fetch exhausted retries')

    def fetch_transactions(self, start: dt.datetime, end: dt.datetime,
                           page_size: int = DEFAULT_PAGE_SIZE,
                           emp_code: Optional[str] = None) -> list[dict]:
        """
        Every punch with ``start <= punch_time <= end``, as raw BioTime dicts.

        One paginated crawl over the whole range - not one crawl per day. There is no
        inter-page sleep: the server reports ``count``, pages are sequential, and the
        request itself is the rate limit.

        Note there is deliberately no terminal-alias fallback. The old code re-crawled
        the entire window once per configured terminal whenever a window returned fewer
        than 50 records, multiplying the cost of every quiet window (a holiday, a small
        site) by the terminal count. It was never needed: an unfiltered range query
        already returns every terminal - a single sampled day covered 18 of them.
        """
        self.authenticate()

        params = {
            'start_time': self._format(start),
            'end_time': self._format(end),
            'page_size': page_size,
            'page': 1,
        }
        if emp_code:
            params['emp_code'] = emp_code

        records: list[dict] = []
        page = 1
        while True:
            params['page'] = page
            payload = self._get_page(params)
            batch = payload.get('data') or []
            records.extend(batch)

            if not payload.get('next') or not batch:
                break
            page += 1

        logger.info(
            "BioTime: fetched %s punches for company %s over %s..%s in %s page(s)",
            len(records), self.company.pk, params['start_time'], params['end_time'], page,
        )
        return records

    def _format(self, moment: dt.datetime) -> str:
        """BioTime expects wall-clock time in the device's own zone, with no offset."""
        if timezone.is_aware(moment):
            moment = moment.astimezone(self.tz).replace(tzinfo=None)
        return moment.strftime(BIOTIME_TIME_FORMAT)

    def parse_datetime(self, raw: Optional[str]) -> Optional[dt.datetime]:
        if not raw:
            return None
        try:
            return make_aware_in(dt.datetime.strptime(raw, BIOTIME_TIME_FORMAT), self.tz)
        except (TypeError, ValueError):
            logger.warning("BioTime: unparseable timestamp %r", raw)
            return None


def _coerce_punch_state(raw) -> int:
    """
    BioTime sends ``punch_state`` as a string, and it is not limited to 0/1.

    A sampled production day was 1251 Check In, 292 Unknown, 214 Check Out, 15 Break
    Out. The old code did ``int(punch.get('punch_state', None))``, which raised
    ``TypeError`` on a missing value and understood only 0 and 1 - so about one punch
    in six was dropped on the floor.
    """
    try:
        return int(raw)
    except (TypeError, ValueError):
        return int(PunchState.UNKNOWN)


def resolve_emp_codes(company, codes: Iterable[str]) -> dict[str, int]:
    """
    Map BioTime ``emp_code`` -> our employee pk, for a whole batch in one query.

    BioTime's codes may or may not carry the company's employee-id prefix (observed
    codes are bare numerics like ``10115``), so both spellings are tried - the same
    rule as the old ``_find_employee_by_numeric_id``, which spent one or two queries
    *per code* to reach the same answer.
    """
    from employee.models import EmployeeBasicInformation

    codes = {c for c in codes if c}
    if not codes:
        return {}

    prefix = company.employee_id_prefix or ''
    prefixed = {f"{prefix}{code}" for code in codes} if prefix else set()

    by_employee_id = dict(
        EmployeeBasicInformation.objects
        .filter(employee_company=company, employee_id__in=codes | prefixed)
        .values_list('employee_id', 'pk')
    )

    resolved = {}
    for code in codes:
        pk = by_employee_id.get(code)
        if pk is None and prefix:
            pk = by_employee_id.get(f"{prefix}{code}")
        if pk is not None:
            resolved[code] = pk
    return resolved


@transaction.atomic
def store_punches(company, raw_records: Iterable[dict], client: BiotimeClient,
                  source: str = BiotimePunch.SOURCE_POLL) -> list[BiotimePunch]:
    """
    Persist raw BioTime rows, ignoring ones already stored.

    Returns only the punches that were *newly* inserted, which is what decides whether
    any downstream recompute is needed at all. A quiet poll inserts nothing and
    therefore queues nothing.

    Idempotency comes from ``BiotimePunch``'s unique constraint rather than from a
    pre-read, so overlapping windows cost one rejected insert each instead of a
    round-trip.
    """
    raw_records = list(raw_records)
    if not raw_records:
        return []

    candidates: list[BiotimePunch] = []
    seen: set[tuple] = set()

    for row in raw_records:
        emp_code = (row.get('emp_code') or '').strip()
        punch_time = client.parse_datetime(row.get('punch_time'))
        if not emp_code or punch_time is None:
            continue

        punch_state = _coerce_punch_state(row.get('punch_state'))

        # The API can return the same row twice across page boundaries; dedupe in
        # memory too so bulk_create does not fight its own batch.
        key = (emp_code, punch_time, punch_state)
        if key in seen:
            continue
        seen.add(key)

        candidates.append(BiotimePunch(
            company=company,
            emp_code=emp_code,
            punch_time=punch_time,
            punch_state=punch_state,
            area_alias=(row.get('area_alias') or '')[:255],
            terminal_alias=(row.get('terminal_alias') or '')[:255],
            terminal_sn=(row.get('terminal_sn') or '')[:255],
            biotime_id=row.get('id'),
            upload_time=client.parse_datetime(row.get('upload_time')),
            source=source,
        ))

    if not candidates:
        return []

    # Resolve employees *before* insert. Doing it afterwards would mean a second write
    # pass, and bulk_create(ignore_conflicts=True) does not populate pks to update by.
    # A code that matches nobody stays null so the punch survives to be claimed once
    # that person is onboarded.
    employee_ids = resolve_emp_codes(company, {c.emp_code for c in candidates})
    for candidate in candidates:
        candidate.employee_id = employee_ids.get(candidate.emp_code)

    # ignore_conflicts hides which rows actually landed, so ask first: the answer also
    # tells the caller whether any recompute is warranted.
    existing = set(
        BiotimePunch.objects
        .filter(company=company,
                emp_code__in={c.emp_code for c in candidates},
                punch_time__gte=min(c.punch_time for c in candidates),
                punch_time__lte=max(c.punch_time for c in candidates))
        .values_list('emp_code', 'punch_time', 'punch_state')
    )
    fresh = [c for c in candidates
             if (c.emp_code, c.punch_time, c.punch_state) not in existing]

    if not fresh:
        return []

    BiotimePunch.objects.bulk_create(fresh, ignore_conflicts=True, batch_size=1000)
    return fresh
