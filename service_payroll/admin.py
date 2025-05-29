from django.contrib import admin
from django.utils.html import format_html
from django.utils import timezone
from .models import *

@admin.register(PayrollSettings)
class PayrollSettingsAdmin(admin.ModelAdmin):
    list_display = [
        'company', 
        'payroll_frequency', 
        'currency', 
        'overtime_calculation_enabled',
        'tax_calculation_enabled',
        'created_at'
    ]
    
    list_filter = [
        'payroll_frequency',
        'currency', 
        'overtime_calculation_enabled',
        'tax_calculation_enabled',
        'auto_calculate_statutory_deductions',
        'allow_negative_pay',
        'round_to_nearest_cent',
        'created_at'
    ]
    
    search_fields = [
        'company__name',
        'company__short_name',
        'currency'
    ]
    
    readonly_fields = ['created_at', 'updated_at']
    
    fieldsets = (
        ('Company Information', {
            'fields': ('company',)
        }),
        ('Payroll Configuration', {
            'fields': (
                'payroll_frequency',
                'currency',
            )
        }),
        ('Pay Period Settings', {
            'fields': (
                'pay_period_start_day',
                'pay_period_end_day',
                'default_payment_date',
            )
        }),
        ('Overtime Settings', {
            'fields': (
                'overtime_calculation_enabled',
                'standard_working_hours_per_day',
                'overtime_multiplier',
            )
        }),
        ('Tax and Deduction Settings', {
            'fields': (
                'tax_calculation_enabled',
                'auto_calculate_statutory_deductions',
            )
        }),
        ('Other Settings', {
            'fields': (
                'allow_negative_pay',
                'round_to_nearest_cent',
            )
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def has_add_permission(self, request):
        """Check if user can add payroll settings"""
        return request.user.is_superuser or request.user.has_perm('payroll.add_payrollsettings')
    
    def has_change_permission(self, request, obj=None):
        """Check if user can change payroll settings"""
        return request.user.is_superuser or request.user.has_perm('payroll.change_payrollsettings')
    
    def has_delete_permission(self, request, obj=None):
        """Check if user can delete payroll settings"""
        return request.user.is_superuser or request.user.has_perm('payroll.delete_payrollsettings')
    
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        return super().get_queryset(request).select_related('company')
@admin.register(PayPeriod)
class PayPeriodAdmin(admin.ModelAdmin):
    list_display = [
        'period_name',
        'company', 
        'start_date',
        'end_date',
        'payment_date',
        'status_badge',
        'days_count',
        'created_at'
    ]
    
    list_filter = [
        'status',
        'company',
        'start_date',
        'end_date',
        'payment_date',
        'created_at'
    ]
    
    search_fields = [
        'period_name',
        'company__name',
        'company__short_name'
    ]
    
    readonly_fields = ['created_at', 'updated_at', 'days_count_display']
    
    date_hierarchy = 'start_date'
    
    ordering = ['-start_date', 'company']
    
    fieldsets = (
        ('Basic Information', {
            'fields': (
                'company',
                'period_name',
            )
        }),
        ('Period Dates', {
            'fields': (
                'start_date',
                'end_date',
                'payment_date',
                'days_count_display',
            )
        }),
        ('Status & Processing', {
            'fields': (
                'status',
                'payroll_processed_date',
                'payroll_finalized_date',
            )
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_processing', 'mark_as_closed', 'mark_as_open']
    
    def status_badge(self, obj):
        """Display status as colored badge"""
        color_map = {
            'OPEN': 'green',
            'PROCESSING': 'orange',
            'CLOSED': 'blue',
            'FINALIZED': 'purple'
        }
        color = color_map.get(obj.status, 'gray')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 8px; border-radius: 3px; font-size: 12px;">{}</span>',
            color,
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'status'
    
    def days_count(self, obj):
        """Calculate and display number of days in period"""
        if obj.start_date and obj.end_date:
            return (obj.end_date - obj.start_date).days + 1
        return 0
    days_count.short_description = 'Days'
    
    def days_count_display(self, obj):
        """Display days count in readonly field"""
        if obj.start_date and obj.end_date:
            return f"{(obj.end_date - obj.start_date).days + 1} days"
        return "N/A"
    days_count_display.short_description = 'Period Length'
    
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        return super().get_queryset(request).select_related('company')
    
    def has_add_permission(self, request):
        """Check if user can add pay periods"""
        return request.user.is_superuser or request.user.has_perm('payroll.add_payperiod')
    
    def has_change_permission(self, request, obj=None):
        """Check if user can change pay periods"""
        return request.user.is_superuser or request.user.has_perm('payroll.change_payperiod')
    
    def has_delete_permission(self, request, obj=None):
        """Check if user can delete pay periods"""
        # Only allow deletion of OPEN periods
        if obj and obj.status != 'OPEN':
            return False
        return request.user.is_superuser or request.user.has_perm('payroll.delete_payperiod')
    
    # Custom admin actions
    def mark_as_processing(self, request, queryset):
        """Mark selected pay periods as processing"""
        updated = 0
        for pay_period in queryset.filter(status='OPEN'):
            pay_period.status = 'PROCESSING'
            pay_period.payroll_processed_date = timezone.now()
            pay_period.save()
            updated += 1
        
        self.message_user(
            request,
            f'{updated} pay period(s) marked as processing.'
        )
    mark_as_processing.short_description = "Mark selected periods as Processing"
    
    def mark_as_closed(self, request, queryset):
        """Mark selected pay periods as closed"""
        updated = 0
        for pay_period in queryset.filter(status__in=['OPEN', 'PROCESSING']):
            pay_period.status = 'CLOSED'
            if not pay_period.payroll_processed_date:
                pay_period.payroll_processed_date = timezone.now()
            pay_period.save()
            updated += 1
        
        self.message_user(
            request,
            f'{updated} pay period(s) marked as closed.'
        )
    mark_as_closed.short_description = "Mark selected periods as Closed"
    
    def mark_as_open(self, request, queryset):
        """Mark selected pay periods as open (only if not finalized)"""
        updated = 0
        for pay_period in queryset.exclude(status='FINALIZED'):
            pay_period.status = 'OPEN'
            pay_period.payroll_processed_date = None
            pay_period.payroll_finalized_date = None
            pay_period.save()
            updated += 1
        
        self.message_user(
            request,
            f'{updated} pay period(s) marked as open.'
        )
    mark_as_open.short_description = "Mark selected periods as Open"
    
    def save_model(self, request, obj, form, change):
        """Custom save logic"""
        try:
            # Validate the model before saving
            obj.full_clean()
            super().save_model(request, obj, form, change)
        except Exception as e:
            self.message_user(
                request,
                f'Error saving pay period: {str(e)}',
                level='ERROR'
            )
            raise
    
    class Media:
        css = {
            'all': ('admin/css/custom_admin.css',)  # Add custom CSS if needed
        }
