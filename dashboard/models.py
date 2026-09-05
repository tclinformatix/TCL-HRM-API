"""
Per-user dashboard preferences.

The `dashboard` app had no models at all -- it was pure read/aggregate code. This
is the one thing the workspace genuinely needs to persist: which tab a user lands
on, and the filter selections they want remembered between visits.

Deliberately NOT stored in the browser. A user who opens NEXORA on a laptop and
then a tablet expects the same landing tab, and `localStorage` cannot give them
that. It is also small, low-churn, per-user data -- exactly what a row is for.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class UserDashboardPreference(models.Model):
    """
    One row per user. Absent means "use the defaults", which is a valid state --
    a preference row is created on first save, never on login.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='dashboard_preference',
    )

    # The tab key to land on. Validated against the catalogue rather than a
    # `choices` list, so adding a tab does not need a migration.
    default_tab = models.CharField(max_length=64, blank=True, default='')

    # Widget keys the user pinned to the top of a tab, as {tab_key: [widget_key]}.
    pinned_widgets = models.JSONField(default=dict, blank=True)

    # Remembered filter selections, as {tab_key: {filter: value}}. Company and
    # location are stored as ids and re-validated against the caller's grant on
    # every read -- a remembered company the user has since lost access to must
    # not resurrect that access.
    saved_filters = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'user dashboard preference'
        verbose_name_plural = 'user dashboard preferences'

    def __str__(self):
        return f"{self.user} -> {self.default_tab or 'default'}"

    def clean(self):
        from dashboard.manifest.catalog import tab_keys

        if self.default_tab and self.default_tab not in tab_keys():
            raise ValidationError({
                'default_tab': f"Unknown dashboard tab: {self.default_tab!r}.",
            })
        for field_name in ('pinned_widgets', 'saved_filters'):
            value = getattr(self, field_name)
            if value is None:
                setattr(self, field_name, {})
            elif not isinstance(value, dict):
                raise ValidationError({field_name: 'Must be an object keyed by tab.'})
