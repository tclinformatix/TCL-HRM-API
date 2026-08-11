import logging

from django.apps import AppConfig
from django.db.models.signals import post_migrate

logger = logging.getLogger(__name__)


def warn_on_permission_drift(sender, **kwargs):
    """
    After every migrate, say what the code enforces but nobody can grant.

    The failure this exists for is silent: add `@require_permission('x', 'y')`,
    deploy, and the endpoint returns 403 to every non-superuser forever with
    nothing anywhere naming the cause. Deploys run migrate, so this is the one
    place guaranteed to be reached.

    Deliberately read-only and network-free — a migrate must never make an
    outbound request or write authorisation data as a side effect. Stored
    snapshots stand in for the remote sources; a run of
    `reconcile_permissions` refreshes them.
    """
    from django.db import connection

    from . import reconcile, sources

    try:
        # First migrate on an empty database: the tables this reads do not
        # exist yet, and failing here would break the initial deploy.
        if 'manage_permissions_feature' not in connection.introspection.table_names():
            return

        snapshots = [sources.local_registry()] + sources.stored_snapshots()
        plan = reconcile.collect(snapshots, exhaustive=False)
        drift = reconcile.analyse(plan)

        summary = reconcile.summarise(drift)
        if summary:
            logger.warning(
                "PERMISSIONS: %s. Run `manage.py reconcile_permissions` to see them, "
                "`--apply` to fix.", summary,
            )
    except Exception:
        # A reporting aid must never be able to fail a deploy or a test run.
        logger.exception("Permission drift check failed (non-fatal)")


class ManagePermissionsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'manage_permissions'

    def ready(self):
        # Registers the cache-invalidation receivers. Without this, a revoked
        # permission keeps working until the cache entry expires.
        from . import signals  # noqa: F401

        post_migrate.connect(warn_on_permission_drift, sender=self)
