from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.db import models
from django.forms import CheckboxSelectMultiple
from .models import (
    Feature, Action, Permission, Role, 
    RolePermission, UserRole, UserPermission, RoleExtentededPermission,
    UserExtentededPermission
)
from django import forms

class PermissionAdminForm(forms.ModelForm):
    class Meta:
        model = Permission
        fields = '__all__'

    def clean_actions(self):
        actions = self.cleaned_data.get('actions')
        if actions and actions.count() > 1:
            raise forms.ValidationError("Only one action can be selected.")
        return actions

    def clean_company(self):
        companies = self.cleaned_data.get('company')
        if companies and companies.count() > 1:
            raise forms.ValidationError("Only one company can be selected.")
        return companies

@admin.register(Feature)
class FeatureAdmin(admin.ModelAdmin):
    list_display = ['pk', 'name', 'parent_feature', 'get_children_count', 'is_active', 'created_at']
    list_filter = ['is_active', 'parent_feature', 'created_at']
    search_fields = ['name', 'description']
    ordering = ['name']
    list_editable = ['is_active']
    autocomplete_fields = ['parent_feature']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'description')
        }),
        ('Hierarchy', {
            'fields': ('parent_feature',),
            'description': 'Select parent feature for hierarchical organization. When users get permissions on child features, they automatically get view access to parent features.'
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_children_count(self, obj):
        count = Feature.objects.filter(parent_feature=obj).count()
        if count > 0:
            url = reverse('admin:manage_permissions_feature_changelist')
            return format_html(
                '<a href="{}?parent_feature__id__exact={}">{} children</a>',
                url, obj.id, count
            )
        return "0"
    get_children_count.short_description = 'Child Features'
    
    def get_permissions_count(self, obj):
        count = obj.permissions.count()
        if count > 0:
            url = reverse('admin:manage_permissions_permission_changelist')
            return format_html(
                '<a href="{}?feature__id__exact={}">{} permissions</a>',
                url, obj.id, count
            )
        return "0"
    get_permissions_count.short_description = 'Permissions'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('parent_feature')

@admin.register(Action)
class ActionAdmin(admin.ModelAdmin):
    list_display = ['name', 'get_display_name', 'get_permissions_count', 'is_active', 'created_at']
    list_filter = ['is_active', 'name', 'created_at']
    search_fields = ['name']
    ordering = ['name']
    list_editable = ['is_active']
    
    def get_display_name(self, obj):
        return obj.get_name_display()
    get_display_name.short_description = 'Display Name'
    
    def get_permissions_count(self, obj):
        count = obj.permissions.count()
        if count > 0:
            url = reverse('admin:manage_permissions_permission_changelist')
            return format_html(
                '<a href="{}?actions__id__exact={}">{} permissions</a>',
                url, obj.id, count
            )
        return "0"
    get_permissions_count.short_description = 'Used in Permissions'

@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    form = PermissionAdminForm
    
    list_display = ['pk', 'get_permission_name', 'feature', 'get_actions_display', 'get_companies_display', 'get_auto_generated_status', 'is_active', 'created_at']
    list_filter = ['is_active', 'feature', 'actions', 'company', 'created_at']
    search_fields = ['permission_name', 'feature__name', 'description', 'company__name']
    autocomplete_fields = ['feature']
    filter_horizontal = ['actions', 'company']
    ordering = ['feature__name', 'permission_name']
    list_editable = ['is_active']
    fieldsets = (
        ('Permission Definition', {
            'fields': ('feature', 'actions'),
            'description': 'Define what feature and actions this permission covers.'
        }),
        ('Company Scope', {
            'fields': ('company',),
            'description': 'Select which companies this permission applies to. Leave empty for global permissions.'
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_permission_name(self, obj):
        name = obj.permission_name or f"Permission {obj.pk}"
        if obj.permission_name and obj.permission_name.startswith('[Auto]'):
            return format_html('<span style="color: #888; font-style: italic;">{}</span>', name)
        return name
    get_permission_name.short_description = 'Permission Name'
    
    def get_actions_display(self, obj):
        try:
            actions = obj.actions.all()[:3]  # Show first 3 actions
            action_names = [action.get_name_display() for action in actions]
            if obj.actions.count() > 3:
                action_names.append(f"... (+{obj.actions.count() - 3} more)")
            return ", ".join(action_names) if action_names else "No actions"
        except:
            return "Error loading actions"
    get_actions_display.short_description = 'Actions'
    
    def get_companies_display(self, obj):
        try:
            companies = obj.company.all()[:2]  # Show first 2 companies
            company_names = [company.name for company in companies]
            if obj.company.count() > 2:
                company_names.append(f"... (+{obj.company.count() - 2} more)")
            return ", ".join(company_names) if company_names else "Global"
        except:
            return "Error loading companies"
    get_companies_display.short_description = 'Companies'
    
    def get_auto_generated_status(self, obj):
        if obj.permission_name and obj.permission_name.startswith('[Auto]'):
            return format_html('<span style="color: #ff9800;">Auto-Generated</span>')
        return format_html('<span style="color: #4caf50;">Manual</span>')
    get_auto_generated_status.short_description = 'Type'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('feature').prefetch_related('actions', 'company')

@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ['pk', 'name', 'get_permissions_count', 'get_users_count', 'is_active', 'is_system_role', 'created_at']
    list_filter = ['is_active', 'is_system_role', 'created_at']
    search_fields = ['name', 'description']
    ordering = ['name']
    list_editable = ['is_active']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'description')
        }),
        ('Settings', {
            'fields': ('is_active', 'is_system_role'),
            'description': 'System roles cannot be deleted and have special protection.'
        }),
    )
    
    def get_permissions_count(self, obj):
        try:
            # Count permissions through RolePermission
            total_permissions = 0
            auto_generated = 0
            for role_perm in obj.role_permissions.all():
                total_permissions += role_perm.permission.count()
                auto_generated += role_perm.permission.filter(permission_name__startswith='[Auto]').count()
            
            if total_permissions > 0:
                url = reverse('admin:manage_permissions_rolepermission_changelist')
                display_text = f"{total_permissions} permissions"
                if auto_generated > 0:
                    display_text += f" ({auto_generated} auto)"
                return format_html(
                    '<a href="{}?role__id__exact={}">{}</a>',
                    url, obj.id, display_text
                )
            return "0"
        except:
            return "Error"
    get_permissions_count.short_description = 'Total Permissions'
    
    def get_users_count(self, obj):
        try:
            # Count users through UserRole - need to be careful with ManyToMany
            count = UserRole.objects.filter(role=obj, is_active=True).count()
            
            if count > 0:
                url = reverse('admin:manage_permissions_userrole_changelist')
                return format_html(
                    '<a href="{}?role__id__exact={}">{} users</a>',
                    url, obj.id, count
                )
            return "0"
        except:
            return "Error"
    get_users_count.short_description = 'Active Users'
    
    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('role_permissions', 'user_roles')
    
    def delete_model(self, request, obj):
        if obj.is_system_role:
            self.message_user(request, f"Cannot delete system role: {obj.name}", level='ERROR')
            return
        super().delete_model(request, obj)

@admin.register(RolePermission)
class RolePermissionAdmin(admin.ModelAdmin):
    list_display = ['pk', 'role', 'get_permissions_summary', 'get_auto_generated_count', 'granted_by', 'created_at']
    list_filter = ['role', 'created_at', 'granted_by']
    search_fields = ['role__name', 'permission__permission_name', 'permission__feature__name']
    autocomplete_fields = ['role', 'granted_by']
    filter_horizontal = ['permission']
    ordering = ['role__name']
    readonly_fields = ['granted_by', 'created_at', 'updated_at']
    
    fieldsets = (
        ('Role Assignment', {
            'fields': ('role',)
        }),
        ('Permissions', {
            'fields': ('permission',),
            'description': 'When assigning permissions to child features, parent view permissions will be automatically created.'
        }),
        ('Audit Information', {
            'fields': ('granted_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def get_permissions_summary(self, obj):
        try:
            total_count = obj.permission.count()
            manual_count = obj.permission.exclude(permission_name__startswith='[Auto]').count()
            auto_count = obj.permission.filter(permission_name__startswith='[Auto]').count()
            
            summary = f"{total_count} total"
            if auto_count > 0:
                summary += f" ({manual_count} manual, {auto_count} auto)"
            
            return summary
        except:
            return "Error"
    get_permissions_summary.short_description = 'Permissions Summary'
    
    def get_auto_generated_count(self, obj):
        try:
            auto_count = obj.permission.filter(permission_name__startswith='[Auto]').count()
            if auto_count > 0:
                return format_html('<span style="color: #ff9800;">{} auto-generated</span>', auto_count)
            return "0"
        except:
            return "Error"
    get_auto_generated_count.short_description = 'Auto-Generated'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('role', 'granted_by').prefetch_related('permission')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set granted_by for new objects
            obj.granted_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ['pk', 'user', 'get_roles_summary', 'is_active', 'effective_from', 'effective_to', 'assigned_by']
    list_filter = ['is_active', 'effective_from', 'assigned_by']
    search_fields = ['user__username', 'user__email', 'role__name']
    autocomplete_fields = ['user', 'assigned_by']
    filter_horizontal = ['role']
    ordering = ['user__username']
    readonly_fields = ['assigned_by', 'created_at', 'updated_at']
    list_editable = ['is_active']
    
    fieldsets = (
        ('User Assignment', {
            'fields': ('user',)
        }),
        ('Roles', {
            'fields': ('role',),
            'description': 'Assigning roles will automatically create parent view permissions for any child feature permissions.'
        }),
        ('Effective Period', {
            'fields': ('effective_to',)
        }),
        ('Status & Tracking', {
            'fields': ('is_active', 'assigned_by'),
            'classes': ('collapse',)
        }),
        ('Audit Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def get_roles_summary(self, obj):
        try:
            count = obj.role.count()
            roles_list = ", ".join([role.name for role in obj.role.all()[:2]])
            if obj.role.count() > 2:
                roles_list += f" ... (+{obj.role.count() - 2} more)"
            return f"{count} roles: {roles_list}" if roles_list else f"{count} roles"
        except:
            return "Error loading roles"
    get_roles_summary.short_description = 'Assigned Roles'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user', 'assigned_by').prefetch_related('role')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set assigned_by for new objects
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(UserPermission)
class UserPermissionAdmin(admin.ModelAdmin):
    list_display = ['pk', 'user', 'get_permissions_summary', 'permission_type', 'get_auto_generated_count', 'is_active', 'effective_from', 'effective_to', 'assigned_by']
    list_filter = ['permission_type', 'is_active', 'effective_from', 'assigned_by']
    search_fields = ['user__username', 'user__email', 'reason', 'permission__permission_name', 'permission__feature__name']
    autocomplete_fields = ['user', 'assigned_by']
    filter_horizontal = ['permission']
    ordering = ['user__username']
    readonly_fields = ['assigned_by','effective_from', 'effective_to', 'created_at', 'updated_at']
    list_editable = ['is_active']
    
    fieldsets = (
        ('User Assignment', {
            'fields': ('user', 'permission_type')
        }),
        ('Permissions', {
            'fields': ('permission',),
            'description': 'Direct permission assignments. Assigning permissions to child features will automatically create parent view permissions.'
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Justification', {
            'fields': ('reason',)
        }),
        ('Status & Tracking', {
            'fields': ('is_active', 'assigned_by'),
            'classes': ('collapse',)
        }),
        ('Audit Information', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def get_permissions_summary(self, obj):
        try:
            total_count = obj.permission.count()
            manual_count = obj.permission.exclude(permission_name__startswith='[Auto]').count()
            auto_count = obj.permission.filter(permission_name__startswith='[Auto]').count()
            
            permissions_list = []
            for perm in obj.permission.all()[:2]:
                perm_name = perm.permission_name or f"{perm.feature.name}-Permission"
                if perm.permission_name and perm.permission_name.startswith('[Auto]'):
                    perm_name = f"[Auto] {perm.feature.name}"
                permissions_list.append(perm_name)
            
            permissions_display = ", ".join(permissions_list)
            if obj.permission.count() > 2:
                permissions_display += f" ... (+{obj.permission.count() - 2} more)"
            
            summary = f"{total_count} permissions: {permissions_display}" if permissions_display else f"{total_count} permissions"
            if auto_count > 0:
                summary += f" ({auto_count} auto)"
            
            return summary
        except:
            return "Error loading permissions"
    get_permissions_summary.short_description = 'Direct Permissions'
    
    def get_auto_generated_count(self, obj):
        try:
            auto_count = obj.permission.filter(permission_name__startswith='[Auto]').count()
            if auto_count > 0:
                return format_html('<span style="color: #ff9800;">{} auto-generated</span>', auto_count)
            return "0"
        except:
            return "Error"
    get_auto_generated_count.short_description = 'Auto-Generated'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user', 'assigned_by').prefetch_related('permission__feature')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set assigned_by for new objects
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(RoleExtentededPermission)
class RoleExtentededPermissionAdmin(admin.ModelAdmin):
    list_display = ['pk', 'role', 'get_companies_count', 'get_locations_count', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at', 'role']
    search_fields = ['role__name', 'companies__name', 'locations__name']
    filter_horizontal = ['companies', 'locations']
    autocomplete_fields = ['role']
    ordering = ['role__name']
    list_editable = ['is_active']
    
    fieldsets = (
        ('Role Information', {
            'fields': ('role',)
        }),
        ('Access Scope', {
            'fields': ('companies', 'locations'),
            'description': 'Define which companies and locations this role has access to.'
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_companies_count(self, obj):
        count = obj.companies.count()
        if count > 0:
            company_names = ", ".join([comp.name for comp in obj.companies.all()[:3]])
            if obj.companies.count() > 3:
                company_names += f" ... (+{obj.companies.count() - 3} more)"
            return format_html(
                '<span title="{}">{} companies</span>',
                company_names, count
            )
        return "0"
    get_companies_count.short_description = 'Companies'
    get_companies_count.admin_order_field = 'companies__count'
    
    def get_locations_count(self, obj):
        count = obj.locations.count()
        if count > 0:
            location_names = ", ".join([loc.name for loc in obj.locations.all()[:3]])
            if obj.locations.count() > 3:
                location_names += f" ... (+{obj.locations.count() - 3} more)"
            return format_html(
                '<span title="{}">{} locations</span>',
                location_names, count
            )
        return "0"
    get_locations_count.short_description = 'Locations'
    get_locations_count.admin_order_field = 'locations__count'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('role').prefetch_related('companies', 'locations')


@admin.register(UserExtentededPermission)
class UserExtentededPermissionAdmin(admin.ModelAdmin):
    list_display = ['pk', 'get_user_info', 'get_employee_info', 'get_companies_count', 'get_locations_count', 'is_active', 'created_at']
    list_filter = ['is_active', 'created_at', 'user__is_active']
    search_fields = [
        'user__username', 'user__email', 'user__employee_profile__employee_id',
        'user__employee_profile__employee_first_name', 'user__employee_profile__employee_last_name',
        'companies__name', 'locations__name'
    ]
    filter_horizontal = ['companies', 'locations']
    autocomplete_fields = ['user']
    ordering = ['user__username']
    list_editable = ['is_active']
    
    fieldsets = (
        ('User Information', {
            'fields': ('user',)
        }),
        ('Access Scope', {
            'fields': ('companies', 'locations'),
            'description': 'Define which companies and locations this user has access to.'
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_user_info(self, obj):
        if obj.user:
            status_color = "#4caf50" if obj.user.is_active else "#f44336"
            return format_html(
                '<span style="color: {};">{}</span><br><small>{}</small>',
                status_color,
                obj.user.username,
                obj.user.email
            )
        return "No User"
    get_user_info.short_description = 'User Info'
    get_user_info.admin_order_field = 'user__username'
    
    def get_employee_info(self, obj):
        if hasattr(obj.user, 'employee_profile') and obj.user.employee_profile:
            emp = obj.user.employee_profile
            return format_html(
                '{}<br><small>ID: {}</small>',
                emp.employee_full_name(),
                emp.employee_id
            )
        return "No Employee Profile"
    get_employee_info.short_description = 'Employee Info'
    
    def get_companies_count(self, obj):
        count = obj.companies.count()
        if count > 0:
            company_names = ", ".join([comp.name for comp in obj.companies.all()[:3]])
            if obj.companies.count() > 3:
                company_names += f" ... (+{obj.companies.count() - 3} more)"
            return format_html(
                '<span title="{}">{} companies</span>',
                company_names, count
            )
        return "0"
    get_companies_count.short_description = 'Companies'
    get_companies_count.admin_order_field = 'companies__count'
    
    def get_locations_count(self, obj):
        count = obj.locations.count()
        if count > 0:
            location_names = ", ".join([loc.name for loc in obj.locations.all()[:3]])
            if obj.locations.count() > 3:
                location_names += f" ... (+{obj.locations.count() - 3} more)"
            return format_html(
                '<span title="{}">{} locations</span>',
                location_names, count
            )
        return "0"
    get_locations_count.short_description = 'Locations'
    get_locations_count.admin_order_field = 'locations__count'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'user', 'user__employee_profile'
        ).prefetch_related('companies', 'locations')

# Custom Admin Site Configuration
admin.site.site_header = "HRM Permissions Administration"
admin.site.site_title = "HRM Permissions Admin"
admin.site.index_title = "Permissions Management - With Hierarchical Support"

# Add help text for hierarchical permissions
admin.site.site_url = None  # Remove "View site" link if not needed