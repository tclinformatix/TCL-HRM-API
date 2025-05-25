from django.contrib import admin
from . models import *
# Register your models here.

from django.contrib import admin
from .models import AttendanceSettings

@admin.register(AttendanceSettings)
class AttendanceSettingsAdmin(admin.ModelAdmin):
    list_display = ['id', 'company', 'standard_work_hours', 'created_at']
@admin.register(WorkShift)
class WorkShiftAdmin(admin.ModelAdmin):
    pass

@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    pass

@admin.register(AttendanceRegularizationRequest)
class AttendanceRegularizationRequestAdmin(admin.ModelAdmin):
    pass

@admin.register(BioTime)
class BioTimeAdmin(admin.ModelAdmin):
    pass