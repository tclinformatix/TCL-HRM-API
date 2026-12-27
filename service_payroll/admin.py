from django import forms
from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html
from django.db.models import Q,Count,Sum
from django.db import  transaction
from .models import *
from service_payroll.utils.utils_tax import TaxCalculationService
from audit.models import CRUDLog
from django.contrib.auth import get_user_model
from django.contrib.admin import SimpleListFilter
from django.db import transaction, connection
import logging

User = get_user_model()


class AuditLogAdminMixin:
    """Mixin to add audit logging to Django admin"""

    def log_action(self, request, obj, action, changes=None):
        """Log CRUD actions in admin with proper transaction handling"""
        try:
            # Check if we're in a broken transaction
            if hasattr(connection, 'needs_rollback') and connection.needs_rollback:
                return
            
            # Use a separate atomic block for logging to avoid transaction conflicts
            with transaction.atomic():
                CRUDLog.objects.create(
                    user=request.user,
                    action=action,
                    model_name=obj._meta.model.__name__,
                    record_id=str(obj.pk),
                    ip_address=self.get_client_ip(request),
                    user_agent=request.META.get('HTTP_USER_AGENT', ''),
                    changes=changes
                )
        except Exception as e:
            # Log the error but don't break the admin operation
            logger = logging.getLogger(__name__)
            logger.error(f"Failed to log action: {e}")

    def get_client_ip(self, request):
        """Get client IP address from request"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

    def get_changes(self, old_data, new_data):
        """Compare old and new data to track changes"""
        changes = {}
        for field, new_value in new_data.items():
            old_value = old_data.get(field)
            if old_value != new_value:
                changes[field] = {
                    'old': old_value,
                    'new': new_value
                }
        return changes

    def save_model(self, request, obj, form, change):
        """Override save_model to log actions"""
        old_data = {}
        if change and obj.pk:
            # Get old data for comparison
            try:
                old_obj = obj.__class__.objects.get(pk=obj.pk)
                old_data = {field.name: getattr(old_obj, field.name) for field in obj._meta.fields}
            except obj.__class__.DoesNotExist:
                pass

        # Save the object first
        super().save_model(request, obj, form, change)

        # Then log the action (outside the main save transaction)
        try:
            if change:
                # Log UPDATE action
                new_data = {field.name: getattr(obj, field.name) for field in obj._meta.fields}
                changes = self.get_changes(old_data, new_data)
                if changes:
                    self.log_action(request, obj, 'UPDATE', changes)
            else:
                # Log CREATE action
                obj_data = {field.name: getattr(obj, field.name) for field in obj._meta.fields}
                self.log_action(request, obj, 'CREATE', obj_data)
        except Exception as e:
            # Don't let logging errors break the save operation
            logger = logging.getLogger(__name__)
            logger.error(f"Failed to log save action: {e}")

    def delete_model(self, request, obj):
        """Override delete_model to log actions"""
        try:
            # Get object data before deletion
            obj_data = {field.name: getattr(obj, field.name) for field in obj._meta.fields}
            obj_pk = obj.pk
            
            # Delete the object first
            super().delete_model(request, obj)
            
            # Then log the deletion (in a separate transaction)
            try:
                # Create a temporary object for logging since original is deleted
                temp_obj = type('TempObj', (), {
                    '_meta': obj._meta,
                    'pk': obj_pk
                })()
                self.log_action(request, temp_obj, 'DELETE', obj_data)
            except Exception as log_error:
                logger = logging.getLogger(__name__)
                logger.error(f"Failed to log delete action: {log_error}")
                
        except Exception as e:
            # Re-raise the deletion error
            raise e

    def delete_queryset(self, request, queryset):
        """Override delete_queryset to log bulk delete actions"""
        try:
            # Collect object data before deletion
            objects_data = []
            for obj in queryset:
                try:
                    obj_data = {field.name: getattr(obj, field.name) for field in obj._meta.fields}
                    objects_data.append({
                        'obj_data': obj_data,
                        'obj_pk': obj.pk,
                        'obj_meta': obj._meta
                    })
                except Exception:
                    # Skip objects that can't be serialized
                    continue
            
            # Perform the bulk deletion
            super().delete_queryset(request, queryset)
            
            # Log the deletions afterward (ignore any logging errors)
            for item in objects_data:
                try:
                    # Create a temporary object for logging
                    temp_obj = type('TempObj', (), {
                        '_meta': item['obj_meta'],
                        'pk': item['obj_pk']
                    })()
                    self.log_action(request, temp_obj, 'BULK_DELETE', item['obj_data'])
                except Exception:
                    # Ignore individual logging errors
                    continue
                    
        except Exception as e:
            # Re-raise the main deletion error
            raise e


def _recalculate_loan_totals(loan):
    """Recompute an EmployeeLoan's total_paid/remaining_balance/status from its repayment records"""
    # Principal: total_paid and remaining_balance never include interest.
    total_paid = loan.repayments.aggregate(total=Sum('principal_amount'))['total'] or Decimal('0')
    loan.total_paid = total_paid
    if loan.loan_amount - total_paid <= 0:
        loan.status = 'COMPLETED'
    elif loan.status == 'COMPLETED':
        loan.status = 'ACTIVE'
    loan.save()  # EmployeeLoan.save() recalculates remaining_balance from total_paid


def _recalculate_advance_totals(advance):
    """Recompute a SalaryAdvance's total_recovered/remaining_balance/status from its recovery records"""
    total_recovered = advance.recoveries.aggregate(total=Sum('amount_recovered'))['total'] or Decimal('0')
    advance.total_recovered = total_recovered
    if advance.advance_amount - total_recovered <= 0:
        advance.status = 'RECOVERED'
    elif advance.status == 'RECOVERED':
        advance.status = 'PAID'
    advance.save()  # SalaryAdvance.save() recalculates remaining_balance from total_recovered


class CompanyFilter(SimpleListFilter):
    """Filter for company-related models"""
    title = 'Company'
    parameter_name = 'company'

    def lookups(self, request, model_admin):
        from business_company.models import Company
        companies = Company.objects.all()
        return [(company.id, company.name) for company in companies]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(company_id=self.value())
        return queryset


class ActiveFilter(SimpleListFilter):
    """Filter for active/inactive records"""
    title = 'Status'
    parameter_name = 'is_active'

    def lookups(self, request, model_admin):
        return [
            ('1', 'Active'),
            ('0', 'Inactive'),
        ]

    def queryset(self, request, queryset):
        if self.value() == '1':
            return queryset.filter(is_active=True)
        elif self.value() == '0':
            return queryset.filter(is_active=False)
        return queryset


@admin.register(AllowanceType)
class AllowanceTypeAdmin(admin.ModelAdmin):
    list_display = [
        'allowance_name', 'allowance_code', 'company', 'calculation_type',
        'default_amount', 'is_taxable', 'is_mandatory', 'is_active', 'created_at'
    ]
    list_filter = [CompanyFilter, 'calculation_type', 'is_taxable', 'is_mandatory', ActiveFilter, 'created_at']
    search_fields = ['allowance_name', 'allowance_code', 'company__name']
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_active', 'is_mandatory']
    list_per_page = 50

    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'allowance_name', 'allowance_code')
        }),
        ('Calculation Details', {
            'fields': ('calculation_type', 'default_amount')
        }),
        ('Settings', {
            'fields': ('is_taxable', 'is_mandatory', 'is_active')
        }),
        ('Description', {
            'fields': ('description',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )


@admin.register(DeductionType)
class DeductionTypeAdmin(admin.ModelAdmin):
    list_display = [
        'deduction_name', 'deduction_code', 'company', 'category',
        'calculation_type', 'default_amount', 'is_mandatory', 'is_active', 'created_at'
    ]
    list_filter = [CompanyFilter, 'category', 'calculation_type', 'is_mandatory', ActiveFilter, 'created_at']
    search_fields = ['deduction_name', 'deduction_code', 'company__name']
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_active', 'is_mandatory']
    list_per_page = 50

    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'deduction_name', 'deduction_code', 'category')
        }),
        ('Calculation Details', {
            'fields': ('calculation_type', 'default_amount', 'max_deduction_amount')
        }),
        ('Settings', {
            'fields': ('is_mandatory', 'is_active')
        }),
        ('Description', {
            'fields': ('description',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

class SalaryStructureAdminForm(forms.ModelForm):
    """Custom form for SalaryStructure"""
    
    class Meta:
        model = SalaryStructure
        fields = '__all__'
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # Filter allowances and deductions based on company if editing existing object
        if self.instance and self.instance.pk and hasattr(self.instance, 'company') and self.instance.company:
            company = self.instance.company
            self.fields['allowances'].queryset = AllowanceType.objects.filter(
                company=company, is_active=True
            )
            self.fields['deductions'].queryset = DeductionType.objects.filter(
                company=company, is_active=True
            )
        else:
            # For new objects, show all active items
            self.fields['allowances'].queryset = AllowanceType.objects.filter(is_active=True)
            self.fields['deductions'].queryset = DeductionType.objects.filter(is_active=True)
    
    def clean(self):
        cleaned_data = super().clean()
        company = cleaned_data.get('company')
        allowances = cleaned_data.get('allowances')
        deductions = cleaned_data.get('deductions')
        
        # Validate that allowances belong to the selected company
        if company and allowances:
            for allowance in allowances:
                if allowance.company != company:
                    raise forms.ValidationError(
                        f"Allowance '{allowance.allowance_name}' does not belong to {company.name}."
                    )
        
        # Validate that deductions belong to the selected company
        if company and deductions:
            for deduction in deductions:
                if deduction.company != company:
                    raise forms.ValidationError(
                        f"Deduction '{deduction.deduction_name}' does not belong to {company.name}."
                    )
        
        return cleaned_data


@admin.register(SalaryStructure)
class SalaryStructureAdmin(admin.ModelAdmin):  # Removed AuditLogAdminMixin temporarily
    form = SalaryStructureAdminForm
    
    list_display = [
        'id','structure_name', 'company', 'salary_grade', 'base_salary',
        'get_allowance_count', 'get_deduction_count', 'is_active', 'created_at'
    ]
    list_filter = [CompanyFilter, 'salary_grade', ActiveFilter, 'created_at']
    search_fields = ['structure_name', 'company__name', 'salary_grade__grade_name']
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_active']
    list_per_page = 50
    filter_horizontal = ['allowances', 'deductions']  # This is the key!

    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'structure_name', 'salary_grade')
        }),
        ('Salary Details', {
            'fields': ('base_salary',)
        }),
        ('Allowances & Deductions', {
            'fields': ('allowances', 'deductions'),
            'classes': ('wide',),
        }),
        ('Settings', {
            'fields': ('is_active',)
        }),
        ('Description', {
            'fields': ('description',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def get_allowance_count(self, obj):
        return obj.allowances.count() if obj.pk else 0

    get_allowance_count.short_description = 'Allowances'

    def get_deduction_count(self, obj):
        return obj.deductions.count() if obj.pk else 0

    get_deduction_count.short_description = 'Deductions'

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        """Filter querysets for M2M fields"""
        if db_field.name == "allowances":
            kwargs["queryset"] = AllowanceType.objects.filter(is_active=True).select_related('company')
        elif db_field.name == "deductions":
            kwargs["queryset"] = DeductionType.objects.filter(is_active=True).select_related('company')
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def get_queryset(self, request):
        """Optimize queryset"""
        queryset = super().get_queryset(request)
        return queryset.select_related('company', 'salary_grade').prefetch_related('allowances', 'deductions')

    # Simple audit logging without transactions
    def save_model(self, request, obj, form, change):
        """Simple save with basic logging"""
        action = "Updated" if change else "Created"
        super().save_model(request, obj, form, change)
        
        # Simple logging without transactions
        try:
            from django.contrib.admin.models import LogEntry, ADDITION, CHANGE
            from django.contrib.contenttypes.models import ContentType
            
            LogEntry.objects.create(
                user_id=request.user.pk,
                content_type=ContentType.objects.get_for_model(obj),
                object_id=obj.pk,
                object_repr=str(obj),
                action_flag=CHANGE if change else ADDITION,
                change_message=f"{action} salary structure: {obj.structure_name}"
            )
        except Exception:
            pass


@admin.register(EmployeeSalaryStructure)
class EmployeeSalaryStructureAdmin(admin.ModelAdmin):
    list_display = [
        'employee', 'salary_structure', 'effective_from', 'effective_to',
        'salary_amount', 'is_active', 'created_at'
    ]
    list_filter = ['is_active', 'effective_from','salary_structure', 'salary_structure__company', 'created_at']
    search_fields = ['employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name',
                     'salary_structure__structure_name']
    readonly_fields = ['created_at', 'updated_at', 'salary_amount']
    date_hierarchy = 'effective_from'
    list_per_page = 50

    fieldsets = (
        ('Assignment Details', {
            'fields': ('employee', 'salary_structure')
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Custom Salary', {
            'fields': ('custom_base_salary',),
            'description': 'Leave blank to use salary structure default'
        }),
        ('Settings', {
            'fields': ('is_active',)
        }),
        ('Notes', {
            'fields': ('remarks',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

@admin.register(EmployeeAllowance)
class EmployeeAllowanceAdmin(admin.ModelAdmin):
    list_display = [
        'employee', 'get_allowance_name', 'effective_from',
        'effective_to', 'is_active', 'created_at','amount'
    ]
    list_filter = ['is_active', 'effective_from', 'allowance_type__company', 'created_at']
    search_fields = ['employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name',
                     'allowance_type__allowance_name']
    readonly_fields = ['created_at', 'updated_at']
    date_hierarchy = 'effective_from'
    list_per_page = 50

    fieldsets = (
        ('Allowance Details', {
            'fields': ('employee', 'allowance_type','amount')
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Settings', {
            'fields': ('is_active',)
        }),
        ('Notes', {
            'fields': ('remarks',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def get_allowance_name(self, obj):
        return obj.allowance_type.allowance_name

    get_allowance_name.short_description = 'Allowance Type'

@admin.register(EmployeeDeduction)
class EmployeeDeductionAdmin(admin.ModelAdmin):
    list_display = [
        'employee', 'get_deduction_name', 'effective_from',
        'effective_to', 'is_active', 'created_at'
    ]
    list_filter = ['is_active', 'effective_from', 'deduction_type__company', 'created_at']
    search_fields = ['employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name',
                     'deduction_type__deduction_name']
    readonly_fields = ['created_at', 'updated_at']
    date_hierarchy = 'effective_from'
    list_per_page = 50

    fieldsets = (
        ('Deduction Details', {
            'fields': ('employee', 'deduction_type')
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Settings', {
            'fields': ('is_active',)
        }),
        ('Notes', {
            'fields': ('remarks',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def get_deduction_name(self, obj):
        return obj.deduction_type.deduction_name

    get_deduction_name.short_description = 'Deduction Type'


class PayrollRecordInline(admin.TabularInline):
    model = PayrollRecord
    extra = 0
    readonly_fields = ['gross_salary', 'net_salary']
    fields = [
        'employee', 'base_salary', 'total_allowances', 'total_deductions',
        'gross_salary', 'net_salary', 'is_paid'
    ]


class PayrollCalculationAdminMixin:
    """Run the payroll engine for records created or edited through the admin.

    A ``PayrollRecord`` added by hand — through the inline below, or the record admin —
    used to be saved exactly as typed: ``base_salary`` whatever was entered, every
    deduction blob empty, no line items, and **no ``PayrollRecordSystemGenerated``
    sibling**. That last one matters beyond the missing numbers: every export pairs the two
    copies, and ``mark_as_paid`` looks the sibling up. So an admin-added employee appeared
    on the sheet, was paid nothing the engine had agreed to, and could not be reported on.

    This is an explicit admin hook rather than a ``post_save`` signal on purpose: the
    engine writes ``PayrollRecord`` rows itself, and a signal would re-enter it on every
    one of those writes.
    """

    #: Once approved the money is committed and an ERP accrual voucher points at these
    #: numbers. Recalculating underneath it would silently diverge the ledger.
    LOCKED_STATUSES = ('APPROVED', 'PAID')

    @staticmethod
    def _recalculate_totals_only(payroll_run):
        """Keep the run's headline totals in step with a hand-edited record."""
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
        PayrollUtils.recalculate_run_totals(payroll_run)

    def _calculate_for(self, request, payroll_run, employees):
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        if not employees:
            return

        if payroll_run.status in self.LOCKED_STATUSES:
            self.message_user(
                request,
                f"'{payroll_run.run_name}' is {payroll_run.status}; payroll was not "
                f"recalculated. Records saved as entered.",
                level=messages.ERROR,
            )
            return

        with transaction.atomic():
            records, errors = PayrollUtils.calculate_employees_on_run(payroll_run, employees)
            PayrollUtils.recalculate_run_totals(payroll_run)

        if records:
            self.message_user(
                request,
                f"Calculated payroll for {len(records)} employee(s) on "
                f"'{payroll_run.run_name}'.",
                level=messages.SUCCESS,
            )
        for error in errors:
            self.message_user(request, error, level=messages.WARNING)


@admin.register(PayrollRun)
class PayrollRunAdmin(PayrollCalculationAdminMixin, AuditLogAdminMixin, admin.ModelAdmin):
    list_display = [
        'id','run_name', 'company', 'pay_period', 'total_employees','fiscal_start_year','fiscal_end_year',
        'get_employees',
        'override_rebate_requirement',
        'total_gross_pay', 'total_net_pay', 'status', 'created_at',
        'total_employees_system_generated','total_gross_pay_system_generated',
        'total_deductions_system_generated','total_net_pay_system_generated',
        'skip_loan_for_employee'
    ]
    list_filter = [CompanyFilter, 'status', 'pay_period', 'created_at']
    search_fields = ['run_name', 'company__name', 'pay_period__period_name']
    readonly_fields = [
        'total_employees', 'total_gross_pay', 'total_deductions', 'total_net_pay',
        'calculation_started_at', 'calculation_completed_at', 'approved_at',
        'finalized_at', 'created_at', 'updated_at',
        'total_employees_system_generated','total_gross_pay_system_generated',
        'total_deductions_system_generated','total_net_pay_system_generated',
        'fiscal_start_year','fiscal_end_year'
    ]
    list_per_page = 50
    inlines = [PayrollRecordInline]

    @admin.display(description="Employees")
    def get_employees(self, obj):
        return ", ".join(
            str(emp) for emp in obj.employees.all()
        )

    @admin.display(description="Skip Loan Employees")
    def get_skip_loan_for_employees(self, obj):
        return ", ".join(
            str(emp) for emp in obj.skip_loan_for_employees.all()
        )
    
    @admin.display(description="Rebate Employees")
    def get_apply_rebate_for_employees(self, obj):
        return ", ".join(
            str(emp) for emp in obj.apply_rebate_for_employees.all()
        )
    
    filter_vertical = (
        'employees',
        'apply_rebate_for_employees',
        'skip_loan_for_employees',
    )

    def save_related(self, request, form, formsets, change):
        """Calculate any employee added to the run's M2M who has no record yet.

        save_related, not save_model: ``employees`` is a many-to-many, so it is not
        populated until after the formsets are saved — in save_model the run still has the
        employee list it had before the edit.
        """
        super().save_related(request, form, formsets, change)

        payroll_run = form.instance
        already_calculated = set(
            payroll_run.payroll_records.values_list('employee_id', flat=True)
        )
        missing = [
            employee for employee in payroll_run.employees.all()
            if employee.pk not in already_calculated
        ]
        self._calculate_for(request, payroll_run, missing)

    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'location','pay_period', 'run_name','override_rebate_requirement',
                       'employees',
                       'apply_rebate_for_employees',
                        'skip_loan_for_employee',
                        'skip_loan_for_employees')
        }),
        ('Summary', {
            'fields': ('total_employees', 'total_gross_pay', 'total_deductions', 'total_net_pay'),
            'classes': ('collapse',)
        }),
        ('Status & Approval', {
            'fields': ('status', 'approved_by')
        }),
        ('Processing Timestamps', {
            'fields': (
                'calculation_started_at', 'calculation_completed_at',
                'approved_at', 'finalized_at'
            ),
            'classes': ('collapse',)
        }),
        ('Notes', {
            'fields': ('notes',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

#: Runs whose figures are settled. A finalized run has been sent for signatures on these
#: numbers; an approved or paid one is in the ledger. Editing a record's days, deductions or
#: line items by hand there is how records came to disagree with themselves (runs 279-300):
#: the admin saved the JSON with no identity check and left the line items behind.
LOCKED_RUN_STATUSES = ('FINALIZED', 'APPROVED', 'PAID', 'CANCELLED')


def _record_is_locked(obj):
    run = getattr(obj, 'payroll_run', None)
    return bool(run and run.status in LOCKED_RUN_STATUSES)


class PayrollLineItemInline(admin.TabularInline):
    model = PayrollLineItem
    extra = 0
    fields = ['line_item_type', 'description', 'amount', 'explanation', 'formula']
    readonly_fields = ['created_at', 'updated_at']

    def get_readonly_fields(self, request, obj=None):
        if _record_is_locked(obj):
            return self.fields + list(self.readonly_fields)
        return super().get_readonly_fields(request, obj)

    def has_add_permission(self, request, obj=None):
        return not _record_is_locked(obj) and super().has_add_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not _record_is_locked(obj) and super().has_delete_permission(request, obj)


class PayrollRecordLocationForm(forms.Form):
    """The intermediate page of "Change salary location..."."""

    new_location = forms.ModelChoiceField(
        queryset=CompanyLocation.objects.none(), label='New salary location')
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows': 3}),
                             help_text='Kept on the audit trail and on the ERP reclass voucher.')
    reclass_date = forms.DateField(
        required=False, widget=forms.DateInput(attrs={'type': 'date'}),
        help_text='Date of the ERP reclass voucher. Blank: the last day of the pay period.')
    allow_uncovered = forms.BooleanField(
        required=False, label='Allow a location outside the payroll run')

    def __init__(self, *args, companies=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_location'].queryset = (
            CompanyLocation.objects.filter(company__in=companies).order_by('name'))


class PayrollRecordLocationChangeInline(admin.TabularInline):
    model = PayrollRecordLocationChange
    fk_name = 'payroll_record'
    extra = 0
    can_delete = False
    fields = ['changed_at', 'old_location', 'new_location', 'reason', 'changed_by',
              'erp_status', 'erp_voucher_no', 'last_error']
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class PayrollRecordAdminForm(forms.ModelForm):
    """Exposes ``payroll_location`` for direct editing.

    The model field is ``editable=False`` (so DRF and recalculation treat it as a snapshot),
    and Django refuses non-editable fields in a ModelForm by name, so it is edited through
    this differently-named form field and written back in ``PayrollRecordAdmin.save_model``.
    """
    payroll_location_edit = forms.ModelChoiceField(
        queryset=CompanyLocation.objects.none(), required=False, label='Payroll location')

    class Meta:
        model = PayrollRecord
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields['payroll_location_edit']
        run = getattr(self.instance, 'payroll_run', None) if self.instance.payroll_run_id else None
        qs = CompanyLocation.objects.all()
        if run is not None:
            qs = qs.filter(company_id=run.company_id)
        field.queryset = qs.order_by('name')
        field.initial = self.instance.payroll_location_id


@admin.register(PayrollRecord)
class PayrollRecordAdmin(PayrollCalculationAdminMixin, AuditLogAdminMixin, admin.ModelAdmin):
    form = PayrollRecordAdminForm
    list_display = [
        'employee', 'payroll_run', 'payroll_location', 'base_salary', 'allowances','overtime','bonuses','remaining_amount_after_company_tax_policy',
        'net_salary', 'is_paid', 'payment_date','regular_deductions','tax_deductions','loan_deductions',
        'advance_deductions','outstanding_deductions','attendance_deductions','leave_breakdown'
    ]
    list_filter = [
        'is_paid', 'payroll_run__company', 'payroll_run__status',
        'payment_date', 'payroll_run__created_at'
    ]
    search_fields = [
        'employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name',
        'payroll_run__run_name'
    ]
    readonly_fields = ['gross_salary', 'net_salary','total_deductions','total_allowances', 'created_at', 'updated_at']

    #: Once the run is locked (see LOCKED_RUN_STATUSES) only these stay editable: they are
    #: how an admin repairs a disbursement, and nothing in the calculation reads them. Every
    #: other field - days, rates, deductions, arrears - is the approved calculation itself.
    EDITABLE_WHEN_LOCKED = (
        'is_paid', 'payment_date', 'amount_paid', 'payment_method', 'paid_from_account_id',
        'disbursement_batch_seq', 'remarks',
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if _record_is_locked(obj):
            concrete = [f.name for f in self.model._meta.concrete_fields if not f.primary_key]
            fields += [f for f in concrete
                       if f not in self.EDITABLE_WHEN_LOCKED and f not in fields]
        return fields
    date_hierarchy = 'payment_date'
    list_per_page = 50
    inlines = [PayrollLineItemInline, PayrollRecordLocationChangeInline]
    actions = ['change_salary_location']

    @admin.action(description='Change salary location...',
                  permissions=['change_payroll_record_location'])
    def change_salary_location(self, request, queryset):
        """Correct the salary location of the selected records, with an audit row each and
        an ERP cost-centre reclass where the run's accrual has already posted.

        One run at a time: the reclass date and the location list are per run, and mixing
        runs in one confirmation makes it too easy to move the wrong month.
        """
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.template.response import TemplateResponse

        from service_payroll.utils.utils_payroll.payroll_location_change import (
            change_record_payroll_location,
        )

        records = list(queryset.select_related('employee', 'payroll_run', 'payroll_location'))
        runs = {record.payroll_run_id for record in records}
        if len(runs) != 1:
            self.message_user(request, 'Select records from one payroll run at a time.',
                              messages.ERROR)
            return None
        run = records[0].payroll_run
        companies = [run.company_id]

        if 'apply' in request.POST:
            form = PayrollRecordLocationForm(request.POST, companies=companies)
            if form.is_valid():
                moved, failed = 0, []
                for record in records:
                    try:
                        change = change_record_payroll_location(
                            record, form.cleaned_data['new_location'],
                            form.cleaned_data['reason'], user=request.user,
                            reclass_date=form.cleaned_data['reclass_date'],
                            allow_uncovered=form.cleaned_data['allow_uncovered'],
                        )
                        moved += 1
                    except DjangoValidationError as e:
                        failed.append(f'{record.employee.employee_id}: {"; ".join(e.messages)}')
                if moved:
                    self.message_user(
                        request,
                        f'Moved {moved} record(s) to {form.cleaned_data["new_location"]}. '
                        f'ERP reclass: {change.get_erp_status_display().lower()}.',
                        messages.SUCCESS)
                for message in failed:
                    self.message_user(request, message, messages.ERROR)
                return None
        else:
            form = PayrollRecordLocationForm(companies=companies)

        context = {
            **self.admin_site.each_context(request),
            'title': 'Change salary location',
            'opts': self.model._meta,
            'form': form,
            'records': records,
            'run': run,
            'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
            'action_name': 'change_salary_location',
        }
        return TemplateResponse(
            request, 'admin/service_payroll/payrollrecord/change_location.html', context)

    def has_change_payroll_record_location_permission(self, request):
        return request.user.has_perm('service_payroll.change_payroll_record_location')

    def save_model(self, request, obj, form, change):
        """A newly added record is calculated; an edited one is left alone.

        Editing is how an operator makes a deliberate manual correction, and recalculating
        would throw it away. Creation is the case that produced an empty record.
        """
        is_new = obj.pk is None
        if form is not None and 'payroll_location_edit' in form.cleaned_data:
            obj.payroll_location = form.cleaned_data['payroll_location_edit']
        super().save_model(request, obj, form, change)

        if is_new:
            # The engine writes its own record for this employee, so the placeholder just
            # saved would collide with it on the (payroll_run, employee) unique constraint.
            employee, payroll_run = obj.employee, obj.payroll_run
            if payroll_run.status not in self.LOCKED_STATUSES:
                obj.delete()
                payroll_run.employees.add(employee)
            self._calculate_for(request, payroll_run, [employee])
        else:
            PayrollCalculationAdminMixin._recalculate_totals_only(obj.payroll_run)

@admin.register(PayrollLineItem)
class PayrollLineItemAdmin(AuditLogAdminMixin, admin.ModelAdmin):
    list_display = [
        'payroll_record', 'line_item_type', 'description',
        'amount', 'get_employee', 'created_at'
    ]
    list_filter = ['line_item_type', 'payroll_record__payroll_run__company', 'created_at']
    search_fields = [
        'description', 'payroll_record__employee__employee_id',
        'payroll_record__employee__employee_first_name', 'payroll_record__employee__employee_last_name'
    ]
    readonly_fields = ['created_at', 'updated_at']
    list_per_page = 50

    fieldsets = (
        ('Basic Information', {
            'fields': ('payroll_record', 'line_item_type', 'description', 'amount')
        }),
        ('Related Records', {
            'fields': (
                'allowance_type', 'deduction_type', 'overtime_record',
                'bonus_record', 'loan', 'advance'
            ),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def get_employee(self, obj):
        return obj.payroll_record.employee

    get_employee.short_description = 'Employee'

@admin.register(PaymentMethod)
class PaymentMethodAdmin(AuditLogAdminMixin, admin.ModelAdmin):
    list_display = ['employee', 'method_type', 'is_primary', 'is_active', 'created_at']
    list_filter = ['method_type', 'is_primary', 'is_active', 'created_at']
    search_fields = ['employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name']
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_active']
    list_per_page = 50

    fieldsets = (
        ('Basic Information', {
            'fields': ('employee', 'method_type')
        }),
        ('Credentials', {
            'fields': ('credentials',),
            'description': 'Store method-specific information as JSON'
        }),
        ('Settings', {
            'fields': ('is_primary', 'is_active')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

@admin.register(OvertimeType)
class OvertimeTypeAdmin(admin.ModelAdmin):
    list_display = [
        'overtime_name', 'overtime_code', 'company', 'calculation_type',
        'rate_multiplier', 'is_active', 'created_at'
    ]
    list_filter = [CompanyFilter, 'calculation_type', ActiveFilter, 'created_at']
    search_fields = ['overtime_name', 'overtime_code', 'company__name']
    readonly_fields = ['created_at', 'updated_at']
    list_editable = ['is_active']
    list_per_page = 50

    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'overtime_name', 'overtime_code')
        }),
        ('Calculation Details', {
            'fields': ('calculation_type', 'rate_multiplier')
        }),
        ('Settings', {
            'fields': ('is_active',)
        }),
        ('Description', {
            'fields': ('description',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

@admin.register(OvertimeRecord)
class OvertimeRecordAdmin(admin.ModelAdmin):
    list_display = [
        'employee', 'overtime_type', 'overtime_date', 'hours_worked',
        'hourly_rate', 'total_amount', 'status', 'approved_by'
    ]
    list_filter = ['status', 'overtime_type__company', 'overtime_date', 'created_at']
    search_fields = [
        'employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name',
        'overtime_type__overtime_name'
    ]
    readonly_fields = ['total_amount', 'created_at', 'updated_at']
    date_hierarchy = 'overtime_date'
    list_per_page = 50

    fieldsets = (
        ('Basic Information', {
            'fields': ('employee', 'overtime_type', 'pay_period', 'overtime_date')
        }),
        ('Work Details', {
            'fields': ('hours_worked', 'hourly_rate', 'total_amount')
        }),
        ('Approval', {
            'fields': ('status', 'approved_by', 'approved_at')
        }),
        ('Notes', {
            'fields': ('remarks',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

@admin.register(SalaryAdvanceSettings)
class SalaryAdvanceSettingsAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'company',
        'enforce_default_template',
        'created_at',
        'updated_at',
    )
    list_filter = (
        'enforce_default_template',
        'company',
    )
    search_fields = ('company__name',)
    readonly_fields = ('created_at', 'updated_at')

@admin.register(SalaryAdvanceSignatoryLayer)
class SalaryAdvanceSignatoryLayerAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'company',
        'signatory_layer',
        'signatory_count',
        'created_at',
    )
    list_filter = ('company',)
    search_fields = ('company__name',)
    filter_horizontal = ('signatory',)
    ordering = ('company', 'signatory_layer')
    readonly_fields = ('created_at', 'updated_at')

    def signatory_count(self, obj):
        return obj.signatory.count()
    signatory_count.short_description = "No. of Signatories"

class SalaryAdvanceApprovalLayerInline(admin.TabularInline):
    model = SalaryAdvanceSignatoryApprovalLayer
    extra = 0
    can_delete = False
    readonly_fields = (
        'pk',
        'layer_type',
        'layer_order',
        'status',
        'signatory',
        'line_manager_lead',
        'department_lead',
        'action_by',
        'created_at',
        'updated_at',
    )
    ordering = ('layer_order', 'pk')

    def has_add_permission(self, request, obj=None):
        return False


class AdvanceRecoveryInline(admin.TabularInline):
    model = AdvanceRecovery
    fk_name = 'advance'
    extra = 1
    fields = ('pay_period', 'payroll_record', 'recovery_date', 'amount_recovered', 'remarks')
    readonly_fields = ()
    autocomplete_fields = ('pay_period', 'payroll_record')

class SalaryAdvanceLoanAdjustmentInline(admin.TabularInline):
    model = SalaryAdvanceLoanAdjustment
    fk_name = 'advance'
    extra = 0
    fields = ('loan', 'scheduled_amount', 'amount', 'created_by', 'created_at')
    readonly_fields = ('scheduled_amount', 'created_by', 'created_at')
    raw_id_fields = ('loan',)

@admin.register(SalaryAdvanceSignatoryApprovalLayer)
class SalaryAdvanceSignatoryApprovalLayerAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'salary_advance',
        'layer_type',
        'layer_order',
        'status',
        'get_approver',
        'action_by',
        'created_at',
    )
    list_filter = (
        'layer_type',
        'status',
    )
    search_fields = (
        'salary_advance__employee__employee_id',
        'salary_advance__employee__employee_full_name',
    )
    ordering = ('salary_advance', 'layer_order', 'pk')
    readonly_fields = (
        'salary_advance',
        'signatory',
        'line_manager_lead',
        'department_lead',
        'layer_type',
        'layer_order',
        'created_at',
        'updated_at',
    )

    def get_approver(self, obj):
        if obj.layer_type == 'LINE_MANAGER':
            return obj.line_manager_lead
        if obj.layer_type == 'DEPARTMENT_HEAD':
            return obj.department_lead
        if obj.signatory:
            return ", ".join(
                obj.signatory.signatory.values_list('employee_id', flat=True)
            )
        return "-"
    get_approver.short_description = "Approver(s)"


@admin.register(SalaryAdvance)
class SalaryAdvanceAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'employee',
        'advance_amount',
        'installment_amount',
        'remaining_balance',
        'status',
        'advance_date',
        'approved_by',
    )
    list_filter = (
        'status',
        'advance_date',
        'employee__employee_company',
    )
    search_fields = (
        'employee__employee_id',
    )
    ordering = ('-advance_date',)

    readonly_fields = (
        'installment_amount',
        'remaining_balance',
        'total_recovered',
        'approved_at',
        'created_at',
        'updated_at',
    )

    fieldsets = (
        ("Employee & Amount", {
            "fields": (
                'employee',
                'advance_amount',
                'advance_date',
            )
        }),
        ("Recovery Details", {
            "fields": (
                'recovery_start_period',
                'recovery_installments',
                'installment_amount',
                'total_recovered',
                'remaining_balance',
            )
        }),
        ("Approval", {
            "fields": (
                'status',
                'approved_by',
                'approved_at',
            )
        }),
        ("Additional Info", {
            "fields": (
                'reason',
                'remarks',
            )
        }),
        ("System Fields", {
            "fields": (
                'created_at',
                'updated_at',
            )
        }),
    )

    inlines = [SalaryAdvanceApprovalLayerInline, AdvanceRecoveryInline, SalaryAdvanceLoanAdjustmentInline]

    def save_formset(self, request, form, formset, change):
        super().save_formset(request, form, formset, change)
        if formset.model is AdvanceRecovery:
            _recalculate_advance_totals(form.instance)

@admin.register(PayrollSettings)
class PayrollSettingsAdmin(admin.ModelAdmin):
    list_display = [
        'company', 
        'payroll_frequency', 
        'currency', 
        'overtime_calculation_enabled',
        'tax_calculation_enabled',
        'auto_calculate_tax',
        'use_fixed_30_days',
        'created_at',
        'fiscal_start',
        'fiscal_end'
    ]
    
    list_filter = [
        'payroll_frequency',
        'currency', 
        'overtime_calculation_enabled',
        'tax_calculation_enabled',
        'auto_calculate_tax',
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
                'fiscal_start',
                'fiscal_end'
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
                'auto_calculate_tax',
                'auto_calculate_statutory_deductions',
                'company_tax_percentage'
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

@admin.register(PayPeriod)
class PayPeriodAdmin(admin.ModelAdmin):
    list_display = [
        'pk',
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

@admin.register(SalaryGrade)
class SalaryGradeAdmin(admin.ModelAdmin):
    list_display = [
        'grade_name',
        'grade_code',
        'company', 
        'salary_range_display',
        'status_badge',
        'created_at'
    ]
    
    list_filter = [
        'is_active',
        'company',
        'created_at',
        'updated_at'
    ]
    
    search_fields = [
        'grade_name',
        'grade_code',
        'company__name',
        'company__short_name'
    ]
    
    readonly_fields = ['created_at', 'updated_at', 'salary_range_display']
    
    ordering = ['-max_salary']
    
    fieldsets = (
        ('Basic Information', {
            'fields': (
                'company',
                'grade_name',
                'grade_code',
            )
        }),
        ('Salary Range', {
            'fields': (
                'min_salary',
                'max_salary',
                'salary_range_display',
            )
        }),
        ('Additional Information', {
            'fields': (
                'description',
                'is_active',
            )
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['activate_grades', 'deactivate_grades', 'clone_selected_grades']
    
    def salary_range_display(self, obj):
        """Display salary range as formatted text"""
        if obj.min_salary and obj.max_salary:
            return f"{obj.min_salary:,.2f} - {obj.max_salary:,.2f}"
        return "N/A"
    salary_range_display.short_description = 'Salary Range'
    
    def status_badge(self, obj):
        """Display status as colored badge"""
        if obj.is_active:
            return format_html(
                '<span style="background-color: green; color: white; padding: 3px 8px; border-radius: 3px; font-size: 12px;">Active</span>'
            )
        else:
            return format_html(
                '<span style="background-color: red; color: white; padding: 3px 8px; border-radius: 3px; font-size: 12px;">Inactive</span>'
            )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'is_active'
    
    def has_add_permission(self, request):
        """Check if user can add salary grades"""
        return request.user.is_superuser or request.user.has_perm('payroll.add_salarygrade')
    
    def has_change_permission(self, request, obj=None):
        """Check if user can change salary grades"""
        return request.user.is_superuser or request.user.has_perm('payroll.change_salarygrade')
    
    def has_delete_permission(self, request, obj=None):
        """Check if user can delete salary grades"""
        return request.user.is_superuser or request.user.has_perm('payroll.delete_salarygrade')
    
    # Custom admin actions
    def activate_grades(self, request, queryset):
        """Activate selected salary grades"""
        updated = queryset.update(is_active=True)
        self.message_user(
            request,
            f'{updated} salary grade(s) activated successfully.'
        )
    activate_grades.short_description = "Activate selected salary grades"
    
    def deactivate_grades(self, request, queryset):
        """Deactivate selected salary grades"""
        updated = queryset.update(is_active=False)
        self.message_user(
            request,
            f'{updated} salary grade(s) deactivated successfully.'
        )
    deactivate_grades.short_description = "Deactivate selected salary grades"
    
    def clone_selected_grades(self, request, queryset):
        """Clone selected salary grades (creates copies with modified codes)"""
        cloned_count = 0
        for grade in queryset:
            try:
                # Create a copy with modified code
                new_code = f"{grade.grade_code}_COPY"
                new_name = f"{grade.grade_name} (Copy)"
                
                # Ensure unique code
                counter = 1
                while SalaryGrade.objects.filter(company=grade.company, grade_code=new_code).exists():
                    new_code = f"{grade.grade_code}_COPY_{counter}"
                    new_name = f"{grade.grade_name} (Copy {counter})"
                    counter += 1
                
                SalaryGrade.objects.create(
                    company=grade.company,
                    grade_name=new_name,
                    grade_code=new_code,
                    min_salary=grade.min_salary,
                    max_salary=grade.max_salary,
                    description=grade.description,
                    is_active=False  # Start as inactive
                )
                cloned_count += 1
            except Exception as e:
                self.message_user(
                    request,
                    f'Error cloning grade {grade.grade_name}: {str(e)}',
                    level='ERROR'
                )
        
        if cloned_count > 0:
            self.message_user(
                request,
                f'{cloned_count} salary grade(s) cloned successfully.'
            )
    clone_selected_grades.short_description = "Clone selected salary grades"
    
    def save_model(self, request, obj, form, change):
        """Custom save logic with validation"""
        try:
            # Validate the model before saving
            obj.full_clean()
            super().save_model(request, obj, form, change)
        except Exception as e:
            self.message_user(
                request,
                f'Error saving salary grade: {str(e)}',
                level='ERROR'
            )
            raise
    
    def get_search_results(self, request, queryset, search_term):
        """Custom search logic"""
        queryset, use_distinct = super().get_search_results(request, queryset, search_term)
        
        # Additional search in salary range
        if search_term.replace('.', '').replace(',', '').isdigit():
            try:
                search_amount = float(search_term.replace(',', ''))
                queryset |= self.model.objects.filter(
                    Q(min_salary__lte=search_amount, max_salary__gte=search_amount)
                )
                use_distinct = True
            except ValueError:
                pass
        
        return queryset, use_distinct

class TaxBracketAdminForm(forms.ModelForm):
    """Custom form for TaxBracket admin with enhanced validation"""
    
    class Meta:
        model = TaxBracket
        fields = '__all__'
        widgets = {
            'effective_from': forms.DateInput(attrs={'type': 'date'}),
            'effective_to': forms.DateInput(attrs={'type': 'date'}),
            'min_amount': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
            'max_amount': forms.NumberInput(attrs={'step': '0.01', 'min': '0'}),
            'tax_rate': forms.NumberInput(attrs={'step': '0.01', 'min': '0', 'max': '100'}),
        }
    
    def clean(self):
        cleaned_data = super().clean()
        company = cleaned_data.get('company')
        min_amount = cleaned_data.get('min_amount')
        max_amount = cleaned_data.get('max_amount')
        
        if company and min_amount is not None:
            # Validate tax bracket structure
            validation_result = TaxCalculationService.validate_tax_bracket_structure(
                company, exclude_bracket_id=self.instance.pk if self.instance else None
            )
            
            if validation_result['errors']:
                raise forms.ValidationError(
                    f"Tax bracket structure issues: {'; '.join(validation_result['errors'])}"
                )
        
        return cleaned_data

@admin.register(TaxBracket)
class TaxBracketAdmin(admin.ModelAdmin):
    """Admin configuration for TaxBracket model"""
    
    form = TaxBracketAdminForm
    
    # List display configuration
    list_display = [
        'bracket_name',
        'company_link',
        'gender',
        'amount_range_display',
        'tax_rate_display',
        'effective_period_display',
        'is_active_display',
        'created_at'
    ]
    
    list_filter = [
        'is_active',
        'company',
        'effective_from',
        'tax_rate',
        'created_at'
    ]
    
    search_fields = [
        'bracket_name',
        'company__name',
        'company__short_name'
    ]
    
    ordering = ['company__name', 'min_amount']
    
    # Form configuration
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'bracket_name', 'gender','is_active')
        }),
        ('Tax Configuration', {
            'fields': ('min_amount', 'max_amount', 'tax_rate'),
            'description': 'Configure the tax bracket amounts and rate. Leave max_amount blank for the highest bracket.'
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to'),
            'description': 'Define when this tax bracket is applicable. Leave effective_to blank if it\'s currently active.'
        }),
    )
    
    readonly_fields = ['created_at', 'updated_at']
    
    # Actions
    actions = ['activate_brackets', 'deactivate_brackets', 'validate_tax_structure']
    
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        queryset = super().get_queryset(request)
        return queryset.select_related('company')
    
    def company_link(self, obj):
        """Display company name with link to company admin"""
        if obj.company:
            url = reverse('admin:business_company_company_change', args=[obj.company.pk])
            return format_html('<a href="{}">{}</a>', url, obj.company.name)
        return '-'
    company_link.short_description = 'Company'
    company_link.admin_order_field = 'company__name'
    
    def amount_range_display(self, obj):
        """Display formatted amount range"""
        if obj.max_amount:
            return f"BDT {obj.min_amount:,.2f} - BDT {obj.max_amount:,.2f}"
        else:
            return f"BDT {obj.min_amount:,.2f}+"
    amount_range_display.short_description = 'Amount Range'
    amount_range_display.admin_order_field = 'min_amount'
    
    def tax_rate_display(self, obj):
        """Display formatted tax rate"""
        return f"{obj.tax_rate}%"
    tax_rate_display.short_description = 'Tax Rate'
    tax_rate_display.admin_order_field = 'tax_rate'
    
    def effective_period_display(self, obj):
        """Display effective period"""
        if obj.effective_to:
            return f"{obj.effective_from} to {obj.effective_to}"
        else:
            return f"{obj.effective_from} onwards"
    effective_period_display.short_description = 'Effective Period'
    effective_period_display.admin_order_field = 'effective_from'
    
    def is_active_display(self, obj):
        """Display active status with colored indicator"""
        if obj.is_active:
            return format_html(
                '<span style="color: green; font-weight: bold;">✓ Active</span>'
            )
        else:
            return format_html(
                '<span style="color: red; font-weight: bold;">✗ Inactive</span>'
            )
    is_active_display.short_description = 'Status'
    is_active_display.admin_order_field = 'is_active'
    
    def activate_brackets(self, request, queryset):
        """Bulk action to activate tax brackets"""
        count = queryset.update(is_active=True)
        self.message_user(
            request,
            f"Successfully activated {count} tax bracket(s)."
        )
    activate_brackets.short_description = "Activate selected tax brackets"
    
    def deactivate_brackets(self, request, queryset):
        """Bulk action to deactivate tax brackets"""
        count = queryset.update(is_active=False)
        self.message_user(
            request,
            f"Successfully deactivated {count} tax bracket(s)."
        )
    deactivate_brackets.short_description = "Deactivate selected tax brackets"
    
    def validate_tax_structure(self, request, queryset):
        """Bulk action to validate tax bracket structures"""
        companies = set(obj.company for obj in queryset if obj.company)
        
        validation_results = []
        for company in companies:
            result = TaxCalculationService.validate_tax_bracket_structure(company)
            validation_results.append({
                'company': company.name,
                'is_valid': result['is_valid'],
                'errors': result['errors'],
                'warnings': result['warnings']
            })
        
        # Create summary message
        valid_count = sum(1 for r in validation_results if r['is_valid'])
        total_count = len(validation_results)
        
        message = f"Validated {total_count} company tax structures. {valid_count} valid, {total_count - valid_count} with issues."
        
        if any(r['errors'] for r in validation_results):
            # Show detailed errors
            error_details = []
            for result in validation_results:
                if result['errors']:
                    error_details.append(f"{result['company']}: {'; '.join(result['errors'])}")
            
            message += f" Errors found: {'; '.join(error_details)}"
            self.message_user(request, message, level='ERROR')
        else:
            self.message_user(request, message)
    
    validate_tax_structure.short_description = "Validate tax bracket structures"
    
    def get_form(self, request, obj=None, **kwargs):
        """Customize form based on user permissions and object state"""
        form = super().get_form(request, obj, **kwargs)
        
        # Add help text for tax rate field
        if 'tax_rate' in form.base_fields:
            form.base_fields['tax_rate'].help_text = (
                "Enter tax rate as a percentage (e.g., 15.5 for 15.5%). "
                "Rate must be between 0 and 100."
            )
        
        # Add help text for amount fields
        if 'min_amount' in form.base_fields:
            form.base_fields['min_amount'].help_text = (
                "Minimum amount for this tax bracket (inclusive)."
            )
        
        if 'max_amount' in form.base_fields:
            form.base_fields['max_amount'].help_text = (
                "Maximum amount for this tax bracket (inclusive). "
                "Leave blank for the highest tax bracket."
            )
        
        return form
    
    def save_model(self, request, obj, form, change):
        """Custom save logic with validation"""
        # Perform additional validation before saving
        if obj.company:
            validation_result = TaxCalculationService.validate_tax_bracket_structure(
                obj.company, exclude_bracket_id=obj.pk if change else None
            )
            
            if validation_result['warnings']:
                # Log warnings for admin user
                warning_msg = f"Tax bracket saved with warnings: {'; '.join(validation_result['warnings'])}"
                self.message_user(request, warning_msg, level='WARNING')
        
        super().save_model(request, obj, form, change)

@admin.register(BonusType)
class BonusTypeAdmin(admin.ModelAdmin):
    """Admin interface for BonusType model"""
    
    list_display = [
        'bonus_name', 'company', 'bonus_code', 'calculation_type', 
        'default_amount', 'is_taxable', 'is_active_display','percentage'
    ]
    list_filter = [
        'company', 'calculation_type', 'is_taxable', 'is_active', 'created_at'
    ]
    search_fields = ['bonus_name', 'bonus_code', 'description', 'company__name']
    ordering = ['company', 'bonus_name']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'bonus_name', 'bonus_code')
        }),
        ('Calculation Settings', {
            'fields': ('calculation_type', 'default_amount', 'is_taxable')
        }),
        ('Status & Description', {
            'fields': ('is_active', 'description')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )
    readonly_fields = ['created_at', 'updated_at']
    
    actions = ['activate_bonus_types', 'deactivate_bonus_types']
    
    def is_active_display(self, obj):
        """Display active status with colored indicator"""
        if obj.is_active:
            return format_html(
                '<span style="color: green; font-weight: bold;">✓ Active</span>'
            )
        else:
            return format_html(
                '<span style="color: red; font-weight: bold;">✗ Inactive</span>'
            )
    is_active_display.short_description = 'Status'
    
    
    def activate_bonus_types(self, request, queryset):
        """Bulk action to activate bonus types"""
        updated = queryset.update(is_active=True)
        self.message_user(
            request, 
            f"Successfully activated {updated} bonus type(s)."
        )
    activate_bonus_types.short_description = "Activate selected bonus types"
    
    def deactivate_bonus_types(self, request, queryset):
        """Bulk action to deactivate bonus types"""
        updated = queryset.update(is_active=False)
        self.message_user(
            request, 
            f"Successfully deactivated {updated} bonus type(s)."
        )
    deactivate_bonus_types.short_description = "Deactivate selected bonus types"
    
    def get_queryset(self, request):
        """Optimize queryset with related objects"""
        queryset = super().get_queryset(request)
        return queryset.select_related('company').annotate(
            records_count=Count('bonusrecord')
        )


@admin.register(BonusRecord)
class BonusRecordAdmin(admin.ModelAdmin):
    """Admin interface for BonusRecord model"""
    
    list_display = [
        'employee_display', 'bonus_type', 'bonus_amount', 'bonus_date', 
        'status_display', 'approved_by_display', 'created_at'
    ]
    list_filter = [
        'status', 'bonus_type', 'bonus_type__company', 'bonus_date', 
        'created_at', 'approved_at'
    ]
    search_fields = [
        'employee__employee_id', 'employee__employee_first_name', 
        'employee__employee_last_name', 'bonus_type__bonus_name',
        'remarks'
    ]
    ordering = ['-created_at']
    date_hierarchy = 'bonus_date'
    
    fieldsets = (
        ('Employee & Bonus Information', {
            'fields': ('employee', 'bonus_type', 'pay_period')
        }),
        ('Amount & Date', {
            'fields': ('bonus_amount', 'bonus_date')
        }),
        ('Status & Approval', {
            'fields': ('status', 'approved_by', 'approved_at')
        }),
        ('Additional Information', {
            'fields': ('remarks',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )
    readonly_fields = ['created_at', 'updated_at', 'approved_at']
    
    actions = ['approve_bonus_records', 'mark_as_paid']
    
    def employee_display(self, obj):
        """Display employee information with link"""
        employee = obj.employee
        full_name = f"{employee.employee_first_name} {employee.employee_last_name}"
        return format_html(
            '<strong>{}</strong><br/><small>ID: {}</small>',
            full_name, employee.employee_id
        )
    employee_display.short_description = 'Employee'
    
    def status_display(self, obj):
        """Display status with colored indicator"""
        status_colors = {
            'PENDING': 'orange',
            'APPROVED': 'green',
            'REJECTED': 'red',
            'PAID': 'blue'
        }
        color = status_colors.get(obj.status, 'gray')
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color, obj.get_status_display()
        )
    status_display.short_description = 'Status'
    
    def approved_by_display(self, obj):
        """Display approver information"""
        if obj.approved_by:
            approver = obj.approved_by
            full_name = f"{approver.employee_first_name} {approver.employee_last_name}"
            return format_html(
                '{}<br/><small>{}</small>',
                full_name, 
                obj.approved_at.strftime('%Y-%m-%d %H:%M') if obj.approved_at else ''
            )
        return "Not approved"
    approved_by_display.short_description = 'Approved By'
    
    def approve_bonus_records(self, request, queryset):
        """Bulk action to approve pending bonus records"""
        pending_records = queryset.filter(status='PENDING')
        
        # Get current user's employee profile if available
        user_employee = getattr(request.user, 'employee_profile', None)
        if not user_employee:
            self.message_user(
                request, 
                "Cannot approve bonuses: User must have an employee profile.",
                level='ERROR'
            )
            return
        
        updated = pending_records.update(
            status='APPROVED',
            approved_by=user_employee,
            approved_at=timezone.now()
        )
        
        self.message_user(
            request, 
            f"Successfully approved {updated} bonus record(s)."
        )
    approve_bonus_records.short_description = "Approve selected bonus records"
    
    def mark_as_paid(self, request, queryset):
        """Bulk action to mark approved bonus records as paid"""
        approved_records = queryset.filter(status='APPROVED')
        updated = approved_records.update(status='PAID')
        
        self.message_user(
            request, 
            f"Successfully marked {updated} bonus record(s) as paid."
        )
    mark_as_paid.short_description = "Mark selected records as paid"
    
    def get_queryset(self, request):
        """Optimize queryset with related objects"""
        queryset = super().get_queryset(request)
        return queryset.select_related(
            'employee', 'bonus_type', 'bonus_type__company', 
            'pay_period', 'approved_by'
        )
    
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Customize foreign key fields"""
        if db_field.name == "employee":
            kwargs["queryset"] = db_field.related_model.objects.select_related(
                'employee_company'
            ).order_by('employee_id')
        elif db_field.name == "bonus_type":
            kwargs["queryset"] = db_field.related_model.objects.filter(
                is_active=True
            ).select_related('company').order_by('company__name', 'bonus_name')
        elif db_field.name == "approved_by":
            kwargs["queryset"] = db_field.related_model.objects.select_related(
                'employee_company'
            ).order_by('employee_id')
        
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(LoanType)
class LoanTypeAdmin(admin.ModelAdmin):
    """Admin configuration for LoanType model"""

    list_display = [
        'loan_name', 'company', 'loan_code', 'max_loan_amount',
        'interest_rate', 'max_repayment_period_months', 'repayment_type',
        'is_active', 'active_loans_count', 'created_at',
        'allow_multiple'
    ]
    list_filter = [
        'company', 'repayment_type', 'is_active', 'created_at'
    ]
    search_fields = [
        'loan_name', 'loan_code', 'company__name', 'description'
    ]
    readonly_fields = ['created_at', 'updated_at']
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'loan_name', 'loan_code', 'description')
        }),
        ('Loan Configuration', {
            'fields': (
                'allow_multiple','max_loan_amount', 'interest_rate',
                'max_repayment_period_months', 'repayment_type'
            )
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def active_loans_count(self, obj):
        """Display count of active loans for this loan type"""
        # LIVE_STATUSES rather than the old ['APPROVED', 'ACTIVE'] literal, which stopped
        # counting loans the day DISBURSED was introduced.
        count = obj.employeeloan_set.filter(
            status__in=['PENDING'] + list(EmployeeLoan.LIVE_STATUSES)
        ).count()
        if count > 0:
            url = reverse('admin:service_payroll_employeeloan_changelist')
            return format_html(
                '<a href="{}?loan_type__id__exact={}">{}</a>',
                url, obj.id, count
            )
        return count

    active_loans_count.short_description = 'Active Loans'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('company')


class LoanRepaymentInline(admin.TabularInline):
    model = LoanRepayment
    fk_name = 'loan'
    extra = 1
    fields = ('pay_period', 'payroll_record', 'repayment_date', 'amount_paid', 'principal_amount', 'interest_amount', 'source', 'remarks')
    readonly_fields = ('source',)
    autocomplete_fields = ('pay_period', 'payroll_record')


@admin.register(EmployeeLoan)
class EmployeeLoanAdmin(admin.ModelAdmin):
    """Admin configuration for EmployeeLoan model"""

    list_display = [
        'pk','employee', 'loan_type', 'loan_amount', 'remaining_balance',
        'status', 'loan_date', 'progress_bar', 'total_repayments'
    ]
    list_filter = [
        'status', 'loan_type', 'loan_date', 'employee__employee_company',
        'approved_at', 'created_at'
    ]
    search_fields = [
        'employee__employee_id', 'employee__employee_first_name',
        'employee__employee_last_name', 'loan_type__loan_name'
    ]
    readonly_fields = [
        'remaining_balance', 'created_at', 'updated_at',
        'loan_progress', 'total_repayments_made'
    ]
    date_hierarchy = 'loan_date'

    fieldsets = (
        ('Loan Information', {
            'fields': (
                'employee', 'loan_type', 'loan_amount', 'interest_rate',
                'loan_date', 'repayment_start_date'
            )
        }),
        ('Repayment Details', {
            'fields': (
                'total_installments', 'installment_amount',
                'total_paid', 'remaining_balance'
            )
        }),
        ('Status and Approval', {
            'fields': (
                'status', 'approved_by', 'approved_at', 'remarks'
            )
        }),
        ('Progress Information', {
            'fields': ('loan_progress', 'total_repayments_made'),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def progress_bar(self, obj):
        """Display a progress bar for loan repayment"""
        if obj.loan_amount > 0:
            percentage = int((obj.total_paid / obj.loan_amount) * 100)
            color = 'green' if percentage == 100 else 'blue' if percentage > 50 else 'orange'
            return format_html(
                '<div style="width: 100px; background-color: #f0f0f0;">'
                '<div style="width: {}%; background-color: {}; height: 20px; text-align: center; color: white;">'
                '{}%</div></div>',
                percentage, color, percentage
            )
        return "N/A"

    progress_bar.short_description = 'Progress'

    def total_repayments(self, obj):
        """Display total number of repayments"""
        count = obj.repayments.count()
        if count > 0:
            url = reverse('admin:service_payroll_loanrepayment_changelist')
            return format_html(
                '<a href="{}?loan__id__exact={}">{}</a>',
                url, obj.id, count
            )
        return count

    total_repayments.short_description = 'Repayments'

    def loan_progress(self, obj):
        """Detailed loan progress information"""
        try:
            if obj.loan_amount > 0:
                percentage = (obj.total_paid / obj.loan_amount) * 100
                return f"{percentage:.1f}% ({obj.total_paid} / {obj.loan_amount})"
            return "N/A"
        except:
            return "N/A"

    loan_progress.short_description = 'Loan Progress'

    def total_repayments_made(self, obj):
        """Total repayments made"""
        return obj.repayments.count()

    total_repayments_made.short_description = 'Total Repayments'

    actions = ['approve_selected_loans', 'activate_selected_loans']

    def approve_selected_loans(self, request, queryset):
        """Bulk approve selected pending loans"""
        pending_loans = queryset.filter(status='PENDING')
        count = 0
        for loan in pending_loans:
            loan.status = 'APPROVED'
            loan.approved_by = request.user.employee_profile if hasattr(request.user, 'employee_profile') else None
            loan.save()
            count += 1

        self.message_user(request, f'{count} loans were approved.')

    approve_selected_loans.short_description = 'Approve selected pending loans'

    def activate_selected_loans(self, request, queryset):
        """Bulk activate selected approved loans.

        Includes DISBURSED: since disbursement gating, a loan that has been paid out sits at
        DISBURSED rather than APPROVED, and this action would otherwise silently select
        nothing.
        """
        approved_loans = queryset.filter(status__in=EmployeeLoan.APPROVED_STATUSES)
        count = 0
        for loan in approved_loans:
            loan.status = 'ACTIVE'
            loan.save()
            count += 1

        self.message_user(request, f'{count} loans were activated.')

    activate_selected_loans.short_description = 'Activate selected approved loans'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'employee', 'loan_type', 'approved_by'
        ).prefetch_related('repayments')

    inlines = [LoanRepaymentInline]

    def save_formset(self, request, form, formset, change):
        super().save_formset(request, form, formset, change)
        if formset.model is LoanRepayment:
            _recalculate_loan_totals(form.instance)


class _SettlementReadOnlyAdmin(admin.ModelAdmin):
    """Look, don't touch: a settlement's money moves the loan, its schedule and a voucher
    together, and only the Loan Repayments page does all three."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LoanSettlement)
class LoanSettlementAdmin(_SettlementReadOnlyAdmin):
    list_display = ('pk', 'loan', 'settlement_type', 'amount', 'amount_received', 'status', 'created_at')
    list_filter = ('status', 'settlement_type', 'loan__employee__employee_company')
    search_fields = ('loan__employee__employee_id',)
    list_select_related = ('loan__employee', 'loan__loan_type')


@admin.register(LoanSettlementReceipt)
class LoanSettlementReceiptAdmin(_SettlementReadOnlyAdmin):
    list_display = ('pk', 'settlement', 'amount', 'principal_amount', 'interest_amount',
                    'receipt_date', 'payment_method', 'status')
    list_filter = ('status', 'payment_method', 'is_legacy_backfill')
    search_fields = ('settlement__loan__employee__employee_id',)


@admin.register(LoanRepayment)
class LoanRepaymentAdmin(admin.ModelAdmin):
    """Admin configuration for LoanRepayment model"""

    list_display = [
        'loan_display', 'employee_name', 'repayment_date',
        'amount_paid', 'principal_amount', 'interest_amount', 'source',
        'remaining_balance_after', 'pay_period_display'
    ]
    list_filter = [
        'repayment_date', 'loan__status', 'loan__loan_type',
        'pay_period', 'created_at'
    ]
    search_fields = [
        'loan__employee__employee_id',
        'loan__employee__employee_first_name',
        'loan__employee__employee_last_name',
        'loan__loan_type__loan_name'
    ]
    readonly_fields = [
        'created_at', 'updated_at', 'remaining_balance_after',
        'loan_status_display'
    ]
    date_hierarchy = 'repayment_date'

    fieldsets = (
        ('Repayment Information', {
            'fields': (
                'loan', 'pay_period', 'repayment_date','payroll_record',
            )
        }),
        ('Payment Details', {
            'fields': (
                'amount_paid', 'principal_amount', 'interest_amount'
            )
        }),
        ('Loan Information', {
            'fields': (
                'remaining_balance_after', 'loan_status_display'
            ),
            'classes': ('collapse',)
        }),
        ('Additional Information', {
            'fields': ('remarks',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def loan_display(self, obj):
        """Display loan information with link"""
        try:
            if obj.loan and obj.loan.employee and obj.loan.loan_type:
                # Fixed: Changed from 'admin:payroll_employeeloan_change' to 'admin:service_payroll_employeeloan_change'
                url = reverse('admin:service_payroll_employeeloan_change', args=[obj.loan.id])
                return format_html(
                    '<a href="{}">{} - {}</a>',
                    url, 
                    obj.loan.employee.employee_id or 'Unknown ID', 
                    obj.loan.loan_type.loan_name or 'Unknown Loan Type'
                )
            else:
                return "Invalid Loan Reference"
        except Exception:
            return "Error Loading Loan"

    loan_display.short_description = 'Loan'

    def employee_name(self, obj):
        """Display employee name"""
        try:
            if obj.loan and obj.loan.employee:
                first_name = obj.loan.employee.employee_first_name or ''
                last_name = obj.loan.employee.employee_last_name or ''
                full_name = f"{first_name} {last_name}".strip()
                return full_name if full_name else 'Unknown Employee'
            else:
                return "No Employee"
        except Exception:
            return "Error Loading Employee"

    employee_name.short_description = 'Employee'

    def remaining_balance_after(self, obj):
        """Display loan remaining balance after this payment"""
        try:
            if obj.loan and hasattr(obj.loan, 'remaining_balance'):
                balance = obj.loan.remaining_balance
                if balance is not None:
                    return f"{balance:,.2f}"
                else:
                    return "N/A"
            else:
                return "No Loan Data"
        except Exception:
            return "Error"

    remaining_balance_after.short_description = 'Remaining Balance'

    def pay_period_display(self, obj):
        """Display pay period name"""
        try:
            if obj.pay_period:
                return obj.pay_period.period_name or f"Period {obj.pay_period.id}"
            else:
                return "No Pay Period"
        except Exception:
            return "Error"

    pay_period_display.short_description = 'Pay Period'

    def loan_status_display(self, obj):
        """Display current loan status"""
        try:
            if obj.loan:
                status = obj.loan.status
                color_map = {
                    'PENDING': 'orange',
                    'APPROVED': 'blue',
                    'ACTIVE': 'green',
                    'COMPLETED': 'grey',
                    'REJECTED': 'red',
                    'CANCELLED': 'red'
                }
                color = color_map.get(status, 'black')
                return format_html(
                    '<span style="color: {}; font-weight: bold;">{}</span>',
                    color, status
                )
            else:
                return "No Loan"
        except Exception:
            return "Error"

    loan_status_display.short_description = 'Loan Status'

    def get_queryset(self, request):
        """Optimize queryset with proper error handling"""
        try:
            return super().get_queryset(request).select_related(
                'loan', 
                'loan__employee', 
                'loan__loan_type', 
                'pay_period'
            )
        except Exception:
            # Fallback to basic queryset if select_related fails
            return super().get_queryset(request)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Customize foreign key fields with proper filtering"""
        try:
            if db_field.name == "loan":
                # Only loans a repayment can actually be recorded against — i.e. ones the
                # money has left for. The literal here excluded DISBURSED, so the picker
                # offered no loan at all between payout and first repayment.
                kwargs["queryset"] = EmployeeLoan.objects.select_related(
                    'employee', 'loan_type'
                ).filter(
                    status__in=EmployeeLoan.RECOVERABLE_STATUSES
                ).order_by('employee__employee_id')
            elif db_field.name == "pay_period":
                # Only show open or processing pay periods
                kwargs["queryset"] = PayPeriod.objects.filter(
                    status__in=['OPEN', 'PROCESSING']
                ).order_by('-start_date')
        except Exception:
            # If filtering fails, use default queryset
            pass
        
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        """Custom save with validation"""
        try:
            # Validate that the loan has actually been disbursed. A repayment against a loan
            # that was never paid out is money taken from someone who received none.
            if obj.loan and obj.loan.status not in EmployeeLoan.RECOVERABLE_STATUSES:
                raise ValidationError(
                    "Can only create repayments for a disbursed loan "
                    f"(status is '{obj.loan.status}')."
                )
            
            # Validate repayment amount doesn't exceed remaining balance
            if obj.loan and obj.amount_paid > obj.loan.remaining_balance:
                raise ValidationError("Repayment amount cannot exceed remaining loan balance.")
            
            super().save_model(request, obj, form, change)

            # Recalculate loan totals from all repayments after saving
            if obj.loan:
                _recalculate_loan_totals(obj.loan)

        except ValidationError:
            raise
        except Exception as e:
            from django.contrib import messages
            messages.error(request, f"Error saving loan repayment: {str(e)}")
            raise

    # def has_delete_permission(self, request, obj=None):
    #     """Restrict deletion of repayments for completed loans"""
    #     if obj and obj.loan and obj.loan.status == 'COMPLETED':
    #         return False
    #     return super().has_delete_permission(request, obj)

    def get_readonly_fields(self, request, obj=None):
        """Make certain fields readonly based on loan status"""
        readonly_fields = list(self.readonly_fields)
        
        if obj and obj.loan and obj.loan.status == 'COMPLETED':
            # Make most fields readonly for completed loans
            readonly_fields.extend(['loan', 'amount_paid', 'principal_amount', 'interest_amount', 'repayment_date'])
        
        return readonly_fields

    actions = ['recalculate_loan_balances']

    def recalculate_loan_balances(self, request, queryset):
        """Bulk action to recalculate loan balances"""
        updated_loans = {}

        for repayment in queryset:
            if repayment.loan:
                updated_loans[repayment.loan_id] = repayment.loan

        for loan in updated_loans.values():
            _recalculate_loan_totals(loan)

        self.message_user(
            request,
            f"Recalculated balances for {len(updated_loans)} loan(s)."
        )

    recalculate_loan_balances.short_description = "Recalculate loan balances"

    def delete_model(self, request, obj):
        """Recalculate the loan's totals after a single repayment is deleted"""
        loan = obj.loan
        super().delete_model(request, obj)
        if loan:
            _recalculate_loan_totals(loan)

    def delete_queryset(self, request, queryset):
        """Recalculate affected loans' totals after bulk repayment deletion"""
        loans = {repayment.loan_id: repayment.loan for repayment in queryset if repayment.loan_id}
        super().delete_queryset(request, queryset)
        for loan in loans.values():
            _recalculate_loan_totals(loan)

@admin.register(PayrollSignatoryLayer)
class PayrollSignatoryLayerAdmin(admin.ModelAdmin):
    pass

@admin.register(PayrollSignatoryApprovalLayer)
class PayrollSignatoryApprovalLayerAdmin(admin.ModelAdmin):
    
    list_display = ('pk','payroll_run','signatory','status')

@admin.register(OutstandingDeductions)
class OutstandingDeductionsAdmin(admin.ModelAdmin):
    list_display = ('employee', 'payroll_run', 'total_outstanding', 'created_at', 'updated_at','payment_history','outstanding')
    list_filter = ('payroll_run', 'employee')
    search_fields = ('employee__employee_id', 'payroll_run__id')
    readonly_fields = ('created_at', 'updated_at')

@admin.register(OutstandingDeductionsSystemGenerated)
class OutstandingDeductionsSystemGeneratedAdmin(admin.ModelAdmin):
    list_display = ('employee', 'payroll_run', 'total_outstanding', 'created_at', 'updated_at','payment_history','outstanding')
    list_filter = ('payroll_run', 'employee')
    search_fields = ('employee__employee_id', 'payroll_run__id')
    readonly_fields = ('created_at', 'updated_at')

@admin.register(TaxDetails)
class TaxDetailsAdmin(admin.ModelAdmin):
    list_display = ('payroll_run','employee','tax_details')
    readonly_fields = ('created_at', 'updated_at')

@admin.register(AdvanceRecovery)
class AdvanceRecoveryAdmin(admin.ModelAdmin):
    list_display = (
        'advance', 'pay_period', 'recovery_date', 'amount_recovered', 'created_at',
    )
    list_filter = ('recovery_date', 'advance__status', 'pay_period', 'created_at')
    search_fields = (
        'advance__employee__employee_id',
        'advance__employee__employee_first_name',
        'advance__employee__employee_last_name',
    )
    readonly_fields = ('created_at', 'updated_at')
    date_hierarchy = 'recovery_date'

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Restrict the advance choices to advances that can still be recovered against"""
        try:
            if db_field.name == "advance":
                # RECOVERABLE_STATUSES: a recovery can only be recorded against an advance
                # that has actually been handed over. The old literal included APPROVED,
                # which allowed recording recovery of money nobody had received.
                kwargs["queryset"] = SalaryAdvance.objects.select_related(
                    'employee'
                ).filter(
                    status__in=SalaryAdvance.RECOVERABLE_STATUSES
                ).order_by('employee__employee_id')
            elif db_field.name == "pay_period":
                kwargs["queryset"] = PayPeriod.objects.filter(
                    status__in=['OPEN', 'PROCESSING']
                ).order_by('-start_date')
        except Exception:
            pass

        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        """Recalculate the salary advance's totals after saving a recovery"""
        super().save_model(request, obj, form, change)
        if obj.advance:
            _recalculate_advance_totals(obj.advance)

    def delete_model(self, request, obj):
        """Recalculate the salary advance's totals after a single recovery is deleted"""
        advance = obj.advance
        super().delete_model(request, obj)
        if advance:
            _recalculate_advance_totals(advance)

    def delete_queryset(self, request, queryset):
        """Recalculate affected advances' totals after bulk recovery deletion"""
        advances = {recovery.advance_id: recovery.advance for recovery in queryset if recovery.advance_id}
        super().delete_queryset(request, queryset)
        for advance in advances.values():
            _recalculate_advance_totals(advance)


class PayrollPaymentCollectionAdminForm(forms.ModelForm):
    """Cross-field validation for a payment collection request.

    Mirrors the checks ``PayrollPaymentCollectionCreateSerializer`` already
    enforces via the API - repeated here because the admin form is a second
    way to write this model and would otherwise skip them, either raising an
    opaque IntegrityError on the live-request constraint or silently letting
    an admin request money for a payroll that does not exist or was already
    paid.
    """

    class Meta:
        model = PayrollPaymentCollection
        fields = '__all__'

    def clean(self):
        cleaned_data = super().clean()
        employee = cleaned_data.get('employee')
        payroll_run = cleaned_data.get('payroll_run')

        if not employee or not payroll_run:
            return cleaned_data

        if payroll_run.status != 'APPROVED':
            raise forms.ValidationError(
                "Payment can only be collected against an approved payroll run "
                f"(this one is '{payroll_run.status}')."
            )

        record = PayrollRecord.objects.filter(
            payroll_run=payroll_run, employee=employee
        ).first()
        if not record:
            raise forms.ValidationError(
                f"{employee.employee_full_name()} ({employee.employee_id}) has no payroll "
                f"record in '{payroll_run.run_name}', so there is nothing to collect."
            )
        if record.is_paid:
            raise forms.ValidationError(
                "This payroll has already been paid; nothing to collect."
            )

        # The same live-request rule as the model's UniqueConstraint, checked
        # here so the admin shows a field-level message instead of the
        # database's IntegrityError.
        clash = PayrollPaymentCollection.objects.filter(
            payroll_run=payroll_run, employee=employee,
        ).exclude(status='REJECTED')
        if self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError(
                f"{employee.employee_full_name()} ({employee.employee_id}) already has a "
                f"live payment collection request for '{payroll_run.run_name}'."
            )

        # `amount` is never taken from the form, admin included - it is always
        # the payroll record's net salary, re-snapshotted on every save. See
        # the field's own comment on the model.
        cleaned_data['amount'] = record.net_salary
        return cleaned_data


@admin.register(PayrollPaymentCollection)
class PayrollPaymentCollectionAdmin(admin.ModelAdmin):
    """Admin control for payroll payment collection requests.

    A request moves through DRAFT -> PENDING -> APPROVED/REJECTED via the
    employee-facing API and the ERP signatory chain, not through this screen -
    ``approved_at``/``approved_by`` are read-only here because the signatory
    handler is what writes them (see
    ``utils_payroll_payment_collection_signatory_handler.py``). What this
    admin is for is the operational view: seeing every request, and letting
    ops create or correct one without going through the app, with the same
    guards the API applies against picking the wrong employee or payroll run.
    """

    form = PayrollPaymentCollectionAdminForm

    list_display = [
        'pk', 'employee_display', 'payroll_run', 'amount',
        'status_display', 'is_paid_display', 'approved_by', 'created_at',
    ]
    list_filter = [
        'status', 'employee__employee_company', 'payroll_run', 'created_at', 'approved_at',
    ]
    search_fields = [
        'employee__employee_id', 'employee__employee_first_name',
        'employee__employee_last_name', 'payroll_run__run_name', 'reason',
    ]
    ordering = ['-created_at']
    date_hierarchy = 'created_at'

    fieldsets = (
        ('Employee & Payroll Run', {
            'fields': ('employee', 'payroll_run')
        }),
        ('Request Details', {
            'fields': ('amount', 'reason', 'remarks', 'status')
        }),
        ('Approval', {
            'fields': ('approved_at', 'approved_by')
        }),
        ('Created / Updated By', {
            'fields': ('created_by', 'updated_by'),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def employee_display(self, obj):
        return format_html(
            '<strong>{}</strong><br/><small>ID: {}</small>',
            obj.employee.employee_full_name(), obj.employee.employee_id,
        )
    employee_display.short_description = 'Employee'

    def status_display(self, obj):
        status_colors = {
            'DRAFT': 'gray',
            'PENDING': 'orange',
            'APPROVED': 'green',
            'REJECTED': 'red',
        }
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            status_colors.get(obj.status, 'gray'), obj.get_status_display(),
        )
    status_display.short_description = 'Status'

    def is_paid_display(self, obj):
        """Whether the payroll this request is against has actually been paid.

        Not a field on this model - there is no PAID status here, on purpose:
        the money moves through the payroll run's own PayrollRecord, and
        duplicating that as a second status here is exactly what would let
        the two disagree.
        """
        record = obj.payroll_record()
        if not record:
            return format_html('<span style="color: gray;">no record</span>')
        if record.is_paid:
            return format_html('<span style="color: blue; font-weight: bold;">PAID</span>')
        return format_html('<span style="color: gray;">unpaid</span>')
    is_paid_display.short_description = 'Payroll Status'

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = ['amount', 'approved_at', 'approved_by',
                            'created_by', 'updated_by', 'created_at', 'updated_at']
        # Once a request has left DRAFT it is live in the ERP signatory chain
        # against a specific employee and payroll run - changing either out
        # from under an in-flight or already-approved request would leave
        # that chain, and any voucher already posted against it, referring to
        # the wrong person or run.
        if obj and obj.status != 'DRAFT':
            readonly_fields.extend(['employee', 'payroll_run'])
        return readonly_fields

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        try:
            if db_field.name == "employee":
                kwargs["queryset"] = EmployeeBasicInformation.objects.select_related(
                    'employee_company'
                ).order_by('employee_id')
            elif db_field.name == "payroll_run":
                # Only APPROVED runs have money to collect against - PENDING/
                # DRAFT/CALCULATED runs have nothing settled yet, and a
                # REVERSED or already fully-PAID run is not what an early
                # collection request is for.
                kwargs["queryset"] = PayrollRun.objects.filter(
                    status='APPROVED'
                ).select_related('company', 'pay_period').order_by('-pay_period__start_date')
            elif db_field.name in ('approved_by', 'created_by', 'updated_by'):
                kwargs["queryset"] = EmployeeBasicInformation.objects.select_related(
                    'employee_company'
                ).order_by('employee_id')
        except Exception:
            pass

        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        if not change:
            actor = getattr(request.user, 'employee_profile', None)
            obj.created_by = obj.created_by or actor
            obj.updated_by = actor
        else:
            obj.updated_by = getattr(request.user, 'employee_profile', None) or obj.updated_by
        super().save_model(request, obj, form, change)

    def has_delete_permission(self, request, obj=None):
        # Mirrors the API's own delete rule: a request already submitted is
        # live in someone's approval queue, and deleting it out from under
        # that would leave the ERP signatory chain pointing at nothing.
        if obj is not None and obj.status != 'DRAFT':
            return False
        return super().has_delete_permission(request, obj)

    def delete_queryset(self, request, queryset):
        protected = queryset.exclude(status='DRAFT')
        deletable = queryset.filter(status='DRAFT')
        deleted_count = deletable.count()
        deletable.delete()
        if protected.exists():
            messages.warning(
                request,
                f"{protected.count()} request(s) were left alone - only DRAFT requests "
                f"can be deleted."
            )
        if deleted_count:
            messages.success(request, f"{deleted_count} request(s) deleted.")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'employee', 'employee__employee_company', 'payroll_run',
            'payroll_run__pay_period', 'approved_by', 'created_by', 'updated_by',
        )


@admin.register(LoanSettings)
class LoanSettingsAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'company',
        'enforce_default_template',
        'created_at',
        'updated_at',
    )
    list_filter = (
        'enforce_default_template',
        'company',
    )
    search_fields = ('company__name',)
    readonly_fields = ('created_at', 'updated_at')

@admin.register(LoanSignatoryLayer)
class LoanSignatoryLayerAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'company',
        'signatory_layer',
        'signatory_count',
        'created_at',
    )
    list_filter = ('company',)
    search_fields = ('company__name',)
    filter_horizontal = ('signatory',)
    ordering = ('company', 'signatory_layer')
    readonly_fields = ('created_at', 'updated_at')

    def signatory_count(self, obj):
        return obj.signatory.count()
    signatory_count.short_description = "No. of Signatories"

class LoanApprovalLayerInline(admin.TabularInline):
    model = LoanSignatoryApprovalLayer
    extra = 0
    can_delete = False
    readonly_fields = (
        'pk',
        'layer_type',
        'layer_order',
        'status',
        'signatory',
        'line_manager_lead',
        'department_lead',
        'action_by',
        'created_at',
        'updated_at',
    )
    ordering = ('layer_order', 'pk')

    def has_add_permission(self, request, obj=None):
        return False
    
@admin.register(LoanSignatoryApprovalLayer)
class LoanSignatoryApprovalLayerAdmin(admin.ModelAdmin):
    list_display = (
        'pk',
        'loan',
        'layer_type',
        'layer_order',
        'status',
        'get_approver',
        'action_by',
        'created_at',
    )
    list_filter = (
        'layer_type',
        'status',
    )
    search_fields = (
        'loan__employee__employee_id',
        'loan__employee__employee_full_name',
    )
    ordering = ('loan', 'layer_order', 'pk')
    readonly_fields = (
        'loan',
        'signatory',
        'line_manager_lead',
        'department_lead',
        'layer_type',
        'layer_order',
        'created_at',
        'updated_at',
    )

    def get_approver(self, obj):
        if obj.layer_type == 'LINE_MANAGER':
            return obj.line_manager_lead
        if obj.layer_type == 'DEPARTMENT_HEAD':
            return obj.department_lead
        if obj.signatory:
            return ", ".join(
                obj.signatory.signatory.values_list('employee_id', flat=True)
            )
        return "-"
    get_approver.short_description = "Approver(s)"


@admin.register(PayrollRecordLocationChange)
class PayrollRecordLocationChangeAdmin(admin.ModelAdmin):
    list_display = ['employee', 'payroll_run', 'old_location', 'new_location', 'changed_by',
                    'changed_at', 'erp_status', 'erp_voucher_no']
    list_filter = ['erp_status', 'payroll_run__company', 'payroll_run']
    search_fields = ['employee__employee_id', 'employee__employee_first_name',
                     'payroll_run__run_name', 'reason']
    readonly_fields = ['payroll_record', 'payroll_run', 'employee', 'old_location',
                       'new_location', 'reason', 'changed_by', 'changed_at', 'reclass_date',
                       'erp_status', 'erp_voucher_no', 'last_error', 'attempts']
    actions = ['retry_erp_reclass']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='Retry the ERP cost-centre reclass')
    def retry_erp_reclass(self, request, queryset):
        from service_payroll.utils.utils_payroll.payroll_location_change import queue_reclass

        retried = 0
        for change in queryset.filter(erp_status__in=[PayrollRecordLocationChange.ERP_FAILED,
                                                      PayrollRecordLocationChange.ERP_PENDING]):
            change.erp_status = PayrollRecordLocationChange.ERP_PENDING
            change.save(update_fields=['erp_status'])
            queue_reclass(change.pk)
            retried += 1
        self.message_user(request, f'Queued {retried} reclass(es).', messages.SUCCESS)
