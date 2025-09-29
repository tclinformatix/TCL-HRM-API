from django.contrib import admin
from .models import *
from django.utils.html import format_html
from django.db import transaction
from django.contrib import messages
from rest_framework.response import Response
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from django.views import View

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
    list_display = [
        'id',
        'name',
        'company',
        'location_type',
        'location_code_display',
        'city',
        'country',
        'is_active_display',
        'employee_count',
        'opening_date',
        'created_at'
    ]
    
    list_filter = [
        'location_type',
        'is_active',
        'country',
        'opening_date',
        'created_at',
        ('company', admin.RelatedOnlyFieldListFilter),
    ]
    
    search_fields = [
        'name',
        'location_code',
        'city',
        'address_line1',
        'company__name',
        'email',
        'phone'
    ]
    
    readonly_fields = [
        'created_at',
        'updated_at',
        'full_address_display'
    ]
    
    fieldsets = (
        ('Basic Information', {
            'fields': (
                ('name', 'location_type'),
                ('company', 'location_id_prefix'),
                ('location_code'),
                'is_active',
                'opening_date'
            )
        }),
        ('Address Information', {
            'fields': (
                'address_line1',
                'address_line2',
                ('city', 'state_province'),
                ('postal_code', 'country'),
                'full_address_display'
            )
        }),
        ('Contact Information', {
            'fields': (
                ('phone', 'email'),
            )
        }),
        ('System Information', {
            'fields': (
                ('created_at', 'updated_at'),
            ),
            'classes': ('collapse',)
        })
    )
    
    list_per_page = 25
    ordering = ['company__name', 'name']
    date_hierarchy = 'created_at'
    
    actions = [
        'regenerate_location_codes',
        'activate_locations',
        'deactivate_locations',
        'export_location_data'
    ]
    
    # Custom display methods
    def location_code_display(self, obj):
        """Display location code with copy button"""
        if obj.location_code:
            return format_html(
                '<code style="background: #34ebae; padding: 2px 6px; border-radius: 3px; '
                'font-family: monospace; font-size: 12px;">{}</code>',
                obj.location_code
            )
        return format_html('<em style="color: #6c757d;">Not generated</em>')
    location_code_display.short_description = 'Location Code'
    location_code_display.admin_order_field = 'location_code'
    
    def is_active_display(self, obj):
        """Display active status with colored indicator"""
        if obj.is_active:
            return format_html(
                '<span style="color: #28a745; font-weight: bold;">● Active</span>'
            )
        return format_html(
            '<span style="color: #dc3545; font-weight: bold;">● Inactive</span>'
        )
    is_active_display.short_description = 'Status'
    is_active_display.admin_order_field = 'is_active'
    
    def employee_count(self, obj):
        """Display employee count if Employee model is related"""
        try:
            # Assuming you have an Employee model with a location field
            # Adjust this based on your actual Employee model structure
            count = obj.employees.count() if hasattr(obj, 'employees') else 0
            if count > 0:
                return format_html(
                    '<span style="color: #007bff; font-weight: bold;">{}</span>',
                    count
                )
            return format_html('<span style="color: #6c757d;">0</span>')
        except:
            return format_html('<span style="color: #6c757d;">N/A</span>')
    employee_count.short_description = 'Employees'
    
    def full_address_display(self, obj):
        """Display formatted full address"""
        address_parts = []
        if obj.address_line1:
            address_parts.append(obj.address_line1)
        if obj.address_line2:
            address_parts.append(obj.address_line2)
        if obj.city:
            address_parts.append(obj.city)
        if obj.state_province:
            address_parts.append(obj.state_province)
        if obj.postal_code:
            address_parts.append(obj.postal_code)
        if obj.country:
            address_parts.append(str(obj.country.name))
        
        if address_parts:
            return format_html('<div style="line-height: 1.4;">{}</div>', '<br>'.join(address_parts))
        return format_html('<em style="color: #6c757d;">No address specified</em>')
    full_address_display.short_description = 'Full Address'
    
    # Custom admin actions
    def regenerate_location_codes(self, request, queryset):
        """Regenerate location codes for selected locations"""
        success_count = 0
        error_count = 0
        errors = []
        
        with transaction.atomic():
            for location in queryset:
                try:
                    old_code = location.location_code
                    location.regenerate_location_code(force=True)
                    success_count += 1
                    self.message_user(
                        request,
                        f"Regenerated code for '{location.name}': {old_code} → {location.location_code}",
                        messages.SUCCESS
                    )
                except ValidationError as e:
                    error_count += 1
                    errors.append(f"{location.name}: {str(e)}")
        
        if success_count > 0:
            self.message_user(
                request,
                f"Successfully regenerated {success_count} location code(s).",
                messages.SUCCESS
            )
        
        if error_count > 0:
            for error in errors:
                self.message_user(request, f"Error: {error}", messages.ERROR)
    
    regenerate_location_codes.short_description = "Regenerate location codes for selected locations"
    
    def activate_locations(self, request, queryset):
        """Activate selected locations"""
        updated = queryset.update(is_active=True)
        self.message_user(
            request,
            f"Successfully activated {updated} location(s).",
            messages.SUCCESS
        )
    activate_locations.short_description = "Activate selected locations"
    
    def deactivate_locations(self, request, queryset):
        """Deactivate selected locations"""
        updated = queryset.update(is_active=False)
        self.message_user(
            request,
            f"Successfully deactivated {updated} location(s).",
            messages.WARNING
        )
    deactivate_locations.short_description = "Deactivate selected locations"
    
    def export_location_data(self, request, queryset):
        """Export location data as CSV"""
        import csv
        from django.http import HttpResponse
        
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="company_locations.csv"'
        
        writer = csv.writer(response)
        writer.writerow([
            'Location Code', 'Name', 'Company', 'Type', 'City', 'Country',
            'Address Line 1', 'Address Line 2', 'State/Province', 'Postal Code',
            'Phone', 'Email', 'Opening Date', 'Is Active', 'Created At'
        ])
        
        for location in queryset:
            writer.writerow([
                location.location_code,
                location.name,
                location.company.name,
                location.get_location_type_display(),
                location.city,
                location.country.name if location.country else '',
                location.address_line1,
                location.address_line2,
                location.state_province,
                location.postal_code,
                str(location.phone) if location.phone else '',
                location.email,
                location.opening_date.strftime('%Y-%m-%d') if location.opening_date else '',
                'Yes' if location.is_active else 'No',
                location.created_at.strftime('%Y-%m-%d %H:%M:%S')
            ])
        
        return response
    export_location_data.short_description = "Export selected locations as CSV"
    
    # Override methods
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        return super().get_queryset(request).select_related('company')
    
    def save_model(self, request, obj, form, change):
        """Custom save with user tracking and validation"""
        try:
            super().save_model(request, obj, form, change)
            if not change:  # New object
                self.message_user(
                    request,
                    f"Location '{obj.name}' created successfully with code: {obj.location_code}",
                    messages.SUCCESS
                )
        except ValidationError as e:
            self.message_user(
                request,
                f"Error saving location: {str(e)}",
                messages.ERROR
            )
            raise
    
    def delete_model(self, request, obj):
        """Custom delete with confirmation message"""
        location_name = obj.name
        location_code = obj.location_code
        super().delete_model(request, obj)
        self.message_user(
            request,
            f"Location '{location_name}' (Code: {location_code}) deleted successfully.",
            messages.WARNING
        )
    
    def get_readonly_fields(self, request, obj=None):
        """Dynamic readonly fields based on user permissions"""
        readonly = list(self.readonly_fields)
        
        return readonly
    
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Customize foreign key fields"""
        if db_field.name == "company":
            # Optionally filter companies based on user permissions
            # kwargs["queryset"] = Company.objects.filter(is_active=True)
            pass
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
    
    class Media:
        css = {
            'all': ()
        }
        js = ()


@admin.register(DepartmentType)
class DepartmentTypeAdmin(admin.ModelAdmin):
    list_display = ('company', 'department_type')
    search_fields = ('company__name', 'department_type')
    list_filter = ('department_type','created_at')

@admin.register(CompanyDepartment)
class CompanyDepartmentAdmin(admin.ModelAdmin):
    list_display=[
       'id','company','location','name','parent_department','department_id_prefix','department_code'
    ]
    list_filter=[
        'company','location','department_type'
    ]
    search_fields=[
        'company','location','department_type','department_code','name','parent_department'
    ]
    readonly_fields=[
        'created_at','updated_at'
    ]
    
    list_per_page=25
    date_hierarchy = 'created_at'
    actions=[
        'regenerate_department_codes',
        'export_department_data'
    ]
    
    def department_code_display(self,obj):
        if obj.department_code:
            return format_html(
                '<code style="background: #34ebae; padding: 2px 6px; border-radius: 3px; '
                'font-family: monospace; font-size: 12px;">{}</code>',
                obj.department_code
            )
        return format_html('<em style="color: #6c757d;">Not generated</em>')
    department_code_display.short_description = 'Department Code'
    department_code_display.admin_order_field = 'department_code'
    
    def regenerate_department_codes(self,request,queryset):
        """Regenerate Department Codes for selected departments"""
        success_count=0
        error_count=0
        errors=[]
        
        with transaction.atomic():
            for department in queryset:
                try:
                    old_code=department.department_code
                    department.regenerate_department_code(force=True)
                    success_count+=1
                    self.message_user(
                        request,
                        f"Regenerated code for '{department.name}': {old_code} → {department.department_code}",
                        messages.SUCCESS
                    )
                except ValidationError as e:
                    error_count += 1
                    errors.append(f"{department.name}: {str(e)}")
        
        if success_count>0:
            self.message_user(
                request,
                f"Successfully regenerated {success_count} department code(s).",
                messages.SUCCESS
            )
        if error_count > 0:
            for error in errors:
                self.message_user(request, f"Error: {error}", messages.ERROR)
    
    regenerate_department_codes.short_description = "Regenerate department codes for selected departments"
    
    def export_department_data(self,request,queryset):
        import csv
        from django.http import HttpResponse
        
        response=HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="company_departments.csv"'
        
        writer = csv.writer(response)
        writer.writerow([
            'Department Code', 'Name', 'Company', 'Company Location','Parent Department','Department ID Prefix','Created At'
        ])
        for department in queryset:
            writer.writerow([
                department.department_code,
                department.name,
                department.company.name,
                department.location.name,
                department.parent_department.name if department.parent_department else '',
                department.department_id_prefix,
                department.created_at.strftime('%Y-%m-%d %H:%M:%S')
            ])
        
        return response
    export_department_data.short_description="Export selected Departments as CSV"
    
    # Override methods
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        return super().get_queryset(request).select_related('company')
    
    def save_model(self, request, obj, form, change):
        """Custom save with user tracking and validation"""
        try:
            super().save_model(request, obj, form, change)
            if not change:  # New object
                self.message_user(
                    request,
                    f"Department '{obj.name}' created successfully with code: {obj.department_code}",
                    messages.SUCCESS
                )
        except ValidationError as e:
            self.message_user(
                request,
                f"Error saving department: {str(e)}",
                messages.ERROR
            )
            raise
    
    def delete_model(self, request, obj):
        """Custom delete with confirmation message"""
        department_name = obj.name
        department_code = obj.department_code
        super().delete_model(request, obj)
        self.message_user(
            request,
            f"Department '{department_name}' (Code: {department_code}) deleted successfully.",
            messages.WARNING
        )
    
    def get_readonly_fields(self, request, obj=None):
        """Dynamic readonly fields based on user permissions"""
        readonly = list(self.readonly_fields)
           
        return readonly
    
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Customize foreign key fields"""
        if db_field.name == "company":
            # Optionally filter companies based on user permissions
            # kwargs["queryset"] = Company.objects.filter(is_active=True)
            pass
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
    
    class Media:
        css = {
            'all': ()
        }
        js = ()
                
@admin.register(Designation)
class DesignationAdmin(admin.ModelAdmin):
    list_display = ['id','company', 'title', 'department', 'designation_code' ,'designation_weight','created_at','is_management','is_executive']
    search_fields = ['company__name', 'title', 'department__name','designation_code']
    list_filter = ['department__name', 'created_at','is_management','is_executive']
    readonly_fields=[
        'designation_code','created_at','updated_at'
    ]
    list_per_page=25
    date_hierarchy='created_at'
    actions=[
        'regenerate_designation_codes',
        'export_designation_data',
    ]
    
    def designation_code_display(self,obj):
        if obj.designation_code:
            return format_html(
                '<code style="background: #34ebae; padding: 2px 6px; border-radius: 3px; '
                'font-family: monospace; font-size: 12px;">{}</code>',
                obj.designation_code
            )
        return format_html('<em style="color: #6c757d;">Not generated</em>')
    designation_code_display.short_description = 'Designation Code'
    designation_code_display.admin_order_field = 'designation_code' 
    
    def regenerate_designation_codes(self,request,queryset):
        """Regenerate Designation Codes for selected departments"""
        success_count=0
        error_count=0
        errors=[]
        
        with transaction.atomic():
            for designation in queryset:
                try:
                    old_code=designation.designation_code
                    designation.regenerate_designation_code(force=True)
                    success_count+=1
                    self.message_user(
                        request,
                        f"Regenerated code for '{designation.title}': {old_code} → {designation.designation_code}",
                        messages.SUCCESS
                    )
                except ValidationError as e:
                    error_count += 1
                    errors.append(f"{designation.title}: {str(e)}")
        
        if success_count>0:
            self.message_user(
                request,
                f"Successfully regenerated {success_count} designation code(s).",
                messages.SUCCESS
            )
        if error_count > 0:
            for error in errors:
                self.message_user(request, f"Error: {error}", messages.ERROR)
    
    regenerate_designation_codes.short_description = "Regenerate Designation codes for selected designation"
    
    def export_designation_data(self,request,queryset):
        import csv
        from django.http import HttpResponse
        
        response=HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="company_designations.csv"'
        
        writer = csv.writer(response)
        writer.writerow([
            'Designation Code', 'Designation Title', 'Company', 'Department','Designation Weight','Is Management','Is Executive' ,'Created At'
        ])
        for designation in queryset:
            writer.writerow([
                designation.designation_code,
                designation.title,
                designation.company.name,
                designation.department.name,
                designation.designation_weight,
                designation.is_management,
                designation.is_executive,
                designation.created_at.strftime('%Y-%m-%d %H:%M:%S')
            ])
        
        return response
    export_designation_data.short_description="Export selected Designations as CSV"
    
    # Override methods
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        return super().get_queryset(request).select_related('company')
    
    def save_model(self, request, obj, form, change):
        """Custom save with user tracking and validation"""
        try:
            super().save_model(request, obj, form, change)
            if not change:  # New object
                self.message_user(
                    request,
                    f"Designation '{obj.title}' created successfully with code: {obj.designation_code}",
                    messages.SUCCESS
                )
        except ValidationError as e:
            self.message_user(
                request,
                f"Error saving designation: {str(e)}",
                messages.ERROR
            )
            raise
    
    def delete_model(self, request, obj):
        """Custom delete with confirmation message"""
        designation_title = obj.title
        designation_code = obj.designation_code
        super().delete_model(request, obj)
        self.message_user(
            request,
            f"Designation '{designation_title}' (Code: {designation_code}) deleted successfully.",
            messages.WARNING
        )
    
    def get_readonly_fields(self, request, obj=None):
        """Dynamic readonly fields based on user permissions"""
        readonly = list(self.readonly_fields)
           
        return readonly
    
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Customize foreign key fields"""
        if db_field.name == "company":
            # Optionally filter companies based on user permissions
            # kwargs["queryset"] = Company.objects.filter(is_active=True)
            pass
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
    
    class Media:
        css = {
            'all': ()
        }
        js = ()
    

@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'location', 'date_display', 'recurring_type', 'non_working_days_display')
    list_filter = ('company', 'is_recurring_weekly', 'is_recurring_monthly', 'is_recurring_yearly')
    search_fields = ('name', 'company__name')
    
    def date_display(self, obj):
        if obj.is_recurring_weekly:
            return "Weekly"
        elif obj.date:
            if obj.end_date:
                return f"{obj.date} to {obj.end_date}"
            return str(obj.date)
        return "No date"
    date_display.short_description = "Date"
    
    def recurring_type(self, obj):
        if obj.is_recurring_weekly:
            return f"Weekly (every {obj.recurring_weekly} week(s))"
        elif obj.is_recurring_monthly:
            return f"Monthly (every {obj.recurring_monthly} month(s))"
        elif obj.is_recurring_yearly:
            return f"Yearly (every {obj.recurring_yearly} year(s))"
        return "Not recurring"
    recurring_type.short_description = "Recurring Pattern"
    
    def non_working_days_display(self, obj):
        if obj.is_recurring_weekly and obj.non_working_days:
            days_list = [d.strip().capitalize() for d in obj.non_working_days.split(',')]
            return ", ".join(days_list)
        return "-"
    non_working_days_display.short_description = "Non-Working Days"

@admin.register(EmployeeIDCreationSettings)
class EmployeeIDCreationSettingsAdmin(admin.ModelAdmin):
    list_display = ('company', 'use_company_prefix','use_location_prefix','use_department_prefix', 'id_length','is_active')
    search_fields = ('company__name',)
    list_filter = ('company__name', 'created_at')

