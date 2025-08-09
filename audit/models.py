from django.db import models
from django.contrib.auth import get_user_model
from django.utils import timezone
import uuid

# Create your models here.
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
    )
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='crud_logs')
    action = models.CharField(max_length=1000, choices=ACTION_CHOICES)
    operation=models.TextField(blank=True, null=True, help_text="Optional operation description for the action")
    model_name = models.CharField(max_length=1000)
    record_id = models.CharField(max_length=1000,null=True, blank=True, help_text="ID of the record being modified")
    timestamp = models.DateTimeField(default=timezone.now)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    changes = models.JSONField(null=True, blank=True, help_text="JSON representation of the changes made")
    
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
        ]
    
    def __str__(self):
        return f"{self.get_action_display()} on {self.model_name}:{self.record_id} by {self.user or 'Anonymous'}"