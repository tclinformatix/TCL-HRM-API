from django.apps import AppConfig


class DashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "dashboard"
    verbose_name = "Analytics Workspace"

    def ready(self):
        # Importing the providers package is what populates the registry; the
        # `@register` decorators run at import time, exactly as
        # `@require_permission` does for the permission registry.
        from dashboard import providers, signals  # noqa: F401
        from dashboard.manifest import catalog

        # Fail at startup, not at request time, if a widget's `requires` has
        # drifted from its provider's. The alternative is a tile that 403s for
        # some users and not others, which is very hard to see in a browser.
        catalog.validate()

        # Widget-level permission pairs are checked in Python, not by a
        # decorator, so the registry cannot see them -- and what the registry
        # cannot see, `sync_permissions` never makes grantable.
        catalog.register_requirements()
