"""
Where permission requirements come from, and how to remember them.

Three kinds of source, normalised to the same `Snapshot` so `reconcile.py` does
not care which is which:

  local   this service's decorators, read from the in-process registry
  menu    the frontend's navigation tree, read over HTTP from the SITE
  service a sibling service's decorators, read over HTTP with a signature

The two remote ones are stored in `RegistrySnapshot` on every successful read.
That is what lets a reconcile run survive a source being down — it falls back to
the last thing that source said and reports that it did so, rather than seeing
an empty source and concluding that everything it declares is now orphaned.
"""
import logging
from datetime import timedelta

from django.conf import settings

from .models import RegistrySnapshot
from .reconcile import Snapshot
from .registry import PERMISSION_REGISTRY, SENTINEL_FEATURES, load_all_permission_modules
from .service_client import ServiceRequestError, get_json, post_signed, service_base_urls

logger = logging.getLogger(__name__)

MENU_SOURCE = 'menu'
DEFAULT_MAX_SNAPSHOT_AGE = timedelta(days=30)


# ----------------------------------------------------------------------------
# local decorators


def local_registry():
    """
    This service's own requirements. Always available, never cached.

    `load_all_permission_modules()` resolves the root URLConf, which is what
    forces every viewset module to import and therefore every `@require_permission`
    to register itself.
    """
    load_all_permission_modules()

    pairs = set()
    for feature, entries in PERMISSION_REGISTRY.items():
        for action, _source in entries:
            pairs.add((feature, action))

    # The local registry names features but does not describe them — labels and
    # hierarchy are the menu's job. Declaring them here would let a decorator
    # typo create a root-level feature with no label.
    return Snapshot(source='local', features={}, pairs=pairs)


# ----------------------------------------------------------------------------
# menu tree


def _normalise_base_url(url):
    """
    Tolerate a scheme-less host, because that is how these get written.

    `requests` answers a bare 'localhost:3000' with `InvalidSchema: No
    connection adapters were found`, which reads like a transport failure
    rather than the one-word configuration slip it is. Assume http:// and say
    so; redirects are followed, so an https host still resolves.
    """
    url = (url or '').strip().rstrip('/')
    if not url:
        return ''
    if not url.startswith(('http://', 'https://')):
        logger.warning("HRM_SITE_URL has no scheme (%r); assuming http://", url)
        url = f"http://{url}"
    return url


def _flatten_menu(node, parent, into, origin):
    """Accepts both menu shapes: {key: {...}} and {key, label, children}."""
    if isinstance(node, dict):
        if 'key' in node:
            key = node.get('key')
            if key:
                into[key] = {'label': node.get('label'), 'parent': parent, 'origin': origin}
                _flatten_menu(node.get('children') or [], key, into, origin)
            return
        for key, value in node.items():
            if not isinstance(value, dict):
                continue
            into[key] = {'label': value.get('label'), 'parent': parent, 'origin': origin}
            _flatten_menu(value.get('children') or [], key, into, origin)
    elif isinstance(node, list):
        for item in node:
            _flatten_menu(item, parent, into, origin)


def menu_tree(menu_file=None, max_age=DEFAULT_MAX_SNAPSHOT_AGE, origin='hrm'):
    """
    Feature rows from the frontend menu.

    Prefers a file when one is given (offline and CI), otherwise reads the
    SITE's `/api/menu-initialize`, which already returns exactly the shape this
    parses. Falls back to the remembered copy when neither works.
    """
    payload, via, error = None, None, ''

    if menu_file:
        import json
        try:
            with open(menu_file, encoding='utf-8') as handle:
                payload = json.load(handle)
            via = RegistrySnapshot.FILE
        except (OSError, ValueError) as exc:
            error = f"could not read {menu_file}: {exc}"
    else:
        site_url = _normalise_base_url(getattr(settings, 'HRM_SITE_URL', ''))
        if not site_url:
            error = 'HRM_SITE_URL is not configured'
        else:
            try:
                response = get_json(f"{site_url}/api/menu-initialize")
                payload = response.get('features') or {}
                if not payload:
                    # An empty tree would deactivate nothing today, but it must
                    # never be mistaken for a real answer either.
                    raise ServiceRequestError('menu response contained no features')
                via = RegistrySnapshot.PULL
            except ServiceRequestError as exc:
                error = str(exc)

    if payload is not None:
        remember(MENU_SOURCE, payload, via)
        return _menu_snapshot(payload, origin=origin)

    cached = recall(MENU_SOURCE, max_age)
    if cached is None:
        return Snapshot(source=MENU_SOURCE, error=error or 'no menu available')

    snapshot = _menu_snapshot(cached.payload, origin=origin)
    snapshot.from_cache = True
    snapshot.stale = cached.is_stale(max_age)
    logger.warning("Menu source unavailable (%s); using copy from %s", error, cached.received_at)
    return snapshot


def _menu_snapshot(payload, origin='hrm'):
    features = {}
    _flatten_menu(payload, None, features, origin)

    # A baseline `view` for every menu page, so a page is grantable purely by
    # existing in the menu.
    #
    # Without this the menu contributed features but no pairs, and only a
    # decorator could make a pair. A page whose endpoints carry no decorator
    # therefore got a Feature row and zero Permission rows — ungrantable to
    # anyone, which the sidebar renders as permanently hidden for every
    # non-superuser. That was 76 of 277 features on true_test, including whole
    # accounting and planning subtrees.
    #
    # Finer actions still come only from decorators; this floor just guarantees
    # the page can be granted at all.
    pairs = {
        (name, 'view') for name in features
        if name not in SENTINEL_FEATURES
    }
    return Snapshot(source=MENU_SOURCE, features=features, pairs=pairs)


# ----------------------------------------------------------------------------
# sibling services


def service_registry(name, base_url, max_age=DEFAULT_MAX_SNAPSHOT_AGE):
    """
    A sibling service's requirements, pulled live.

    Until this existed, a feature only came into being by being a key in HRM's
    menu file, so every ERP feature name was an orphan and its decorators denied
    unconditionally. The service's own push endpoint still works and writes the
    same stored snapshot; this is simply the direction that does not require
    remembering to run anything over there.
    """
    payload, error = None, ''
    try:
        payload = post_signed(f"{base_url}/api/permission_manager/permission-registry/")
    except ServiceRequestError as exc:
        error = str(exc)

    if payload is not None:
        remember(name, payload, RegistrySnapshot.PULL)
        return snapshot_from_payload(name, payload)

    cached = recall(name, max_age)
    if cached is None:
        return Snapshot(source=name, error=error or 'unreachable and never seen')

    snapshot = snapshot_from_payload(name, cached.payload)
    snapshot.from_cache = True
    snapshot.stale = cached.is_stale(max_age)
    logger.warning("Service %s unreachable (%s); using copy from %s",
                   name, error, cached.received_at)
    return snapshot


def snapshot_from_payload(name, payload):
    """
    Parse a service registry payload — the shape `registry.snapshot()` produces.

        {"service": "erp_service",
         "features": {"purchase-order": {"actions": ["view", "approve"], ...}}}

    Each service's features hang off a root named after the service so they stay
    visibly separate from the HRM menu tree.
    """
    service = payload.get('service') or name
    # The service root is a container, not a real feature; whatever it is
    # already called is fine, so this never overwrites an existing label.
    features = {service: {'label_if_new': service.replace('_', ' ').title(),
                          'parent': None, 'origin': service}}
    pairs = set()

    for feature_name, spec in (payload.get('features') or {}).items():
        if not feature_name or feature_name == service:
            continue
        features[feature_name] = {
            # `label_if_new` for the same reason as the parent below: a service
            # registry carries no labels, so this is derived from the slug. It
            # is a decent placeholder for a feature nobody has named, and a
            # downgrade for one the menu already labelled properly.
            'label_if_new': (spec or {}).get('label')
                            or feature_name.replace('-', ' ').replace('_', ' ').title(),
            # `parent_if_new`, not `parent`: the menu owns the hierarchy. Most
            # of a service's features are already menu entries sitting under a
            # real module, and claiming them for the service root would report
            # ~50 phantom re-parent conflicts that bury the one line that
            # matters. The service root is only a home for features the menu
            # has never heard of.
            'parent_if_new': service,
            'origin': service,
        }
        for action in (spec or {}).get('actions') or []:
            if action:
                pairs.add((feature_name, action))

    return Snapshot(source=name, features=features, pairs=pairs)


# ----------------------------------------------------------------------------
# storage


def remember(source, payload, via):
    """Store the latest good read from a source. Never raises."""
    try:
        RegistrySnapshot.objects.update_or_create(
            source=source, defaults={'payload': payload, 'via': via or RegistrySnapshot.PULL},
        )
    except Exception:
        # Losing the cache is not a reason to fail a reconcile that otherwise
        # has everything it needs.
        logger.exception("Could not store registry snapshot for %s", source)


def recall(source, max_age=None):
    """The last stored snapshot for a source, or None. Staleness is the caller's call."""
    try:
        return RegistrySnapshot.objects.filter(source=source).first()
    except Exception:
        logger.exception("Could not read stored registry snapshot for %s", source)
        return None


def stored_snapshots(max_age=DEFAULT_MAX_SNAPSHOT_AGE):
    """
    Every remembered source, with no network access at all.

    This is what the post-migrate drift warning uses: it must never make an
    outbound request during `manage.py migrate`.
    """
    snapshots = []
    for row in RegistrySnapshot.objects.all():
        if row.source == MENU_SOURCE:
            snapshot = _menu_snapshot(row.payload)
        else:
            snapshot = snapshot_from_payload(row.source, row.payload)
        snapshot.from_cache = True
        snapshot.stale = row.is_stale(max_age)
        snapshots.append(snapshot)
    return snapshots


# ----------------------------------------------------------------------------
# the whole set


def collect_all(menu_file=None, skip_services=False, skip_menu=False,
                max_age=DEFAULT_MAX_SNAPSHOT_AGE, only_services=None):
    """Fetch every configured source. Returns a list of Snapshot."""
    snapshots = [local_registry()]

    if not skip_menu:
        snapshots.append(menu_tree(menu_file=menu_file, max_age=max_age))

    if not skip_services:
        for name, base_url in sorted(service_base_urls().items()):
            if only_services and name not in only_services:
                continue
            snapshots.append(service_registry(name, base_url, max_age=max_age))

    return snapshots


def max_age_from_days(days):
    """`--max-snapshot-age=0` disables the staleness check."""
    if days is None:
        return DEFAULT_MAX_SNAPSHOT_AGE
    return None if days <= 0 else timedelta(days=days)
