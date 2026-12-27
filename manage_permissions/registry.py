"""
Import-time registry of every permission the code actually requires.

`@require_permission('requisition-list', 'approve')` is evaluated when the
class body is executed — that is, at import time, with literal arguments. So
the complete set of (feature, action) pairs the codebase enforces is derivable
without AST parsing or runtime sampling: the decorator simply records what it
was asked to guard.

That set is the source of truth for `manage.py sync_permissions`, which
creates the Action rows (no more `alter_action_name` migrations) and the
Permission rows that make each pair grantable at all. It also surfaces drift:
a decorator naming a feature that does not exist is a permanent 403 for every
non-superuser, and until now nothing reported it.

Registration is best-effort by design: a malformed decorator argument must
never break module import and take the whole service down with it.
"""
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)

# feature name -> {(action name, "module.Class.method")}
PERMISSION_REGISTRY = defaultdict(set)

# Feature names that are guard sentinels rather than real features. 'restricted'
# is used on ~20 endpoints specifically *because* no such Feature exists, which
# makes them superuser-only. Creating it would unlock all of them at once, so
# sync_permissions must never do that.
SENTINEL_FEATURES = frozenset({'restricted'})


# Features read without being enforced, such as a dashboard queue shown to whoever
# holds one. They need no Permission row created for them, but retiring one would
# still take access away, so `reconcile_permissions --retire-undeclared` keeps them.
REFERENCED_FEATURES = set()


def reference_feature(name):
    """Record that code reads grants of `name` without guarding an endpoint with it."""
    REFERENCED_FEATURES.add(name)


def register_requirement(features, actions, source=None):
    """
    Record that `source` requires any of `features` x `actions`.

    Args:
        features: feature name or iterable of names.
        actions: action name or iterable of names.
        source: "module.Class.method" of the guarded callable, for the drift report.
    """
    try:
        if isinstance(features, str) or features is None:
            features = [features]
        if isinstance(actions, str) or actions is None:
            actions = [actions]

        for feature in features:
            if not feature or not isinstance(feature, str):
                continue
            for act in actions:
                action_name = act if isinstance(act, str) and act else 'view'
                PERMISSION_REGISTRY[feature].add((action_name, source or ''))
    except Exception:
        # Never let bookkeeping break an import.
        logger.exception("Failed to register permission requirement (%r, %r)", features, actions)


def iter_pairs(include_sentinels=False):
    """Yield (feature, action) for everything registered."""
    for feature, entries in PERMISSION_REGISTRY.items():
        if not include_sentinels and feature in SENTINEL_FEATURES:
            continue
        for action_name, _source in entries:
            yield feature, action_name


def all_actions(include_sentinels=False):
    """Every distinct action name the code requires."""
    return {action for _feature, action in iter_pairs(include_sentinels)}


def all_features(include_sentinels=False):
    """Every distinct feature name the code requires."""
    return {feature for feature, _action in iter_pairs(include_sentinels)}


def sources_for(feature, action):
    """Which endpoints require this pair — the 'why does this exist' answer."""
    return sorted(
        source for act, source in PERMISSION_REGISTRY.get(feature, set())
        if act == action and source
    )


def snapshot(service=None):
    """
    Serializable view of the registry, for pushing to another service.

    Shape:
        {"service": "erp",
         "features": {"requisition-list": {"actions": ["view", "approve"],
                                           "sources": ["module.Cls.method", ...]}}}
    """
    features = {}
    for feature, entries in PERMISSION_REGISTRY.items():
        if feature in SENTINEL_FEATURES:
            continue
        features[feature] = {
            'actions': sorted({action for action, _ in entries}),
            'sources': sorted({source for _, source in entries if source}),
        }
    return {'service': service, 'features': features}


def load_all_permission_modules():
    """
    Force every guarded module to import so the registry is complete.

    Django imports app modules lazily; resolving the root URLConf pulls in every
    viewset, which is what actually runs the decorators.
    """
    from django.urls import get_resolver

    resolver = get_resolver()
    # Touching url_patterns triggers the full import cascade.
    _ = resolver.url_patterns
    return len(PERMISSION_REGISTRY)


def reset():
    """Test helper — the registry is process-global."""
    PERMISSION_REGISTRY.clear()
