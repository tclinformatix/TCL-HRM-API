from django.contrib import admin
from . models import *
# Register your models here.
# testing push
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


@admin.register(BiotimePunch)
class BiotimePunchAdmin(admin.ModelAdmin):
    """
    Raw punches, read-only.

    These are the source facts every attendance figure derives from, so being able to
    look one up - "did the device actually record this person at 06:04?" - is the
    fastest way to settle a dispute. They are never edited here: a punch is what the
    device reported. Correct attendance through regularization instead.
    """

    list_display = ['punch_time', 'emp_code', 'employee', 'get_punch_state_display',
                    'area_alias', 'terminal_alias', 'upload_time', 'source']
    list_filter = ['source', 'punch_state', 'area_alias', 'company']
    search_fields = ('emp_code', 'employee__employee_id', 'terminal_sn')
    date_hierarchy = 'punch_time'
    list_select_related = ('employee',)
    readonly_fields = [f.name for f in BiotimePunch._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(BiotimeSyncState)
class BiotimeSyncStateAdmin(admin.ModelAdmin):
    """Health of the real-time poll. ``consecutive_failures`` is the alerting signal."""

    list_display = ['company', 'enabled', 'last_poll_at', 'last_reconcile_at',
                    'last_punch_time_seen', 'punches_ingested_total',
                    'consecutive_failures', 'last_error_at']
    list_filter = ['enabled']
    readonly_fields = ['last_poll_at', 'last_reconcile_at', 'last_sweep_at',
                       'last_punch_time_seen', 'punches_ingested_total',
                       'last_error', 'last_error_at', 'consecutive_failures']


@admin.register(AttendanceRecomputeQueue)
class AttendanceRecomputeQueueAdmin(admin.ModelAdmin):
    """
    Days waiting to be rebuilt.

    Normally empty - the drain task clears it within a minute. Rows that linger with a
    rising ``attempts`` and a ``last_error`` are the dead-letter signal.
    """

    list_display = ['employee', 'date', 'reason', 'attempts', 'created_at']
    list_filter = ['reason']
    search_fields = ('employee__employee_id',)
    date_hierarchy = 'date'
    list_select_related = ('employee',)
