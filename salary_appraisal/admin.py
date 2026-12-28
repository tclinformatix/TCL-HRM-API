from django.contrib import admin
from .models import *
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe

# Register your models here.

@admin.register(CompanySalaryAppraisalSettings)
class CompanySalaryAppraisalSettingsAdmin(admin.ModelAdmin):
    """Admin configuration for CompanySalaryAppraisalSettings model"""
    
    list_display = (
        'id',
        'company',
        'policy',
        'date',
        'month',
    )
    
    search_fields = (
        'company__name',
    )
    
    fieldsets = (
        ('Company', {
            'fields': ('company',)
        }),
        ('Settings', {
            'fields': ('policy', 'date', 'month', 'skip_employees'),
        }),
    )


@admin.register(SalaryAppraisal)
class SalaryAppraisalAdmin(admin.ModelAdmin):
    """Admin configuration for SalaryAppraisal model"""
    
    list_display = (
        'id',
        'employee',
        'company',
        'appraisal_type',
        'current_salary',
        'change_by',
        'final_salary',
        'approval_status',
        'is_applied',
        'auto_created_approval_status',
        'effective_from'
    )
    
    list_filter = (
        'appraisal_type',
        'is_applied',
        'company',
        'effective_from',
        'approval_status',
        'auto_created_approval_status'
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'employee', 'appraisal_type')
        }),
        ('Current Details', {
            'fields': (
                'current_salary',
                'current_designation',
                'current_salary_structure',
                'current_working_location',
                'current_department'
            )
        }),
        ('Change Details', {
            'fields': ('change_by', 'final_salary')
        }),
        ('Final Details', {
            'fields': (
                'final_designation',
                'final_salary_structure',
                'final_working_location',
                'final_department'
            )
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Status', {
            'fields': ('is_applied', 'applied_at')
        }),
        ('Auto Created',{
            'fields': ['auto_created']
        })
    )


@admin.register(SalaryIncrementRequest)
class SalaryIncrementRequestAdmin(admin.ModelAdmin):
    """Admin configuration for SalaryIncrementRequest model"""
    
    list_display = (
        'id',
        'employee_link',
        'company_link',
        'current_salary',
        'increment_percentage',
        'created_by_hr',
        'is_applied',
        'applied_at',
        'requested_final_salary',
        'status_badge',
        'created_at'
    )
    
    list_filter = (
        'status',
        'company',
        'created_at',
        'updated_at'
    )
    
    search_fields = (
        'employee__first_name',
        'employee__last_name',
        'employee__employee_id',
        'company__name'
    )
    
    readonly_fields = (
        'employee_requested_final_salary',
        'created_at',
        'updated_at'
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': (
                'company',
                'employee',
                'status',
                'created_by_hr',
                'remarks'
            )
        }),
        ('Salary Details', {
            'fields': (
                'current_salary',
                'increment_percentage',
                'is_final_salary_fixed',
                'employee_requested_final_salary'
            )
        }),
        ('Final Approved Details', {
            'fields': (
                'final_salary',
                'final_increment',
                'final_salary_structure',
                'final_designation',
                'final_working_location', 
                'final_department' 
            ),
            'classes': ('collapse',)
        }),
        ('Effective Period', { 
            'fields': (
                'effective_from',
                'effective_to'
            ),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': (
                'created_at',
                'updated_at'
            ),
            'classes': ('collapse',)
        })
    )
    
    def employee_link(self, obj):
        """Create clickable link to employee"""
        if obj.employee:
            url = reverse('admin:employee_employeebasicinformation_change', args=[obj.employee.pk])
            return format_html('<a href="{}">{}</a>', url, obj.employee.employee_full_name())
        return '-'
    employee_link.short_description = 'Employee'
    
    def company_link(self, obj):
        """Create clickable link to company"""
        if obj.company:
            url = reverse('admin:business_company_company_change', args=[obj.company.pk])
            return format_html('<a href="{}">{}</a>', url, obj.company.name)
        return '-'
    company_link.short_description = 'Company'
    
    def requested_final_salary(self, obj):
        """Display the requested final salary"""
        return obj.employee_requested_final_salary
    requested_final_salary.short_description = 'Requested Final Salary'
    
    def status_badge(self, obj):
        """Display status with color badge"""
        colors = {
            'draft': '#17A2B8',
            'pending': '#FFA500',
            'approved': '#28A745',
            'rejected': '#DC3545',
            'cancelled': '#6C757D'
        }
        color = colors.get(obj.status, '#6C757D')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px;">{}</span>',
            color,
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'


@admin.register(SalaryChangeHistory)
class SalaryChangeHistoryAdmin(admin.ModelAdmin):
    """Admin configuration for SalaryChangeHistory model"""
    
    list_display = (
        'id',
        'employee_link',
        'current_salary',
        'final_salary',
        'salary_change',
        'effective_from',
        'effective_to',
        'fiscal_year',
        'created_at'
    )
    
    list_filter = (
        'fiscal_start_year',
        'fiscal_end_year',
        'effective_from',
        'created_at'
    )
    
    search_fields = (
        'employee__first_name',
        'employee__last_name',
        'employee__employee_id'
    )
    
    readonly_fields = (
        'fiscal_start_year',
        'fiscal_end_year',
        'created_at',
        'updated_at'
    )
    
    fieldsets = (
        ('Employee Information', {
            'fields': ('employee',)
        }),
        ('Current Details', {
            'fields': (
                'current_salary',
                'current_designation',
                'current_salary_structure',
                'current_working_location',  
                'current_department'  
            )
        }),
        ('Final Details', {
            'fields': (
                'final_salary',
                'final_designation',
                'final_salary_structure',
                'final_working_location',
                'final_department'  
            )
        }),
        ('Fiscal & Effective Period', {
            'fields': (
                'fiscal_start_year',
                'fiscal_end_year',
                'effective_from',
                'effective_to'
            )
        }),
        ('Timestamps', {
            'fields': (
                'created_at',
                'updated_at'
            ),
            'classes': ('collapse',)
        })
    )
    
    def employee_link(self, obj):
        """Create clickable link to employee"""
        if obj.employee:
            url = reverse('admin:employee_employeebasicinformation_change', args=[obj.employee.pk])
            return format_html('<a href="{}">{} ({})</a>', 
                             url, 
                             obj.employee.employee_full_name(),
                             obj.employee.employee_id)
        return '-'
    employee_link.short_description = 'Employee'
    
    def salary_change(self, obj):
        """Display salary change with color indicator"""
        if obj.current_salary and obj.final_salary:
            change = obj.final_salary - obj.current_salary
            color = '#28A745' if change > 0 else '#DC3545' if change < 0 else '#6C757D'
            symbol = '+' if change > 0 else ''
            return format_html(
                '<span style="color: {}; font-weight: bold;">{}{}</span>',
                color,
                symbol,
                change
            )
        return '-'
    salary_change.short_description = 'Salary Change'
    
    def fiscal_year(self, obj):
        """Display fiscal year range"""
        if obj.fiscal_start_year and obj.fiscal_end_year:
            return f"{obj.fiscal_start_year} - {obj.fiscal_end_year}"
        return '-'
    fiscal_year.short_description = 'Fiscal Year'
