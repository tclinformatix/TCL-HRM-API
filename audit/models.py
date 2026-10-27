from django.conf import settings
from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone
import uuid

# READ rows were written on almost every list/retrieve request across ~60 views —
# the dominant source of audit noise and write load, and nothing reads them back.
# They are dropped here, at the one place every writer goes through, so the many
# `log_action('READ', ...)` call sites become harmless no-ops. Existing READ rows
# are kept. Opt back in per-environment if a compliance regime demands it.
LOG_READS = getattr(settings, 'AUDIT_LOG_READS', False)


def _is_dropped_read(action):
    return not LOG_READS and (action or '').upper() == 'READ'


class CRUDLogManager(models.Manager):

    def create(self, **kwargs):
        if _is_dropped_read(kwargs.get('action')):
            # Callers may use the return value, so hand back an unsaved row.
            return self.model(**kwargs)
        return super().create(**kwargs)

    def bulk_create(self, objs, *args, **kwargs):
        objs = [obj for obj in objs if not _is_dropped_read(obj.action)]
        if not objs:
            return []
        return super().bulk_create(objs, *args, **kwargs)


class CRUDLog(models.Model):
    
    User = get_user_model()
    
    """
    Model to track all Create, Read, Update, Delete operations in the system.
    This provides a complete audit trail of all data modifications.
    """
    ACTION_CHOICES = (
        ('CREATE', 'Create'),
        ('READ', 'Read'),
        ('UPDATE', 'Update'),
        ('DELETE', 'Delete'),
        # Access-control verbs. A permission change flattened into 'UPDATE' tells an
        # auditor nothing — these keep "who was given what" answerable.
        ('GRANT', 'Grant'),
        ('REVOKE', 'Revoke'),
        ('DENY', 'Deny'),
        ('ASSIGN', 'Assign'),
        ('UNASSIGN', 'Unassign'),
        ('SYNC', 'Sync'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='crud_logs')
    # `user` is SET_NULL, so without a cached name, removing an admin erases the
    # record of everything they granted. Captured at write time.
    user_display_name = models.CharField(max_length=255, blank=True, default='',
                                         help_text="Display name of the actor at the time of the action")
    action = models.CharField(max_length=1000, choices=ACTION_CHOICES)
    operation=models.TextField(blank=True, null=True, help_text="Optional operation description for the action")
    model_name = models.CharField(max_length=1000)
    record_id = models.TextField(null=True, blank=True, help_text="ID of the record being modified")
    timestamp = models.DateTimeField(default=timezone.now)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    changes = models.JSONField(null=True, blank=True, help_text="JSON representation of the changes made")

    objects = CRUDLogManager()

    class Meta:
        verbose_name = "CRUD Log"
        verbose_name_plural = "CRUD Logs"
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['user']),
            models.Index(fields=['action']),
            models.Index(fields=['model_name']),
            models.Index(fields=['record_id']),
            models.Index(fields=['timestamp']),
            # The object-history access path: one record's trail, newest first.
            models.Index(fields=['model_name', 'record_id', '-timestamp'],
                         name='audit_object_history_idx'),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding and _is_dropped_read(self.action):
            return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_action_display()} on {self.model_name}:{self.record_id} by {self.actor_label}"

    @property
    def actor_label(self):
        """Who performed this action, surviving deletion of the user row."""
        if self.user_display_name:
            return self.user_display_name
        return str(self.user) if self.user else 'Anonymous'

    def get_changed_fields(self):
        """Field names touched by this entry, for both `changes` shapes we emit."""
        if not self.changes:
            return []
        if isinstance(self.changes, list):
            return [c.get('field_name') or c.get('field') for c in self.changes if isinstance(c, dict)]
        if isinstance(self.changes, dict):
            return list(self.changes.keys())
        return []

    def get_change_summary(self):
        """Human-readable one-liner describing what changed."""
        fields = [f for f in self.get_changed_fields() if f]
        count = len(fields)
        if count == 0:
            return "No changes recorded"
        if count == 1:
            return f"Changed: {fields[0]}"
        if count <= 3:
            return f"Changed: {', '.join(fields)}"
        return f"Changed {count} fields: {', '.join(fields[:3])}, ..."