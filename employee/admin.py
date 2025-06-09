from django.contrib import admin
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
        'employee_status',
    )
    search_fields=(
        'employee_id',
        'employee_first_name',
        'employee_last_name',
        'employee_company__name',          # Fixed: specify the field to search in Company model
        'employee_working_location__name', # Fixed: specify the field to search in CompanyLocation model
        'employee_department__name',       # Fixed: specify the field to search in CompanyDepartment model
        'employee_designation__title',     # Fixed: specify the field to search in CompanyDesignation model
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
    )
    search_fields=(
        'employee_id',
        'employee_fathers_name',
        'employee_mothers_name',
        'employee_spouse_name',
        'employee_blood_group',
        'employee_date_of_birth',
        'employee_marital_status',
    )
    list_filter=(
        'employee_blood_group',
        'employee_marital_status',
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
        'employee_id',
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
        'employee_id',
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

@admin.register(EmployeeWorkExperience)
class EmployeeWorkExperienceAdmin(admin.ModelAdmin):
    list_display=(
        'employee_id',
        
        'employee_previous_organization_designation',
        'employee_previous_organization_leaving_date',
    )
    search_fields=(
        'employee_id',
        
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
        'employee_id',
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
        'employee_id',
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
        'employee_id',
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