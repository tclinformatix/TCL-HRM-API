from django.contrib import admin
from . models import *
# Register your models here.

@admin.register(AttendanceSettings)
class AttendanceSettingsAdmin(admin.ModelAdmin):
    pass

@admin.register(WorkShift)
class WorkShiftAdmin(admin.ModelAdmin):
    pass

@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    pass

@admin.register(AttendanceRegularizationRequest)
class AttendanceRegularizationRequestAdmin(admin.ModelAdmin):
    pass