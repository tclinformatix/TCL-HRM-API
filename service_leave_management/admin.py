from django.contrib import admin
from .models import *
# Register your models here.

@admin.register(CompanyLeavePolicy)
class CompanyLeavePolicyAdmin(admin.ModelAdmin):
    list_display = ('id','company', 'leave_type', 'leave_days_per_year', 'max_carry_forward_days', 'is_paid', 'requires_approval')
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
    list_display = ('employee', 'leave_policy', 'leave_start_date', 'leave_end_date', 'leave_days', 'status', 'created_by_hr')
    search_fields = ('employee__employee_id', 'employee__employee_first_name', 'leave_policy__leave_type', 'status')
    list_filter = ('leave_policy', 'status', 'created_by_hr', 'created_at')
    ordering = ('employee', 'leave_policy', 'leave_start_date')
    list_editable = ('status')

    def save_model(self, request, obj, form, change):
        """Override save_model to use skip_custom_logic for admin saves."""
        try:
            # Calculate leave_days manually since we're skipping custom logic
            if not obj.leave_days:
                if obj.employee and obj.employee.employee_company:
                    # Use the model's method but handle any errors
                    try:
                        obj.leave_days = obj._calculate_working_days()
                    except:
                        # Fallback calculation
                        obj.leave_days = (obj.leave_end_date - obj.leave_start_date).days + 1
                else:
                    obj.leave_days = (obj.leave_end_date - obj.leave_start_date).days + 1
            
            # Save with skip_custom_logic=True to bypass validation and approval workflows
            obj.save(skip_custom_logic=True)
            
        except Exception as e:
            from django.contrib import messages
            messages.error(request, f"Error saving leave request: {str(e)}")
            raise
    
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