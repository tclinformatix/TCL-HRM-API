from django.contrib import admin
from .models import *

# Register your models here.
@admin.register(Industry)
class IndustryAdmin(admin.ModelAdmin):
    list_display = ('id','name', 'industry_type')
    search_fields = ('name', 'industry_type')
    list_filter = ('industry_type',)

@admin.register(CompanyGroup)
class CompanyGroupAdmin(admin.ModelAdmin):
    list_display = ('name', 'headquarters_country', 'headquarters_city', 'created_at')
    search_fields = ('name', 'headquarters_country', 'headquarters_city')
    list_filter = ('headquarters_city', 'created_at','headquarters_country')

@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('pk','name', 'company_type', 'company_group', 'city','status', 'created_at')
    search_fields = ('name', 'industries__name', 'company_group__name', 'city')
    list_filter = ('industries', 'company_group', 'city', 'created_at')

@admin.register(CompanyRelationship)
class CompanyRelationshipAdmin(admin.ModelAdmin):
    list_display = ('relationship_type','from_company', 'to_company', 'created_at')
    search_fields = ('from_company__name', 'to_company__name', 'relationship_type')
    list_filter = ('relationship_type','from_company__name','created_at')
    
@admin.register(CompanyDocument)
class CompanyDocumentAdmin(admin.ModelAdmin):
    list_display = ('company', 'document_type', 'created_at')
    search_fields = ('company__name', 'document_type')
    list_filter = ('document_type', 'created_at')

@admin.register(ExternalContact)
class ExternalContactAdmin(admin.ModelAdmin):
    list_display = ('company', 'name', 'contact_type','email','phone','created_at')
    search_fields = ('company__name', 'name', 'contact_type')
    list_filter = ('company__name','contact_type', 'created_at')

@admin.register(CompanyLocation)
class CompanyLocationAdmin(admin.ModelAdmin):
    list_display = ('pk','company','name', 'location_type', 'city', 'state_province', 'country', 'postal_code', 'created_at')
    search_fields = ('company__name', 'location_type', 'city', 'state_province', 'country')
    list_filter = ('location_type', 'city', 'state_province', 'country', 'created_at')

@admin.register(DepartmentType)
class DepartmentTypeAdmin(admin.ModelAdmin):
    list_display = ('company', 'department_type')
    search_fields = ('company__name', 'department_type')
    list_filter = ('department_type','created_at')

@admin.register(CompanyDepartment)
class CompanyDepartmentAdmin(admin.ModelAdmin):
    list_display = ('company', 'name','created_at')
    search_fields = ('company__name', 'name', 'department_type')
    list_filter = ('department_type', 'created_at')

@admin.register(Designation)
class DesignationAdmin(admin.ModelAdmin):
    list_display = ('company', 'title', 'department', 'created_at','designation_weight','is_management','is_executive')
    search_fields = ('company__name', 'name', 'department__name')
    list_filter = ('department__name', 'created_at','is_management','is_executive')

@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    pass

@admin.register(EmployeeIDCreationSettings)
class EmployeeIDCreationSettingsAdmin(admin.ModelAdmin):
    list_display = ('company__name', 'use_company_prefix','use_location_prefix','use_department_prefix', 'id_length', 'last_generated_number', 'is_active')
    search_fields = ('company__name',)
    list_filter = ('company__name', 'created_at')

@admin.register(EmployeeIDHistory)
class EmployeeIDHistoryAdmin(admin.ModelAdmin):
    list_display = ('settings', 'employee_id', 'sequence_number', 'location', 'department')
    search_fields = ('settings__company__name', 'employee_id', 'location__name', 'department__name')
    list_filter = ('settings__company__name', 'location__name', 'department__name', 'created_at')