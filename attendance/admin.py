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
    list_display = [
        'name', 
        'start_time', 
        'end_time', 
        'break_duration_minutes',
        'grace_period_minutes', 
        'flexible_hours', 
        'is_night_shift'
    ]

@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
   list_display = [
        'id',    
        'employee',
        'date', 
        'status',
        'check_in_time',
        'check_out_time', 
        'workhours',
        'overtime_hours',
        'is_regularized'
    ]

@admin.register(AttendanceRegularizationRequest)
class AttendanceRegularizationRequestAdmin(admin.ModelAdmin):
   list_display = [
        'employee',
        'date',
        'requested_check_in_time',
        'requested_check_out_time',
        'reviewed_at',
        'created_at'
    ]

@admin.register(BioTime)
class BioTimeAdmin(admin.ModelAdmin):
   pass

@admin.register(AttendanceRegularizationApprovalWorkflow)
class AttendanceRegularizationApprovalWorkflowAdmin(admin.ModelAdmin):
   pass

@admin.register(ApprovalRequest)
class ApprovalRequestAdmin(admin.ModelAdmin):
   pass

@admin.register(ApprovalAction)
class ApprovalActionAdmin(admin.ModelAdmin):
   pass