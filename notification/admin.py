from django.contrib import admin
from . models import *
# Register your models here.

@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display=('id','notification_type','title','description')
    search_fields = ('title', 'description')


@admin.register(UserNotification)
class UserNotificationAdmin(admin.ModelAdmin):
    list_display = ('id', 'notification', 'notification_to', 'read', 'read_at', 'push_sent', 'push_sent_at', 'created_at')
    list_filter = ('read', 'push_sent', 'created_at')
    autocomplete_fields = ('notification', 'notification_to')
    readonly_fields = ('created_at', 'read_at', 'push_sent_at')


