"""
The provider base class and registry.

A provider is one widget's worth of data: it takes an `AnalyticsContext` and
returns a dict. It declares, as class attributes, three things that the rest of
the system reads rather than re-deriving:

  * `requires` -- the (feature, action) pairs that grant access. This single
    declaration is read by BOTH the runtime check and the tab manifest, which is
    what stops the manifest from offering a widget the endpoint will then refuse
    (or, worse, from hiding a widget the endpoint would have served).
  * `cache_domains` -- which data it reads, so a write to that data invalidates
    it without anyone maintaining an invalidation list.
  * `cache_ttl` -- how volatile the answer is.

Providers never touch `request` directly, never build a queryset without going
through `ScopeFilter`, and never format a URL for the frontend. A provider that
needs to link somewhere returns a relative path and lets the client prefix it.
"""
import logging

from django.utils import timezone

from . import cache as analytics_cache
from .errors import AnalyticsError, ProviderError
from .scope import ScopeFilter

logger = logging.getLogger(__name__)

# provider key -> provider class
PROVIDERS = {}


class ImproperlyConfiguredProvider(Exception):
    """A provider is wired wrongly. Raised at import time, never at request time."""


def register(cls):
    """
    Class decorator adding a provider to the registry.

    Duplicate keys raise at import time rather than silently overwriting, so two
    modules cannot both claim `attendance.summary` and leave which one wins to
    module import order.
    """
    key = getattr(cls, 'key', None)
    if not key:
        raise ImproperlyConfiguredProvider(f"{cls.__name__} must define a `key`.")
    if key in PROVIDERS and PROVIDERS[key] is not cls:
        raise ImproperlyConfiguredProvider(
            f"Provider key {key!r} is claimed by both "
            f"{PROVIDERS[key].__module__}.{PROVIDERS[key].__name__} and "
            f"{cls.__module__}.{cls.__name__}."
        )
    PROVIDERS[key] = cls
    return cls


class AnalyticsProvider:
    """Base class for every dashboard widget's data."""

    # Dotted identifier, e.g. 'attendance.summary'. Also the cache key prefix.
    key = None

    # Which tab and widget this feeds. Used by the manifest and for grouping.
    tab = None
    widget = None

    # (feature, action) pairs, OR'd. See `AnalyticsContext.has_any`.
    requires = ()

    # Cache policy. `cache_ttl = None` means never cache -- mandatory for any
    # provider whose answer depends on `context.employee`, because the cache key
    # is scope-based and would otherwise serve one employee's data to another.
    cache_ttl = analytics_cache.TTL_SERIES
    cache_domains = ()

    # Set on providers that read the caller's own record. Enforced, not advisory.
    per_employee = False

    def __init__(self, context):
        self.context = context
        self.scope = ScopeFilter(context)

        if self.per_employee and self.cache_ttl is not None:
            raise ImproperlyConfiguredProvider(
                f"{type(self).__name__} is per-employee but declares a cache TTL. "
                f"Analytics cache keys are scoped by company/location, not by user, "
                f"so caching this would serve one employee's data to another."
            )

    # ------------------------------------------------------------------
    # subclass API

    def build(self):
        """Return this widget's payload as a JSON-serialisable dict."""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # runtime

    def is_permitted(self):
        return self.context.has_any(self.requires) if self.requires else True

    def cache_key(self):
        return analytics_cache.key_for(
            self.key, self.context, domains=self.cache_domains, extra=self.cache_extra(),
        )

    def cache_extra(self):
        """
        Extra inputs that change the answer but are not part of the standard key.

        Override in a provider that reads its own query parameters -- a
        breakdown's `?by=` dimension, a ranking's `?limit=`. Forgetting to
        override this makes two different requests share one cache entry, so
        anything read from `context.request` in `build()` belongs here.
        """
        return None

    def run(self):
        """
        Build the payload, using and populating the cache, and wrap it in the
        freshness envelope every endpoint in both services returns.
        """
        cacheable = self.cache_ttl is not None
        key = self.cache_key() if cacheable else None

        if cacheable and not self.context.refresh:
            cached = analytics_cache.get(key)
            if cached is not None:
                computed_at, data = cached
                return self._envelope(data, source='hit', computed_at=computed_at)

        try:
            data = self.build()
        except AnalyticsError:
            # Deliberate, already carries a safe message and status.
            raise
        except Exception as exc:
            # Everything else is logged in full and reported generically. The old
            # dashboard put `str(e)` in the response body, which leaked model
            # names and SQL fragments to anyone who could provoke a failure.
            logger.exception('Analytics provider %s failed', self.key)
            raise ProviderError() from exc

        computed_at = timezone.now().isoformat()
        if cacheable:
            # Written even on a forced refresh: someone who paid for the
            # recomputation should not leave the next caller to pay again.
            analytics_cache.set(key, (computed_at, data), self.cache_ttl)

        return self._envelope(
            data,
            source='bypass' if self.context.refresh else 'miss',
            computed_at=computed_at,
        )

    def _envelope(self, data, source, computed_at):
        """
        The response shape, matching ERP's existing cockpit envelope
        (`planning_and_forecasting/dashboard_feature/utils.py::_envelope`) so the
        frontend has one contract across both hosts.

        `computed_at` is when the DATA was built, not when the response was
        sent. Reporting "now" on a cache hit would tell the client a nine-minute
        old number is current, which is the one thing this field exists to
        prevent. `is_stale` is correspondingly false for a live hit: entries
        expire at their TTL, so anything served from cache is within its
        declared freshness window by construction.
        """
        return {
            'data': data,
            'computed_at': computed_at,
            'is_stale': False,
            'cache': source,
            'meta': {
                'provider': self.key,
                'ttl_seconds': self.cache_ttl,
                'filters_applied': self.context.filters_applied(),
            },
        }


def get_provider(key):
    try:
        return PROVIDERS[key]
    except KeyError:
        raise ImproperlyConfiguredProvider(
            f"No analytics provider registered under {key!r}. "
            f"Is its module imported by `dashboard.providers`?"
        )
