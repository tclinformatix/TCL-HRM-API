from django.contrib import admin
from . models import *
# Register your models here.

@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    pass

@admin.register(UserNotification)
class UserNotificationAdmin(admin.ModelAdmin):
    pass

@admin.register(FCMDevice)
class FCMDeviceAdmin(admin.ModelAdmin):
    list_display = ('user', 'device_type', 'device_name', 'is_active', 'updated_at')
    list_filter = ('device_type', 'is_active')
    search_fields = ('user__username', 'device_name', 'device_id', 'fid')
    raw_id_fields = ('user',)
