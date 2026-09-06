"""
Analytics result cache.

Modelled directly on `manage_permissions/cache.py`, because that module already
solved the hard half of this problem: invalidation without key enumeration, by
embedding a version counter in every key. The same trick is used here twice.

Three versions are embedded in every key:

  * the analytics version -- a manual global flush, for a deploy that changes
    how a metric is computed;
  * the PERMISSION version -- so revoking a role retires every cached widget as
    a side effect. Without this, a user stripped of a company could keep being
    served that company's numbers until the TTL expired;
  * a per-DOMAIN version -- bumped when the underlying data changes. Seven
    counters (attendance, leave, payroll, employee, approval, holiday, hierarchy)
    rather than a signal per model, so "I corrected an attendance record and the
    dashboard still shows the old number for 15 minutes" cannot happen, and the
    cost is one `INCR` per write.

Keys are scoped by COMPANY/LOCATION/DEPARTMENT/window, not by user. Two managers
with the same grant share an entry, so the cache is O(distinct scopes) rather
than O(users). That is only safe because a provider's `requires` is checked
against the caller BEFORE the cache is read -- the cache never decides who sees
what, it only decides whether a number is recomputed.
"""
import hashlib
import logging

from django.conf import settings
from django.core.cache import cache

from manage_permissions.cache import get_version as get_permission_version

logger = logging.getLogger(__name__)

CACHE_ENABLED = getattr(settings, 'ANALYTICS_CACHE_ENABLED', True)

_VERSION_KEY = 'analytics:version'
_DOMAIN_KEY = 'analytics:domain:{domain}'
_VERSION_TTL = None  # never expires

# The domains a provider can declare as its inputs. A provider lists the domains
# it reads, and any write to one of them invalidates it.
DOMAIN_ATTENDANCE = 'attendance'
DOMAIN_LEAVE = 'leave'
DOMAIN_PAYROLL = 'payroll'
DOMAIN_EMPLOYEE = 'employee'
DOMAIN_APPROVAL = 'approval'
DOMAIN_HOLIDAY = 'holiday'
DOMAIN_HIERARCHY = 'hierarchy'

DOMAINS = (
    DOMAIN_ATTENDANCE, DOMAIN_LEAVE, DOMAIN_PAYROLL, DOMAIN_EMPLOYEE,
    DOMAIN_APPROVAL, DOMAIN_HOLIDAY, DOMAIN_HIERARCHY,
)

# Standard TTLs, referenced by providers so the volatility policy is stated in
# one place instead of as a magic number on forty classes.
TTL_LIVE = 60          # attention queues, approval counts
TTL_TODAY = 120        # anything covering the current day
TTL_SERIES = 600       # trends over a closed window
TTL_HISTORICAL = 900   # closed periods that cannot change


def _counter(key):
    """Read a version counter, creating it on first use."""
    value = cache.get(key)
    if value is None:
        value = 1
        cache.set(key, value, _VERSION_TTL)
    return value


def _bump(key):
    """
    Increment a version counter.

    Seeds to 2 rather than 1 when the key is absent, so an entry written against
    the assumed default of 1 is not silently reused after an eviction. Copied
    deliberately from `manage_permissions.cache.bump_version`.
    """
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 2, _VERSION_TTL)
        return 2


def get_version():
    return _counter(_VERSION_KEY)


def bump_version():
    """Retire every cached analytics result. For deploys that change a formula."""
    return _bump(_VERSION_KEY)


def get_domain_version(domain):
    return _counter(_DOMAIN_KEY.format(domain=domain))


def bump_domain(domain):
    """
    Invalidate every widget that reads `domain`.

    Called from post_save/post_delete on the models that feed each domain. One
    counter per domain, not per model, so the fan-out is a single INCR no matter
    how many tables a domain covers.
    """
    if domain not in DOMAINS:
        raise ValueError(f"Unknown analytics domain: {domain!r}. Expected one of {DOMAINS}.")
    return _bump(_DOMAIN_KEY.format(domain=domain))


def bump_domains(domains):
    for domain in domains:
        bump_domain(domain)


def _domain_fingerprint(domains):
    """A compact composite of the domain versions a provider depends on."""
    if not domains:
        return '0'
    return '.'.join(str(get_domain_version(domain)) for domain in sorted(domains))


def key_for(provider_key, context, domains=(), extra=None):
    """
    The cache key for one provider under one caller's scope and window.

    Includes every input that can change the answer, and nothing that cannot.
    The caller's identity is deliberately absent -- see the module docstring.
    """
    parts = [
        'analytics',
        f'v{get_version()}',
        f'perm{get_permission_version()}',
        f'dom{_domain_fingerprint(domains)}',
        provider_key,
        f'c{context.company_id or "all"}',
        f'l{context.location_id or "all"}',
        f'd{context.department_id or "all"}',
        context.date_from.isoformat() if context.date_from else 'na',
        context.date_to.isoformat() if context.date_to else 'na',
        context.granularity or 'na',
    ]

    # The scoped id sets matter too: two callers can both have selected no
    # company while holding different grants, and they must not share an entry.
    grant = ','.join(str(i) for i in sorted(context.scoped_company_ids))
    grant += '|' + ','.join(str(i) for i in sorted(context.scoped_location_ids))
    parts.append(hashlib.sha1(grant.encode()).hexdigest()[:12])

    if extra:
        rendered = repr(sorted(extra.items())) if isinstance(extra, dict) else repr(extra)
        parts.append(hashlib.sha1(rendered.encode()).hexdigest()[:12])

    return ':'.join(parts)


def get(key):
    if not CACHE_ENABLED:
        return None
    try:
        return cache.get(key)
    except Exception:
        # A cache outage must degrade to "recompute", never to an error page.
        logger.exception('Analytics cache read failed for %s', key)
        return None


def set(key, value, ttl):  # noqa: A001 - mirrors the django cache API deliberately
    if not CACHE_ENABLED or not ttl:
        return
    try:
        cache.set(key, value, ttl)
    except Exception:
        logger.exception('Analytics cache write failed for %s', key)
