from django.db import models
from django.conf import settings
from django.utils import timezone
from business_company.models import Company
from employee.models import EmployeeBasicInformation
import uuid
from authentication.models import HRMUser

class FCMDevice(models.Model):

    DEVICE_TYPES = (
        ('android', 'Android'),
        ('ios', 'iOS'),
        ('web', 'Web'),
    )
    
    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE, related_name='fcm_devices')
    # The Firebase Installation ID FCM sends to, as delivered by the client's
    # register()/onRegistered(). Registration tokens are no longer accepted.
    fid = models.CharField(max_length=255, unique=True)
    device_type = models.CharField(max_length=10, choices=DEVICE_TYPES)
    device_name = models.CharField(max_length=255, blank=True, null=True)
    # Optional client-supplied install id, for display and search only.
    device_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    # The login session (JWT `sid`) this FID was registered under. Ending
    # that session switches it off.
    sid = models.CharField(max_length=64, blank=True, null=True, db_index=True)
    app_version = models.CharField(max_length=50, blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['user', 'is_active']),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.device_type}"

class Notification(models.Model):

    NOTIFICATION_TYPES = (
        ('info', 'Info'),
        ('success', 'Success'),
        ('warning', 'Warning'),
        ('error', 'Error'),
        ('announcement', 'Announcement'),
        ('reminder', 'Reminder'),
        ('alert', 'Alert'),
        ('system', 'System'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPES, default='info')
    title = models.CharField(max_length=255)
    description = models.TextField()
    link = models.URLField(blank=True, null=True, help_text="Optional link/URL")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, null=True, blank=True)
    created_by = models.ForeignKey(
        HRMUser, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='created_notifications'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'created_at'])
        ]

    def __str__(self):
        return f"{self.id} - {self.title}"

class UserNotification(models.Model):

    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name='user_notifications')
    notification_to = models.ForeignKey(
        HRMUser, 
        on_delete=models.CASCADE, 
        related_name='notifications'
    )
    read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    push_sent = models.BooleanField(default=False)
    push_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('notification', 'notification_to')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['notification_to', 'read']),
            models.Index(fields=['notification_to', 'created_at']),
        ]

    def __str__(self):
        status = "Read" if self.read else "Unread"
        return f"{self.notification_to.username} - {self.notification.title} ({status})"
    
    def mark_as_read(self):
        """Mark this notification as read"""
        if not self.read:
            self.read = True
            self.read_at = timezone.now()
            self.save(update_fields=['read', 'read_at'])
    
    def mark_as_unread(self):
        """Mark this notification as unread"""
        if self.read:
            self.read = False
            self.read_at = None
            self.save(update_fields=['read', 'read_at'])