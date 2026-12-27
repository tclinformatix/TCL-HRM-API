"""
Reconcile the permission tables against everything that declares a requirement.

Three sources decide what should exist:

  * the frontend menu tree      -> Feature rows and their hierarchy
  * this service's decorators   -> Action rows and (feature, action) pairs
  * each sibling service        -> its own features, actions and pairs

Previously each was a separate command with its own copy of the upsert logic,
and they had to be run in the right order across two repositories: a pair whose
Feature row did not exist yet was silently skipped, so running the permission
sync before the feature syncs produced a smaller result and reported the
shortfall as an easily-missed block of text. This module owns the whole thing —
collect every source, analyse once, then write in dependency order inside one
transaction — so ordering is an implementation detail rather than something an
operator has to remember.

Nothing here talks to the network or reads argv; sources are fetched by
`sources.py` and handed in. That keeps `apply()` testable and lets the
post-migrate drift warning run the same analysis with no I/O at all.
"""
import logging
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Count

from .constants import humanise_action
from .models import Action, Feature, Permission
from .registry import REFERENCED_FEATURES, SENTINEL_FEATURES

logger = logging.getLogger(__name__)


@dataclass
class Snapshot:
    """What one source says it requires, normalised."""

    source: str
    # name -> {'label': str|None, 'parent': str|None, 'origin': str}
    features: dict = field(default_factory=dict)
    # {(feature_name, action_name)}
    pairs: set = field(default_factory=set)
    # True when this is a remembered copy rather than a live read.
    from_cache: bool = False
    stale: bool = False
    error: str = ''

    @property
    def ok(self):
        return not self.error

    @property
    def actions(self):
        return {action for _feature, action in self.pairs}


@dataclass
class Plan:
    """The merged view of every source, plus where each feature came from."""

    features: dict = field(default_factory=dict)
    pairs: set = field(default_factory=set)
    snapshots: list = field(default_factory=list)
    # False when the caller deliberately consulted only some sources — a
    # single-source run cannot conclude anything about what is unused.
    exhaustive: bool = True

    @property
    def actions(self):
        return {action for _feature, action in self.pairs}

    @property
    def complete(self):
        """
        Every source this run intended to consult was heard from, recently.

        A remembered copy counts — the declarations are still there. A *stale*
        one does not: it may predate the change that would explain why
        something now looks unrequired, and this flag is what gates the only
        destructive option the command has.
        """
        return self.exhaustive and all(s.ok and not s.stale for s in self.snapshots)

    def snapshot(self, source):
        for snapshot in self.snapshots:
            if snapshot.source == source:
                return snapshot
        return None


@dataclass
class Drift:
    """The gap between what the sources declare and what the database holds."""

    # A decorator guards a feature nothing declares — a permanent 403 for every
    # non-superuser, and the single most important line of any report.
    orphan_features: list = field(default_factory=list)
    missing_features: list = field(default_factory=list)
    relabels: list = field(default_factory=list)
    reparents: list = field(default_factory=list)
    missing_actions: list = field(default_factory=list)
    # Pairs the code enforces that no admin can grant, because no row exists.
    not_grantable: list = field(default_factory=list)
    unused_actions: list = field(default_factory=list)
    unused_features: list = field(default_factory=list)
    # Permission rows no source declares, as (feature, action, roles, users holding it).
    undeclared_permissions: list = field(default_factory=list)
    # Active features nothing uses any more, as (feature, label, roles, users holding it directly).
    retirable_features: list = field(default_factory=list)
    # Switched-off features a source declares, so apply() turns them back on.
    inactive_features: list = field(default_factory=list)
    stale_sources: list = field(default_factory=list)
    failed_sources: list = field(default_factory=list)

    @property
    def blocking(self):
        """Drift that leaves an endpoint ungrantable. Drives `--check`'s exit code."""
        return bool(self.orphan_features or self.not_grantable or self.missing_features)

    @property
    def writes_pending(self):
        return bool(
            self.missing_features or self.missing_actions
            or self.not_grantable or self.relabels or self.inactive_features
        )


# ----------------------------------------------------------------------------
# collect


def collect(snapshots, exhaustive=True):
    """
    Merge every source into one view.

    Later sources never clobber an earlier feature's label or parent — the menu
    is authoritative for HRM's own tree, and a sibling service declaring a name
    that already exists must not silently re-home it.

    `exhaustive=False` marks a deliberately partial run (one of the
    single-source wrapper commands), which suppresses the "nothing requires
    this" analysis rather than letting it draw a conclusion from half the data.
    """
    plan = Plan(snapshots=list(snapshots), exhaustive=exhaustive)

    for snapshot in snapshots:
        if not snapshot.ok:
            continue
        for name, spec in snapshot.features.items():
            if name in SENTINEL_FEATURES:
                # 'restricted' guards ~20 endpoints precisely *because* no such
                # Feature exists, which makes them superuser-only. Creating it
                # would unlock all of them at once.
                continue
            plan.features.setdefault(name, spec)
        plan.pairs |= {
            pair for pair in snapshot.pairs if pair[0] not in SENTINEL_FEATURES
        }

    return plan


# ----------------------------------------------------------------------------
# analyse


def analyse(plan, max_snapshot_age=None):
    """Compare the merged plan against the database. Reads only."""
    drift = Drift()

    for snapshot in plan.snapshots:
        if not snapshot.ok:
            drift.failed_sources.append((snapshot.source, snapshot.error))
        elif snapshot.stale:
            drift.stale_sources.append(snapshot.source)

    existing_features = {f.name: f for f in Feature.objects.all()}
    existing_actions = set(Action.objects.values_list('name', flat=True))
    existing_pairs = set(
        Permission.objects.values_list('feature__name', 'action__name')
    )

    for name, spec in sorted(plan.features.items()):
        feature = existing_features.get(name)
        if feature is None:
            drift.missing_features.append(name)
            continue
        # Only an authoritative `label` counts. `label_if_new` is a slug-derived
        # placeholder from a service registry, which must never overwrite a name
        # the menu supplied.
        label = spec.get('label')
        if label and feature.description != label:
            drift.relabels.append((name, feature.description, label))
        # Only an authoritative `parent` is a conflict. `parent_if_new` is a
        # fallback home offered by a service for features nothing else placed,
        # so an existing feature keeping its menu parent is the correct outcome,
        # not drift worth reporting.
        parent = spec.get('parent')
        current = feature.parent_feature.name if feature.parent_feature_id else None
        if parent is not None and current != parent:
            drift.reparents.append((name, current, parent))

    declared = set(plan.features) | {feature for feature, _ in plan.pairs}
    drift.inactive_features = sorted(
        name for name in declared
        if name in existing_features and not existing_features[name].is_active
    )

    # Everything that will exist once this run's features are created.
    will_exist = set(existing_features) | set(plan.features)

    drift.orphan_features = sorted(
        {feature for feature, _ in plan.pairs} - will_exist
    )
    drift.missing_actions = sorted(plan.actions - existing_actions)
    drift.not_grantable = sorted(
        pair for pair in plan.pairs
        if pair[0] in will_exist and pair not in existing_pairs
    )

    # "Nothing requires this" is only answerable when every source was heard
    # from. Measured against HRM's decorators alone it was actively wrong —
    # ERP's post/release/cancel/resubmit and five other verbs all looked
    # unused, and --prune-orphan-actions would have deactivated them. Staying
    # silent during a partial run is the difference between a stale report and
    # a destructive one.
    if plan.complete:
        undeclared = existing_actions - plan.actions
        # Backend decorators are not the only consumer: the frontend's
        # PageAccessGuard and useModulePermissions check (feature, action) pairs
        # that no decorator declares, and on this database 558 of the 559
        # undeclared rows are actively granted. So an action being undeclared
        # says nothing on its own — only an undeclared action that nobody holds
        # is safe to call unused.
        drift.unused_actions = sorted(undeclared - _granted_action_names())
        drift.unused_features = sorted(
            set(existing_features) - set(plan.features)
            - {feature for feature, _ in plan.pairs}
        )
        drift.undeclared_permissions = _undeclared_permissions(plan.pairs)
        drift.retirable_features = _retirable_features(existing_features, declared)

    return drift


def _undeclared_permissions(declared):
    """Existing Permission rows outside `declared`, with how many roles and users hold each."""
    rows = Permission.objects.annotate(
        roles=Count('role_permissions__role', distinct=True),
        users=Count('user_permissions_direct__user', distinct=True),
    ).values_list('feature__name', 'action__name', 'roles', 'users')
    return sorted(row for row in rows if row[:2] not in declared)


def _retirable_features(existing, declared):
    """
    Active features no source declares and no code reads.

    Whole features only: a page still in use may check an action no decorator
    declares, so its undeclared permissions are reported but never retired.
    An ancestor of a kept feature stays, or its children would leave the tree.
    """
    by_pk = {feature.pk: feature for feature in existing.values()}
    keep = set()
    for name in (declared | REFERENCED_FEATURES) & set(existing):
        feature = existing[name]
        while feature is not None and feature.name not in keep:
            keep.add(feature.name)
            feature = by_pk.get(feature.parent_feature_id)

    names = [name for name, feature in existing.items()
             if feature.is_active and name not in keep]
    return list(
        Feature.objects.filter(name__in=names).annotate(
            roles=Count('permissions__role_permissions__role', distinct=True),
            users=Count('permissions__user_permissions_direct__user', distinct=True),
        ).order_by('name').values_list('name', 'description', 'roles', 'users')
    )


def _granted_action_names():
    """Actions currently held by some role or user, directly or otherwise."""
    from .models import RolePermission, UserPermission

    granted = set(
        RolePermission.objects.values_list('permission__action__name', flat=True)
    )
    granted |= set(
        UserPermission.objects.values_list('permission__action__name', flat=True)
    )
    granted.discard(None)
    return granted


# ----------------------------------------------------------------------------
# apply


@transaction.atomic
def apply(plan, drift, force_reparent=False, relabel=True,
          company_ids=None, prune_orphan_actions=False, retire_undeclared=False):
    """
    Write the plan in dependency order: features, then actions, then pairs.

    Doing all three in one transaction is what removes the ordering trap — a
    feature created here is available to the permission pass in the same run,
    which is exactly what the separate commands could not guarantee.
    """
    created_features, created_actions, created_permissions = [], [], []
    moved, relabelled, pruned, retired = [], [], [], []

    existing = {f.name: f for f in Feature.objects.all()}

    # Pass 1: create every missing feature parentless, so a child never has to
    # wait for a parent that appears later in the dict.
    for name in drift.missing_features:
        spec = plan.features.get(name) or {}
        existing[name] = Feature.objects.create(
            name=name,
            description=spec.get('label'),
            source=spec.get('origin') or 'hrm',
        )
        created_features.append(name)

    # Pass 2: link parents and apply label changes.
    for name, spec in plan.features.items():
        feature = existing.get(name)
        if feature is None:
            continue

        fields = []
        is_new = name in created_features
        label = spec.get('label') or (spec.get('label_if_new') if is_new else None)
        if relabel and label and feature.description != label:
            feature.description = label
            fields.append('description')

        # A service's fallback root only applies to a feature being created
        # here; anything already placed keeps the parent the menu gave it.
        parent_name = spec.get('parent') or (spec.get('parent_if_new') if is_new else None)
        current = feature.parent_feature.name if feature.parent_feature_id else None
        if parent_name and current != parent_name:
            # An existing feature only moves branch on an explicit instruction;
            # a source disagreeing about hierarchy must not silently re-home a
            # live feature and take its grants with it.
            if is_new or force_reparent:
                parent = existing.get(parent_name)
                if parent is not None and parent.pk != feature.pk:
                    feature.parent_feature = parent
                    fields.append('parent_feature')
                    if not is_new:
                        moved.append(name)

        if fields:
            feature.save(update_fields=fields)
            if 'description' in fields and name not in created_features:
                relabelled.append(name)

    # Declared again after being retired. Covers features only a decorator names,
    # which are not in `plan.features`. Saved one by one so the signals fire.
    for name in drift.inactive_features:
        feature = existing[name]
        feature.is_active = True
        feature.save(update_fields=['is_active'])

    # Pass 3: actions.
    for name in drift.missing_actions:
        Action.objects.get_or_create(
            name=name, defaults={'display_name': humanise_action(name)},
        )
        created_actions.append(name)

    for action in Action.objects.filter(display_name=''):
        action.display_name = humanise_action(action.name)
        action.save(update_fields=['display_name'])

    # Pass 4: the pairs that make each requirement grantable at all.
    features = {f.name: f for f in Feature.objects.all()}
    actions = {a.name: a for a in Action.objects.all()}

    for feature_name, action_name in drift.not_grantable:
        feature = features.get(feature_name)
        action = actions.get(action_name)
        if feature is None or action is None:
            continue
        permission, created = Permission.objects.get_or_create(
            feature=feature, action=action,
            defaults={'permission_name': f"{feature_name}:{action_name}"},
        )
        if created:
            created_permissions.append(f"{feature_name}:{action_name}")
            if company_ids:
                permission.company.set(company_ids)

    if prune_orphan_actions and drift.unused_actions:
        Action.objects.filter(name__in=drift.unused_actions).update(is_active=False)
        # .update() sends no signal; switched-off actions change effective sets.
        from .cache import bump_version
        transaction.on_commit(bump_version)
        pruned = list(drift.unused_actions)

    if retire_undeclared:
        # Switched off, never deleted: the grants survive, so this can be undone.
        for name, *_ in drift.retirable_features:
            feature = features[name]
            feature.is_active = False
            feature.save(update_fields=['is_active'])
            retired.append(name)

    return {
        'features_created': created_features,
        'features_reactivated': list(drift.inactive_features),
        'features_retired': retired,
        'features_reparented': moved,
        'features_relabelled': relabelled,
        'actions_created': created_actions,
        'actions_pruned': pruned,
        'permissions_created': created_permissions,
    }


# ----------------------------------------------------------------------------
# reporting


def format_report(plan, drift, applied=None, verbose=False, undeclared=False, retire=False):
    """
    Human-readable drift report.

    Returns (style, line) pairs rather than writing anything, so the same
    report can go to a command's stdout, a test assertion or a log line.
    Style names are Django's `management.color.Style` attributes.
    """
    lines = []

    def add(text='', style=None):
        lines.append((style, text))

    add('Permission reconciliation', 'MIGRATE_HEADING')
    for snapshot in plan.snapshots:
        if not snapshot.ok:
            add(f"  {snapshot.source:<14} FAILED — {snapshot.error}", 'ERROR')
        else:
            note = ' (remembered copy)' if snapshot.from_cache else ''
            note += ' STALE' if snapshot.stale else ''
            add(f"  {snapshot.source:<14} {len(snapshot.features):>4} features, "
                f"{len(snapshot.pairs):>4} pairs{note}")
    add(f"  {'merged':<14} {len(plan.features):>4} features, {len(plan.pairs):>4} pairs")

    if drift.orphan_features:
        add()
        add(f"ORPHAN FEATURES ({len(drift.orphan_features)}) — a decorator guards a feature "
            "nothing declares, so these endpoints deny every non-superuser:", 'ERROR')
        for name in drift.orphan_features:
            add(f"  - {name}")

    if drift.missing_features:
        add()
        add(f"NEW FEATURES ({len(drift.missing_features)}):", 'WARNING')
        for name in drift.missing_features[:40]:
            add(f"  - {name}")
        if len(drift.missing_features) > 40:
            add(f"  ... and {len(drift.missing_features) - 40} more")

    if drift.inactive_features:
        add()
        add(f"SWITCHED OFF BUT IN USE ({len(drift.inactive_features)}) — --apply turns these "
            "back on:", 'WARNING')
        for name in drift.inactive_features:
            add(f"  - {name}")

    if drift.missing_actions:
        add()
        add(f"NEW ACTIONS ({len(drift.missing_actions)}): "
            f"{', '.join(drift.missing_actions)}", 'WARNING')

    if drift.not_grantable:
        add()
        add(f"NOT GRANTABLE ({len(drift.not_grantable)}) — the code enforces it but no "
            "permission row exists, so no admin can grant it:", 'WARNING')
        for feature, action in drift.not_grantable[:40]:
            add(f"  - {feature}:{action}")
        if len(drift.not_grantable) > 40:
            add(f"  ... and {len(drift.not_grantable) - 40} more")

    if drift.relabels:
        add()
        add(f"LABEL CHANGES ({len(drift.relabels)}):", 'WARNING')
        for name, old, new in drift.relabels[:20]:
            add(f"  - {name}: {old or '(none)'} -> {new}")
        if len(drift.relabels) > 20:
            add(f"  ... and {len(drift.relabels) - 20} more")

    if drift.reparents:
        add()
        add("RE-PARENT CONFLICTS — a live feature would move branch:", 'WARNING')
        for name, old, new in drift.reparents:
            add(f"  - {name}: {old or '(root)'} -> {new or '(root)'}")
        add("  Skipped unless --force-reparent.")

    if drift.stale_sources:
        add()
        add(f"STALE SOURCES: {', '.join(drift.stale_sources)} — using a remembered copy "
            "older than the age limit. Verify the service is deploying.", 'WARNING')

    if drift.failed_sources:
        add()
        add("UNREACHABLE SOURCES — reconciled without them:", 'ERROR')
        for source, error in drift.failed_sources:
            add(f"  - {source}: {error}")

    if verbose and drift.unused_actions:
        add()
        add(f"Unused actions ({len(drift.unused_actions)}) — no source declares them and "
            f"nobody holds them: {', '.join(drift.unused_actions)}")
    if verbose and drift.unused_features:
        add()
        add(f"Features nothing declares ({len(drift.unused_features)}). Usually menu-only "
            "parents whose access the frontend guards rather than a decorator, so this is "
            "not a removal list.")

    if undeclared:
        add()
        if not plan.complete:
            add("Undeclared permissions: not reported, because not every source was read.", 'WARNING')
        else:
            rows = drift.undeclared_permissions
            add(f"UNDECLARED PERMISSIONS ({len(rows)}) — rows no source declares any more. The "
                "frontend may still check one, so review them before removing a grant:", 'WARNING')
            for feature, action, roles, users in rows:
                add(f"  - {feature}:{action}  ({roles} role(s), {users} user(s))")

    if retire:
        rows = drift.retirable_features
        add()
        add(f"FEATURES TO RETIRE ({len(rows)}) — nothing uses them any more. They are switched "
            "off, not deleted, and their grants are kept:", 'WARNING')
        for name, label, roles, users in rows:
            add(f"  - {name}  [{label or 'no label'}]  ({roles} role(s), {users} direct user(s))")

    add()
    if applied is not None:
        add(f"Applied: {len(applied['features_created'])} feature(s), "
            f"{len(applied['actions_created'])} action(s), "
            f"{len(applied['permissions_created'])} permission(s) created.", 'SUCCESS')
        if applied['features_reparented']:
            add(f"         {len(applied['features_reparented'])} feature(s) re-parented.")
        if applied['actions_pruned']:
            add(f"         {len(applied['actions_pruned'])} action(s) deactivated.")
        if applied['features_reactivated']:
            add(f"         {len(applied['features_reactivated'])} feature(s) switched back on.")
        if applied['features_retired']:
            add(f"         {len(applied['features_retired'])} feature(s) retired.")
    elif drift.writes_pending or (retire and drift.retirable_features):
        add("Dry run — nothing written. Re-run with --apply.", 'NOTICE')
    else:
        add("Everything the code requires is already grantable.", 'SUCCESS')

    return lines


def summarise(drift):
    """One-line summary for the post-migrate warning."""
    parts = []
    if drift.orphan_features:
        shown = ', '.join(drift.orphan_features[:3])
        if len(drift.orphan_features) > 3:
            shown += f", +{len(drift.orphan_features) - 3} more"
        parts.append(f"{len(drift.orphan_features)} orphan feature(s) ({shown})")
    if drift.missing_features:
        parts.append(f"{len(drift.missing_features)} feature(s) missing")
    if drift.not_grantable:
        parts.append(f"{len(drift.not_grantable)} pair(s) not grantable")
    return '; '.join(parts)
