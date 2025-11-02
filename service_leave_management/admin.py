from django.contrib import admin
from .models import *
# Register your models here.

@admin.register(CompanyLeavePolicy)
class CompanyLeavePolicyAdmin(admin.ModelAdmin):
    list_display = ('id','company', 'leave_type', 'leave_days_per_year', 'max_carry_forward_days', 'is_paid', 'requires_approval','include_holidays')
    search_fields = ('company__name', 'leave_type')
    list_filter = ('company', 'is_paid', 'requires_approval')
    ordering = ('company', 'leave_type')

@admin.register(CompanyLeaveSignatoryLayer)
class CompanyLeaveSignatoryLayerAdmin(admin.ModelAdmin):
    list_display = ('company_leave_policy', 'signatory','signatory_location','signatory_department','signatory_layer')
    search_fields = ('company_leave_policy__company__name', 'signatory__employee_id', 'signatory_department__department_name')
    list_filter = ('company_leave_policy__company', 'signatory_department','signatory')
    ordering = ('company_leave_policy', 'signatory_layer')

@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ('id','employee', 'leave_policy', 'leave_start_date', 'leave_end_date','replacement_employee','status','leave_days')
    search_fields = ('employee__employee_id', 'leave_policy__leave_type','replacement_employee__employee_id', 'status')
    list_filter = ('employee', 'leave_policy', 'status')
    ordering = ('employee', 'leave_policy', 'leave_start_date')
    list_editable = ('status',)
    actions = ['approve_leave', 'reject_leave']
    
    def approve_leave(self, request, queryset):
        queryset.update(status='Approved')
        self.message_user(request, "Selected leave requests have been approved.")

@admin.register(LeaveRequestDocuments)
class LeaveRequestDocumentsAdmin(admin.ModelAdmin):
    list_display = ('id','leave_request','document','uploaded_at')

    fieldsets = (
        ('Details',{
            'fields': ('id','leave_request','document','uploaded_at')
        }),
    )
    
@admin.register(LeaveRequestApproval)
class LeaveRequestApprovalAdmin(admin.ModelAdmin):
    list_display = ('id','leave_request', 'signatory', 'department_lead', 'status', 'updated_at')
    search_fields = ('leave_request__employee__employee_id', 'signatory__signatory__employee_id', 'status')
    list_filter = ('leave_request', 'signatory', 'status')
    ordering = ('leave_request', 'signatory')
    list_editable = ('status',)
    actions = ['approve_leave', 'reject_leave']
    def approve_leave(self, request, queryset):
        queryset.update(status='Approved')
        self.message_user(request, "Selected leave requests have been approved.")

@admin.register(EmployeeLeaveBalance)
class EmployeeLeaveBalanceAdmin(admin.ModelAdmin):
    list_display = (
        'employee', 'year', 'leave_policy',
        'leave_balance', 'carry_forward_balance'
    )
    search_fields = ('employee__employee_id', 'year', 'leave_policy__leave_type')
    list_filter = ('employee', 'year', 'leave_policy')
    ordering = ('employee', 'year', 'leave_policy')
    list_editable = ('leave_balance', 'carry_forward_balance')

    def get_readonly_fields(self, request, obj=None):
        # ensure nothing is marked readonly unintentionally
        return []
    
@admin.register(EncashmentRequest)
class EncashmentRequestAdmin(admin.ModelAdmin):

    list_display = ('id','employee','number_of_days_requested','status')

@admin.register(EncashmentSignatoryLayer)
class EncashmentSignatoryLayerAdmin(admin.ModelAdmin):
    list_display = ['id', 'company', 'signatory_layer', 'get_signatories']
    list_filter = ['company', 'signatory_layer']
    search_fields = ['company__name', 'signatory__first_name', 'signatory__last_name']
    
    def get_signatories(self, obj):
        return ", ".join([str(employee) for employee in obj.signatory.all()])
    
    get_signatories.short_description = 'Signatories'

@admin.register(EncashmentSignatoryApprovalLayer)
class EncashmentSignatoryApprovalLayerAdmin(admin.ModelAdmin):
    list_display = ['id','encashment_request','signatory','status','action_by']