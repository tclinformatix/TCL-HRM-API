from django.contrib import admin
from .models import *
# Register your models here.

@admin.register(CompanyLeavePolicy)
class CompanyLeavePolicyAdmin(admin.ModelAdmin):
    list_display = ('id','company', 'leave_type', 'leave_days_per_year', 'max_carry_forward_days', 'is_paid', 'requires_approval','include_holidays','is_active',
                    'encashment_requests_per_year')
    search_fields = ('company__name', 'leave_type')
    list_filter = ('company', 'is_paid', 'requires_approval')
    ordering = ('company', 'leave_type')

@admin.register(CompanyLeaveSignatoryLayer)
class CompanyLeaveSignatoryLayerAdmin(admin.ModelAdmin):
    list_display = ('company_leave_policy', 'get_signatories', 'signatory_location', 'signatory_department', 'signatory_layer')  
    search_fields = ('company_leave_policy__company__name', 'signatory_department__department_name') 
    list_filter = ('company_leave_policy__company', 'signatory_department', 'signatory_layer')  
    ordering = ('company_leave_policy', 'signatory_layer')
    filter_horizontal = ('signatories',) 
    
    def get_signatories(self, obj):  
        """Display all signatories in this layer"""
        signatories = obj.signatories.all()
        if signatories:
            return ", ".join([s.employee_id for s in signatories])
        return "None"
    get_signatories.short_description = 'Signatories' 

@admin.register(LeaveRequest)
class LeaveRequestAdmin(admin.ModelAdmin):
    list_display = ('id','employee', 'leave_policy', 'leave_start_date', 'leave_end_date','replacement_employee','status','leave_days','created_by')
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
    list_display = ('id', 'leave_request', 'get_approver', 'signatory_layer', 'department_lead', 'status', 'updated_at')  
    search_fields = ('leave_request__employee__employee_id', 'signatory_employee__employee_id', 'department_lead__employee_id', 'status')  
    list_filter = ('status', 'signatory_layer', 'department_lead') 
    ordering = ('leave_request', 'signatory_layer')  
    list_editable = ('status',)
    actions = ['approve_leave', 'reject_leave']
    
    def get_approver(self, obj): 
        """Display the approver (either signatory_employee or department_lead)"""
        if obj.department_lead:
            return f"Dept Head: {obj.department_lead.employee_id}"
        elif obj.signatory_employee:
            return f"Layer {obj.signatory_layer.signatory_layer}: {obj.signatory_employee.employee_id}"
        return "Unknown"
    get_approver.short_description = 'Approver' 
    
    def approve_leave(self, request, queryset):
        queryset.update(status='Approved')
        self.message_user(request, "Selected leave requests have been approved.")

@admin.register(EmployeeLeaveBalance)
class EmployeeLeaveBalanceAdmin(admin.ModelAdmin):
    list_display = (
        'id','employee', 'year', 'leave_policy',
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