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
        'is_department_lead_first_signatory',
    )
    
    list_filter = (
        'is_department_lead_first_signatory',
    )
    
    search_fields = (
        'company__name',
    )
    
    fieldsets = (
        ('Company', {
            'fields': ('company',)
        }),
        ('Settings', {
            'fields': ('is_department_lead_first_signatory',),
            'description': 'If enabled, requests will first go to all department leads (highest designation weight + management) for approval. Any one department lead can approve.'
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
        'is_applied',
        'auto_created_approval_status',
        'effective_from'
    )
    
    list_filter = (
        'appraisal_type',
        'is_applied',
        'company',
        'effective_from',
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


class SalaryIncrementSignatoryApprovalLayerInline(admin.TabularInline):
    """Inline admin for approval layers in salary increment requests"""
    model = SalaryIncrementSignatoryApprovalLayer
    extra = 0
    readonly_fields = ('signatory', 'status', 'action_by', 'created_at', 'updated_at')
    can_delete = False
    
    fields = (
        'signatory',
        'status',
        'action_by',
        'recommended_salary_increment_percentage',  
        'recommended_salary_structure',
        'recommended_designation',
        'recommended_working_location', 
        'recommended_department', 
        'comments',
        'created_at'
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
        'hr_approved',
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
                'status'
            )
        }),
        ('Salary Details', {
            'fields': (
                'current_salary',
                'increment_percentage',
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
    
    inlines = [SalaryIncrementSignatoryApprovalLayerInline]
    
    actions = ['approve_requests', 'reject_requests']
    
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
            'Pending': '#FFA500',
            'Approved': '#28A745',
            'Rejected': '#DC3545',
            'Cancelled': '#6C757D'
        }
        color = colors.get(obj.status, '#6C757D')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px;">{}</span>',
            color,
            obj.status
        )
    status_badge.short_description = 'Status'
    
    def approve_requests(self, request, queryset):
        """Bulk approve salary increment requests"""
        updated = queryset.filter(status='Pending').update(status='Approved')
        self.message_user(request, f'{updated} requests approved successfully.')
    approve_requests.short_description = 'Approve selected requests'
    
    def reject_requests(self, request, queryset):
        """Bulk reject salary increment requests"""
        updated = queryset.filter(status='Pending').update(status='Rejected')
        self.message_user(request, f'{updated} requests rejected.')
    reject_requests.short_description = 'Reject selected requests'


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


class SignatoryInline(admin.TabularInline):
    """Inline admin for signatories in signatory layer"""
    model = SalaryIncrementSignatoryLayer.signatory.through
    extra = 1
    verbose_name = "Signatory"
    verbose_name_plural = "Signatories"


@admin.register(SalaryIncrementSignatoryLayer)
class SalaryIncrementSignatoryLayerAdmin(admin.ModelAdmin):
    """Admin configuration for SalaryIncrementSignatoryLayer model"""
    
    list_display = (
        'id',
        'company_link',
        'signatory_layer',
        'signatory_count',
        'created_at'
    )
    
    list_filter = (
        'company',
        'signatory_layer',
        'created_at'
    )
    
    search_fields = (
        'company__name',
        'signatory__first_name',
        'signatory__last_name'
    )
    
    readonly_fields = (
        'created_at',
        'updated_at'
    )
    
    fieldsets = (
        ('Layer Information', {
            'fields': (
                'company',
                'signatory_layer'
            )
        }),
        ('Signatories', {
            'fields': ('signatory',)
        }),
        ('Timestamps', {
            'fields': (
                'created_at',
                'updated_at'
            ),
            'classes': ('collapse',)
        })
    )
    
    filter_horizontal = ('signatory',)
    
    def company_link(self, obj):
        """Create clickable link to company"""
        if obj.company:
            url = reverse('admin:business_company_company_change', args=[obj.company.pk])
            return format_html('<a href="{}">{}</a>', url, obj.company.name)
        return '-'
    company_link.short_description = 'Company'
    
    def signatory_count(self, obj):
        """Display count of signatories"""
        count = obj.signatory.count()
        return format_html(
            '<span style="background-color: #007BFF; color: white; padding: 2px 8px; border-radius: 3px;">{}</span>',
            count
        )
    signatory_count.short_description = 'Signatory Count'


@admin.register(SalaryIncrementSignatoryApprovalLayer)
class SalaryIncrementSignatoryApprovalLayerAdmin(admin.ModelAdmin):
    """Admin configuration for SalaryIncrementSignatoryApprovalLayer model"""
    
    list_display = (
        'id',
        'salary_request_link',
        'layer_type', 
        'signatory_or_department_lead_info', 
        'status_badge',
        'action_by_link',
        'recommended_salary_increment_percentage',
        'created_at'
    )
    
    list_filter = (
        'status',
        'signatory__company',
        'signatory__signatory_layer',
        'created_at'
    )
    
    search_fields = (
        'salary_increment_request__employee__employee_first_name',  
        'salary_increment_request__employee__employee_last_name', 
        'action_by__employee_first_name',  
        'action_by__employee_last_name',  
        'department_lead__employee_first_name',  
        'department_lead__employee_last_name'  
    )
    
    readonly_fields = (
        'created_at',
        'updated_at'
    )
    
    fieldsets = (
        ('Request Information', {
            'fields': (
                'salary_increment_request',
                'signatory',
                'department_lead', 
                'status'
            )
        }),
        ('Action Details', {
            'fields': (
                'action_by',
                'comments'
            )
        }),
        ('Recommendations', {
            'fields': (
                'recommended_salary_increment_percentage',
                'recommended_salary_structure',
                'recommended_designation',
                'recommended_working_location',
                'recommended_department'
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
    
    filter_horizontal = ('department_lead',) 
    
    def layer_type(self, obj): 
        """Display whether this is a department lead layer or signatory layer"""
        if obj.department_lead.exists() and not obj.signatory:
            return format_html(
                '<span style="background-color: #17A2B8; color: white; padding: 2px 8px; border-radius: 3px;">Dept. Lead</span>'
            )
        elif obj.signatory:
            return format_html(
                '<span style="background-color: #6C757D; color: white; padding: 2px 8px; border-radius: 3px;">Layer {}</span>',
                obj.signatory.signatory_layer
            )
        return '-'
    layer_type.short_description = 'Layer Type'
    
    def signatory_or_department_lead_info(self, obj):  # UPDATED
        """Display either signatory layer info or department lead info"""
        if obj.department_lead.exists() and not obj.signatory:
            dept_leads = obj.department_lead.all()
            lead_names = ", ".join([lead.employee_full_name() for lead in dept_leads[:3]])  # Show first 3
            count = dept_leads.count()
            if count > 3:
                lead_names += f" (+{count - 3} more)"
            return f"Dept. Leads: {lead_names}"
        elif obj.signatory:
            return f"Layer {obj.signatory.signatory_layer} - {obj.signatory.company.name}"
        return '-'
    signatory_or_department_lead_info.short_description = 'Approval Level'
    
    def salary_request_link(self, obj):
        """Create clickable link to salary increment request"""
        if obj.salary_increment_request:
            url = reverse('admin:salary_appraisal_salaryincrementrequest_change', 
                         args=[obj.salary_increment_request.pk])
            return format_html('<a href="{}">Request #{}</a>', url, obj.salary_increment_request.pk)
        return '-'
    salary_request_link.short_description = 'Salary Request'
    
    def action_by_link(self, obj):
        """Create clickable link to action by employee"""
        if obj.action_by:
            url = reverse('admin:employee_employeebasicinformation_change', args=[obj.action_by.pk])
            return format_html('<a href="{}">{}</a>', url, obj.action_by.employee_full_name())
        return '-'
    action_by_link.short_description = 'Action By'
    
    def status_badge(self, obj):
        """Display status with color badge"""
        colors = {
            'Pending': '#FFA500',
            'Approved': '#28A745',
            'Rejected': '#DC3545'
        }
        color = colors.get(obj.status, '#6C757D')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px;">{}</span>',
            color,
            obj.status
        )
    status_badge.short_description = 'Status'