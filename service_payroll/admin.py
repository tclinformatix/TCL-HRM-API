from django import forms
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.utils import timezone
from django.db.models import Q,Count,Sum
from .models import *
from .utils_tax import TaxCalculationService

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
    
    ordering = ['company', 'min_salary', 'grade_name']
    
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
    
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        return super().get_queryset(request).select_related('company')
    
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
            'fields': ('company', 'bracket_name', 'is_active')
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
            return f"${obj.min_amount:,.2f} - ${obj.max_amount:,.2f}"
        else:
            return f"${obj.min_amount:,.2f}+"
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
        'default_amount', 'is_taxable', 'is_active_display', 'bonus_records_count'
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
    
    def bonus_records_count(self, obj):
        """Display count of bonus records using this type"""
        count = obj.bonusrecord_set.count()
        if count > 0:
            url = reverse('admin:payroll_bonusrecord_changelist')
            return format_html(
                '<a href="{}?bonus_type__id__exact={}">{} records</a>',
                url, obj.id, count
            )
        return "0 records"
    bonus_records_count.short_description = 'Bonus Records'
    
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


# Custom admin site configuration for better organization
class BonusAdminSite(admin.AdminSite):
    """Custom admin site for bonus management"""
    site_header = "Bonus Management System"
    site_title = "Bonus Admin"
    index_title = "Bonus Management"
    
    def index(self, request, extra_context=None):
        """Custom admin index with bonus statistics"""
        extra_context = extra_context or {}
        
        # Get bonus statistics
        total_bonus_types = BonusType.objects.count()
        active_bonus_types = BonusType.objects.filter(is_active=True).count()
        
        total_bonus_records = BonusRecord.objects.count()
        pending_approvals = BonusRecord.objects.filter(status='PENDING').count()
        approved_bonuses = BonusRecord.objects.filter(status='APPROVED').count()
        paid_bonuses = BonusRecord.objects.filter(status='PAID').count()
        
        # Calculate total bonus amounts
        total_bonus_amount = BonusRecord.objects.filter(
            status__in=['APPROVED', 'PAID']
        ).aggregate(total=Sum('bonus_amount'))['total'] or 0
        
        extra_context.update({
            'bonus_stats': {
                'total_bonus_types': total_bonus_types,
                'active_bonus_types': active_bonus_types,
                'total_bonus_records': total_bonus_records,
                'pending_approvals': pending_approvals,
                'approved_bonuses': approved_bonuses,
                'paid_bonuses': paid_bonuses,
                'total_bonus_amount': total_bonus_amount,
            }
        })
        
        return super().index(request, extra_context)


@admin.register(LoanType)
class LoanTypeAdmin(admin.ModelAdmin):
    """Admin configuration for LoanType model"""

    list_display = [
        'loan_name', 'company', 'loan_code', 'max_loan_amount',
        'interest_rate', 'max_repayment_period_months', 'repayment_type',
        'is_active', 'active_loans_count', 'created_at'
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
                'max_loan_amount', 'interest_rate',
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
        count = obj.employeeloan_set.filter(status__in=['PENDING', 'APPROVED', 'ACTIVE']).count()
        if count > 0:
            url = reverse('admin:payroll_employeeloan_changelist')
            return format_html(
                '<a href="{}?loan_type__id__exact={}">{}</a>',
                url, obj.id, count
            )
        return count

    active_loans_count.short_description = 'Active Loans'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('company')


@admin.register(EmployeeLoan)
class EmployeeLoanAdmin(admin.ModelAdmin):
    """Admin configuration for EmployeeLoan model"""

    list_display = [
        'employee', 'loan_type', 'loan_amount', 'remaining_balance',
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
            url = reverse('admin:payroll_loanrepayment_changelist')
            return format_html(
                '<a href="{}?loan__id__exact={}">{}</a>',
                url, obj.id, count
            )
        return count

    total_repayments.short_description = 'Repayments'

    def loan_progress(self, obj):
        """Detailed loan progress information"""
        if obj.loan_amount > 0:
            percentage = (obj.total_paid / obj.loan_amount) * 100
            return f"{percentage:.1f}% ({obj.total_paid} / {obj.loan_amount})"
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
        """Bulk activate selected approved loans"""
        approved_loans = queryset.filter(status='APPROVED')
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


@admin.register(LoanRepayment)
class LoanRepaymentAdmin(admin.ModelAdmin):
    """Admin configuration for LoanRepayment model"""

    list_display = [
        'loan_display', 'employee_name', 'repayment_date',
        'amount_paid', 'principal_amount', 'interest_amount',
        'remaining_balance_after', 'pay_period'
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
                'loan', 'pay_period', 'repayment_date'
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
        url = reverse('admin:payroll_employeeloan_change', args=[obj.loan.id])
        return format_html(
            '<a href="{}">{} - {}</a>',
            url, obj.loan.employee.employee_id, obj.loan.loan_type.loan_name
        )

    loan_display.short_description = 'Loan'

    def employee_name(self, obj):
        """Display employee name"""
        return f"{obj.loan.employee.employee_first_name} {obj.loan.employee.employee_last_name}"

    employee_name.short_description = 'Employee'

    def remaining_balance_after(self, obj):
        """Display loan remaining balance after this payment"""
        return obj.loan.remaining_balance

    remaining_balance_after.short_description = 'Remaining Balance'

    def loan_status_display(self, obj):
        """Display current loan status"""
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

    loan_status_display.short_description = 'Loan Status'

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'loan', 'loan__employee', 'loan__loan_type', 'pay_period'
        )

# Custom admin site configuration
class LoanAdminSite(admin.AdminSite):
    """Custom admin site for loan management"""
    site_header = 'Loan Management System'
    site_title = 'Loan Admin'
    index_title = 'Loan Management Dashboard'

    def index(self, request, extra_context=None):
        """Custom admin index with loan statistics"""
        extra_context = extra_context or {}

        # Get loan statistics
        total_loans = EmployeeLoan.objects.count()
        active_loans = EmployeeLoan.objects.filter(status='ACTIVE').count()
        pending_approvals = EmployeeLoan.objects.filter(status='PENDING').count()

        total_loan_amount = EmployeeLoan.objects.aggregate(
            total=Sum('loan_amount'))['total'] or 0
        total_outstanding = EmployeeLoan.objects.aggregate(
            total=Sum('remaining_balance'))['total'] or 0

        # Recent activities
        recent_loans = EmployeeLoan.objects.select_related(
            'employee', 'loan_type'
        ).order_by('-created_at')[:5]

        recent_repayments = LoanRepayment.objects.select_related(
            'loan', 'loan__employee'
        ).order_by('-repayment_date')[:5]

        extra_context.update({
            'loan_stats': {
                'total_loans': total_loans,
                'active_loans': active_loans,
                'pending_approvals': pending_approvals,
                'total_loan_amount': total_loan_amount,
                'total_outstanding': total_outstanding,
            },
            'recent_loans': recent_loans,
            'recent_repayments': recent_repayments,
        })

        return super().index(request, extra_context)


# Register models with custom admin site
bonus_admin_site = BonusAdminSite(name='bonus_admin')
bonus_admin_site.register(BonusType, BonusTypeAdmin)
bonus_admin_site.register(BonusRecord, BonusRecordAdmin)
loan_admin_site = LoanAdminSite(name='loan_admin')
