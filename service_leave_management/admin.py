from django.contrib import admin
from django.forms.models import model_to_dict
from audit.utils import log_system_action
from .models import *
# Register your models here.


class CRUDLogAdminMixin:
    """
    Write a CRUDLog row for every change made through Django admin.

    Admin saves bypass the API, so they left no audit trail - a leave request's dates
    could be changed here and the record's history showed nothing.
    """

    def _snapshot(self, obj):
        return model_to_dict(obj)

    def _log(self, request, action, obj, changes, operation):
        log_system_action(
            action=action,
            model_name=obj._meta.object_name,
            record_id=obj.pk,
            changes=changes,
            operation=operation,
            user=request.user,
        )

    def save_model(self, request, obj, form, change):
        old_data = self._snapshot(type(obj).objects.get(pk=obj.pk)) if change else {}
        super().save_model(request, obj, form, change)
        new_data = self._snapshot(obj)
        if change:
            changes = {
                key: {'old': old_data.get(key), 'new': value}
                for key, value in new_data.items()
                if old_data.get(key) != value
            }
            if changes:
                self._log(request, 'UPDATE', obj, changes, 'Updated via Django admin')
        else:
            self._log(request, 'CREATE', obj, new_data, 'Created via Django admin')

    def delete_model(self, request, obj):
        data = self._snapshot(obj)
        super().delete_model(request, obj)
        self._log(request, 'DELETE', obj, data, 'Deleted via Django admin')

    def delete_queryset(self, request, queryset):
        deleted = list(queryset)
        super().delete_queryset(request, queryset)
        for obj in deleted:
            self._log(request, 'DELETE', obj, self._snapshot(obj), 'Deleted via Django admin')

    def _update_queryset_with_log(self, request, queryset, operation, **fields):
        """``queryset.update`` skips ``save()``, so log each row's before/after here."""
        rows = list(queryset)
        queryset.update(**fields)
        for obj in rows:
            changes = {
                key: {'old': getattr(obj, key), 'new': value}
                for key, value in fields.items()
                if getattr(obj, key) != value
            }
            if changes:
                self._log(request, 'UPDATE', obj, changes, operation)

@admin.register(CompanyLeavePolicy)
class CompanyLeavePolicyAdmin(admin.ModelAdmin):
    list_display = ('id','company', 'leave_type', 'leave_days_per_year', 'max_carry_forward_percentage', 'is_paid','include_holidays','is_active',
                    'encashment_requests_per_year')
    search_fields = ('company__name', 'leave_type')
    list_filter = ('company', 'is_paid')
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
class LeaveRequestAdmin(CRUDLogAdminMixin, admin.ModelAdmin):
    list_display = ('id','employee', 'leave_policy', 'leave_start_date', 'leave_end_date','replacement_employee','status','leave_days','created_by')
    search_fields = ('employee__employee_id', 'leave_policy__leave_type','replacement_employee__employee_id', 'status')
    list_filter = ('employee', 'leave_policy', 'status')
    ordering = ('employee', 'leave_policy', 'leave_start_date')
    list_editable = ('status',)
    actions = ['approve_leave', 'reject_leave']
    
    def approve_leave(self, request, queryset):
        self._update_queryset_with_log(request, queryset, 'Approved via Django admin action', status='Approved')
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
class LeaveRequestApprovalAdmin(CRUDLogAdminMixin, admin.ModelAdmin):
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
        self._update_queryset_with_log(request, queryset, 'Approved via Django admin action', status='Approved')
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

    list_display = ('id','employee','number_of_days_requested','status','created_by_hr')

