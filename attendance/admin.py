from django.contrib import admin
from . models import *
# Register your models here.

from django.contrib import admin
from .models import AttendanceSettings

@admin.register(AttendanceSettings)
class AttendanceSettingsAdmin(admin.ModelAdmin):
    list_display = ['id', 'company', 'standard_work_hours','week_start_date', 'created_at']
@admin.register(WorkShift)
class WorkShiftAdmin(admin.ModelAdmin):
    list_display = [
        'pk',
        'name', 
        'start_time', 
        'end_time', 
        'break_duration_minutes',
        'grace_period_minutes', 
        'flexible_hours', 
        'is_night_shift',
        'repeat_late_schedule'
    ]

@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
   list_display = [
        'id',    
        'employee',
        'date', 
        'status',
        'is_locked',
        'check_in_time',
        'check_out_time', 
        'workhours',
        'overtime_hours',
        'is_regularized',
        'late_minutes'
    ]
   date_hierarchy = 'date'

   list_filter = [
        'status',
        'is_locked',
        ('employee__employee_working_location', admin.RelatedOnlyFieldListFilter),
    ]
   search_fields=(
         'employee__employee_id',
    )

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
   search_fields=(
         'employee__employee_id',
    )
   autocomplete_fields = [
        'attendance_record',
        'employee',
        'reviewed_by',
        'requested_leave_type',
    ]

@admin.register(BioTime)
class BioTimeAdmin(admin.ModelAdmin):
   pass
