from django.contrib import admin
from django.db.models import Count
from .models import *
# Register your models here.

@admin.register(EmployeeBasicInformation)
class EmployeeBasicInformationAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        'employee_first_name',
        'employee_last_name',
        'employee_company',
        'employee_working_location',
        'employee_department',
        'employee_designation',
        'employee_joining_date',
        'employee_resigned_date',
        'employee_retired_date',
        'employee_inactive_date',
        'employee_termination_date',
        'employee_status',
        'employee_photo'
    )
    search_fields=(
        'employee_id',
        'employee_first_name',
        'employee_last_name',
        'employee_company__name',          
        'employee_working_location__name',
        'employee_department__name',       
        'employee_designation__title',
        )
    list_filter=(
        'employee_status',
        'employee_company',
        'employee_working_location',
        'employee_department',
        'employee_designation',
        )
    ordering=('employee_id',)
    list_per_page=20
    list_display_links=('employee_id',)
    list_editable=(
        'employee_company',
        'employee_working_location',
        'employee_department',
        'employee_designation',
        'employee_status',
    )

@admin.register(EmployeePersonalInformation)
class EmployeePersonalInformationAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        'employee_fathers_name',
        'employee_mothers_name',
        'employee_spouse_name',
        'employee_blood_group',
        'employee_date_of_birth',
        'employee_marital_status',
        'employee_religion'
    )
    search_fields=(
        'employee_id__employee_id',
        'employee_fathers_name',
        'employee_mothers_name',
        'employee_spouse_name',
        'employee_blood_group',
        'employee_date_of_birth',
        'employee_marital_status',
        'employee_religion'
    )
    list_filter=(
        'employee_blood_group',
        'employee_marital_status',
        'employee_religion'
    )
    ordering=('employee_id',)
    list_per_page=20
    list_display_links=('employee_id',)
    list_editable=(
        'employee_date_of_birth',
        'employee_marital_status',
    )

@admin.register(EmployeeContactInformation)
class EmployeeContactInformationAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        'employee_personal_contact_no',
        'employee_alternative_contact_no',
        'employee_office_contact_no',
        'employee_personal_email',
        'employee_office_email',
        'employee_permanent_address',
        'employee_present_address',
    )
    search_fields=(
        'employee_id__employee_id',
        'employee_personal_email',
        'employee_office_email',
        'employee_personal_contact_no',
        'employee_office_contact_no',
    )
    list_filter=(
        'employee_id',
    )
    ordering=('employee_id',)
    list_per_page=20
    list_display_links=('employee_id',)
    list_editable=(
        'employee_personal_email',
        'employee_office_email',
        'employee_personal_contact_no',
        'employee_office_contact_no',
    )
    list_editable=(
        'employee_personal_email',
        'employee_office_email',
        'employee_personal_contact_no',
        'employee_office_contact_no',
    )

@admin.register(EmployeeEducationalInformation)
class EmployeeEducationalInformationAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        'employee_highest_achieved_degree',
    )
    search_fields=(
        'employee_id__employee_id',
        'employee_highest_achieved_degree',
    )
    list_filter=(
        'employee_highest_achieved_degree',)
    ordering=('employee_id',)
    list_per_page=20
    list_display_links=('employee_id',)
    list_editable=(
        'employee_highest_achieved_degree',
    )

@admin.register(EmployeeEmergencyContactInformation)
class EmployeeEmergencyContactInformationAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        'employee_emergency_contact_name',
        'employee_emergency_contact_relationship',
        'employee_emergency_contact_no',
        'employee_emergency_contact_address',
    )
    search_fields=(
        'employee_id__employee_id',
        'employee_emergency_contact_name',
        'employee_emergency_contact_relationship',
        'employee_emergency_contact_no',
    )
    list_filter=(
        'employee_emergency_contact_relationship',
    )
    ordering=('employee_id',)
    list_per_page=20
    list_display_links=('employee_id',)
    list_editable=(
        'employee_emergency_contact_name',
        'employee_emergency_contact_relationship',
        'employee_emergency_contact_no',
        'employee_emergency_contact_address',
    )

@admin.register(EmployeeWorkExperience)
class EmployeeWorkExperienceAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        
        'employee_previous_organization_designation',
        'employee_previous_organization_leaving_date',
    )
    search_fields=(
        'employee_id__employee_id',
        'employee_previous_organization_designation',
        'employee_previous_organization_leaving_date',
    )
    list_filter=(
        'employee_previous_organization_designation',
    )
    ordering=('employee_id',)
#     list_per_page=20

@admin.register(EmployeeNationalityInformation)
class EmployeeNationalityInformationAdmin(admin.ModelAdmin):
    list_display = (
        'employee_id',
        'employee_nationality',
        )
    search_fields = (
        'employee_id__employee_id',
        'employee_nationality',
        'employee_national_id',
    )
    list_filter = (
        'employee_nationality',
    )
    ordering = ('employee_id',)
    list_per_page = 20

@admin.register(EmployeeMedicalHistory)
class EmployeeMedicalHistoryAdmin(admin.ModelAdmin):
    list_display = (
        'employee_id',
        'asthma_history',
        'diabetes_history',
        'heart_disease_history',
        'epilepsy_history',
        'kidney_disease_history',
        'blood_pressure_history',
        'allergy_history',
    )
    list_filter = (
        'employee_id__employee_id',
        'asthma_history',
        'diabetes_history',
        'heart_disease_history',
        'epilepsy_history',
        'kidney_disease_history',
        'blood_pressure_history',
        'allergy_history',
    )
    ordering = ('employee_id',)

@admin.register(EmployeePoliceCaseInformation)
class EmployeePoliceCaseInformationAdmin(admin.ModelAdmin):
    list_display = (
        'employee_id',
        'police_case_history',
        )
    search_fields = (
        'employee_id__employee_id',
        'police_case_history',
        )
    list_filter = (
        'police_case_history',
        )
    ordering = ('employee_id',)
    list_per_page = 20
    list_display_links = ('employee_id',)
    list_editable = (
        'police_case_history',
        )

@admin.register(EmployeeBankInformation)
class EmployeeBankInformationAdmin(admin.ModelAdmin):
    list_display = (
        'employee_id',
        'bank_name',
        'account_number',
        'account_type',
        'branch_name',
    )
    search_fields = (
        'employee_id__employee_id',
        'bank_name',
        'branch_name',
        'account_number',
        'account_type',
    )
    list_filter = (
        'bank_name',
        'branch_name',
        'account_type',
    )
    ordering = ('employee_id',)
    list_per_page = 20
    list_display_links = ('employee_id',)
    list_editable = (
        'bank_name',
        'account_number',
        'account_type',
    )


@admin.register(EmployeeWorkSchedule)
class EmployeeWorkScheduleAdmin(admin.ModelAdmin):
    list_display = [
        'employee',
        'workshift',
        'effective_from',
        'effective_to',
        'is_current',
        'created_at'
    ]
    search_fields = (
        'employee_id__employee_id',
    )


@admin.register(EmployeeAdditionalDocuments)
class EmployeeAdditionalDocumentsAdmin(admin.ModelAdmin):
    list_display = ('employee_id', 'get_employee_name', 'document')
    search_fields = ('employee_id__employee_id', 'employee_id__first_name', 'employee_id__last_name')

    def get_employee_name(self, obj):
        return obj.employee_id.employee_full_name()
    get_employee_name.short_description = 'Employee Name'

@admin.register(CompanyResignationPolicySettings)
class CompanyResignationPolicySettingsAdmin(admin.ModelAdmin):
    list_display = ('id', 'notice_period_name', 'notice_period_days', 'company', 'resignation_count', 'created_at')
    list_filter = ('company', 'created_at')
    search_fields = ('notice_period_name', 'description', 'company__name')
    readonly_fields = ('created_at', 'updated_at')
    autocomplete_fields = ('company',)

    fieldsets = (
        ('Policy', {
            'fields': ('company', 'notice_period_name', 'notice_period_days', 'description')
        }),
        ('System Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('company').annotate(
            _resignation_count=Count('employee_resignation')
        )

    def resignation_count(self, obj):
        return obj._resignation_count
    resignation_count.short_description = 'Resignations'
    resignation_count.admin_order_field = '_resignation_count'


@admin.register(EmployeeResignation)
class EmployeeResignationAdmin(admin.ModelAdmin):
    list_display = (
        'employee', 'resignation_reason', 'status',
        'submission_date', 'last_working_day', 'notice_period_type'
    )
    list_filter = (
        'status', 'resignation_reason', 'created_by_hr', 'notice_period_type__company',
        'submission_date', 'created_at'
    )
    search_fields = ('employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name')
    # The model copies the standard days from the policy and computes the last working day on save.
    readonly_fields = ('standard_notice_period_days', 'last_working_day', 'created_at', 'updated_at')
    autocomplete_fields = ('notice_period_type',)
    
    fieldsets = (
        ('Employee Information', {
            'fields': ('employee',)
        }),
        ('Resignation Details', {
            'fields': ('resignation_reason', 'reason_details', 'status', 'submission_date', 'created_by_hr')
        }),
        ('Notice Period', {
            'fields': (
                'notice_period_type', 'standard_notice_period_days', 
                'actual_notice_period_days', 'notice_period_start_date', 
                'last_working_day', 'payment_in_lieu_amount'
            )
        }),
        ('Documents & Comments', {
            'fields': ('resignation_letter', 'employee_comments')
        }),
        ('System Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )
    
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('employee', 'notice_period_type__company')


@admin.register(CompanyTerminationPolicySettings)
class CompanyTerminationPolicySettingsAdmin(admin.ModelAdmin):
    list_display = ('id', 'notice_period_name', 'notice_period_days', 'company', 'termination_count', 'created_at')
    list_filter = ('company', 'created_at')
    search_fields = ('notice_period_name', 'description', 'company__name')
    readonly_fields = ('created_at', 'updated_at')
    autocomplete_fields = ('company',)

    fieldsets = (
        ('Policy', {
            'fields': ('company', 'notice_period_name', 'notice_period_days', 'description')
        }),
        ('System Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('company').annotate(
            _termination_count=Count('company_termination')
        )

    def termination_count(self, obj):
        return obj._termination_count
    termination_count.short_description = 'Terminations'
    termination_count.admin_order_field = '_termination_count'


@admin.register(CompanyTermination)
class CompanyTerminationAdmin(admin.ModelAdmin):
    list_display = (
        'id','employee', 'termination_type', 'termination_reason', 
        'status', 'initiated_by', 'initiation_date', 'effective_date'
    )
    list_filter = (
        'status', 'termination_type', 'termination_reason', 
        'initiated_by', 'notice_period_type__company', 'employee_agreement',
        'initiation_date', 'created_at'
    )
    search_fields = ('employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name')
    # The model copies the standard days from the policy and computes the dates on save.
    readonly_fields = ('standard_notice_period_days', 'last_working_day', 'effective_date', 'created_at', 'updated_at')
    autocomplete_fields = ('notice_period_type',)
    
    fieldsets = (
        ('Employee Information', {
            'fields': ('employee',)
        }),
        ('Termination Details', {
            'fields': (
                'termination_type', 'termination_reason', 'reason_details',
                'initiated_by', 'initiated_by_user', 'status', 'initiation_date'
            )
        }),
        ('Notice Period', {
            'fields': (
                'notice_period_type', 'standard_notice_period_days',
                'actual_notice_period_days', 'notice_period_start_date',
                'last_working_day', 'effective_date', 'payment_in_lieu_amount'
            )
        }),
        ('Mutual Agreement Details', {
            'fields': (
                'settlement_amount', 'employee_agreement', 
                'employee_agreement_date', 'employee_comments'
            ),
            'classes': ('collapse',)
        }),
        ('Documents', {
            'fields': ('termination_letter', 'supporting_documents'),
            'classes': ('collapse',)
        }),
        ('System Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        })
    )
    
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('employee', 'initiated_by_user', 'notice_period_type__company')


@admin.register(EmployeeReportingHierarchy)
class EmployeeReportingHierarchyAdmin(admin.ModelAdmin):
    list_display = ('employee', 'manager', 'hierarchy_level', 'is_primary', 'is_active', 'company')
    list_filter = ('hierarchy_level', 'is_active', 'is_primary', 'company')
    search_fields = ('employee__employee_id', 'employee__employee_first_name', 'manager__employee_id', 'manager__employee_first_name')
    ordering = ('hierarchy_level', 'employee__employee_id')
    list_select_related = ('employee', 'manager', 'company')
    autocomplete_fields = ('employee', 'manager')
    readonly_fields = ('created_at', 'updated_at')

    fieldsets = (
        (None, {
            'fields': ('employee', 'manager', 'hierarchy_level', 'is_primary', 'is_active')
        }),
        ('Scope and validity', {
            'fields': ('company', 'effective_from', 'effective_to'),
            'description': (
                'Company is derived from the employee on save. Deactivating a line '
                'here bypasses the API, which also clears is_primary and stamps '
                'effective_to -- prefer the application for anything routine.'
            ),
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('employee', 'manager')

@admin.register(EmployeeInvestments)
class EmployeeInvestmentsAdmin(admin.ModelAdmin):
    list_display = ('id','employee', 'fiscal_year', 'investment_type', 'investment_amount', 'investment_date','declaration_status', 'created_by_hr', 'declaration_date')
    list_filter = ('declaration_status', 'investment_type', 'created_by_hr', 'employee__employee_company', 'fiscal_year', 'investment_date')
    search_fields = ('employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name', 'investment_type')
    ordering = ('-declaration_date', '-id')
    readonly_fields = ('declaration_date',)
    list_select_related = ('employee',)

    fieldsets = (
        ('Employee Information', {
            'fields': ('employee',)
        }),
        ('Investment Details', {
            'fields': (
                'fiscal_year', 'investment_type', 'investment_amount', 'investment_description',
                'investment_date', 'maturity_date', 'investment_document',
            )
        }),
        ('Declaration', {
            'fields': ('declaration_status', 'declaration_date', 'created_by_hr')
        }),
    )

@admin.register(EmployeeWorkingLocationTransferRequest)
class EmployeeWorkingLocationTransferRequestAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'employee',
        'current_location',
        'transferred_location',
        'transfer_date',
        'status',
        'initiated_by',
        'transfer_applied',
    )

    list_filter = (
        'status',
        'current_location',
        'transferred_location',
        'transfer_applied',
    )

    search_fields = (
        'employee__employee_id',
        'employee__employee_first_name',
        'employee__employee_last_name',
    )

@admin.register(EmployeeSkillCatalogue)
class EmployeeSkillCatalogueAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'category', 'company', 'is_active')
    list_filter = ('is_active', 'category')
    search_fields = ('name', 'code')
    raw_id_fields = ('company',)


@admin.register(EmployeeSkill)
class EmployeeSkillAdmin(admin.ModelAdmin):
    list_display = ('employee', 'skill', 'proficiency', 'proficiency_score', 'certified')
    list_filter = ('proficiency', 'certified')
    search_fields = ('employee__employee_id', 'skill__name')
    raw_id_fields = ('employee', 'skill')
