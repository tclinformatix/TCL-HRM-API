from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.db import models
from django.forms import CheckboxSelectMultiple
from .models import (
    Feature, Action, Permission, Role, 
    RolePermission, UserRole, UserPermission
)

@admin.register(Feature)
class FeatureAdmin(admin.ModelAdmin):
    list_display = ['pk', 'name', 'parent_feature', 'get_children_count', 'get_permissions_count', 'is_active', 'created_at']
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
            'fields': ('parent_feature',)
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_children_count(self, obj):
        count = Feature.objects.filter(parent_feature=obj).count()
        if count > 0:
            url = reverse('admin:permissions_feature_changelist')
            return format_html(
                '<a href="{}?parent_feature__id__exact={}">{} children</a>',
                url, obj.id, count
            )
        return "0"
    get_children_count.short_description = 'Child Features'
    
    def get_permissions_count(self, obj):
        count = obj.permissions.count()
        if count > 0:
            url = reverse('admin:permissions_permission_changelist')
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
            url = reverse('admin:permissions_permission_changelist')
            return format_html(
                '<a href="{}?actions__id__exact={}">{} permissions</a>',
                url, obj.id, count
            )
        return "0"
    get_permissions_count.short_description = 'Used in Permissions'

@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    list_display = ['pk', 'get_permission_name', 'feature', 'get_actions_display', 'is_active', 'created_at']
    list_filter = ['is_active', 'feature', 'actions', 'created_at']
    search_fields = ['permission_name', 'feature__name', 'description']
    autocomplete_fields = ['feature']
    filter_horizontal = ['actions']
    ordering = ['feature__name', 'permission_name']
    list_editable = ['is_active']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('permission_name', 'description')
        }),
        ('Permission Definition', {
            'fields': ('feature', 'actions')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_permission_name(self, obj):
        return obj.permission_name or f"Permission {obj.pk}"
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
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('feature').prefetch_related('actions')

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
            'fields': ('is_active', 'is_system_role')
        }),
    )
    
    def get_permissions_count(self, obj):
        try:
            # Count permissions through RolePermission
            total_permissions = 0
            for role_perm in obj.role_permissions.all():
                total_permissions += role_perm.permission.count()
            
            if total_permissions > 0:
                url = reverse('admin:permissions_rolepermission_changelist')
                return format_html(
                    '<a href="{}?role__id__exact={}">{} permissions</a>',
                    url, obj.id, total_permissions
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
                url = reverse('admin:permissions_userrole_changelist')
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
    list_display = ['pk', 'role', 'get_permissions_count', 'granted_by', 'created_at']
    list_filter = ['role', 'created_at', 'granted_by']
    search_fields = ['role__name']
    autocomplete_fields = ['role', 'granted_by']
    filter_horizontal = ['permission']
    ordering = ['role__name']
    readonly_fields = ['granted_by', 'created_at', 'updated_at']
    
    fieldsets = (
        ('Role Assignment', {
            'fields': ('role',)
        }),
        ('Permissions', {
            'fields': ('permission',)
        }),
        ('Audit Information', {
            'fields': ('granted_by', 'created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def get_permissions_count(self, obj):
        try:
            count = obj.permission.count()
            return f"{count} permissions"
        except:
            return "Error"
    get_permissions_count.short_description = 'Permissions Count'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('role', 'granted_by').prefetch_related('permission')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set granted_by for new objects
            obj.granted_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ['pk', 'user', 'get_roles_count', 'is_active', 'effective_from', 'effective_to', 'assigned_by']
    list_filter = ['is_active', 'effective_from', 'assigned_by']
    search_fields = ['user__username', 'user__email']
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
            'fields': ('role',)
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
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
    
    def get_roles_count(self, obj):
        try:
            count = obj.role.count()
            roles_list = ", ".join([role.name for role in obj.role.all()[:2]])
            if obj.role.count() > 2:
                roles_list += f" ... (+{obj.role.count() - 2} more)"
            return f"{count} roles: {roles_list}" if roles_list else f"{count} roles"
        except:
            return "Error loading roles"
    get_roles_count.short_description = 'Assigned Roles'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user', 'assigned_by').prefetch_related('role')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set assigned_by for new objects
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(UserPermission)
class UserPermissionAdmin(admin.ModelAdmin):
    list_display = ['pk', 'user', 'get_permissions_count', 'permission_type', 'is_active', 'effective_from', 'effective_to', 'assigned_by']
    list_filter = ['permission_type', 'is_active', 'effective_from', 'assigned_by']
    search_fields = ['user__username', 'user__email', 'reason']
    autocomplete_fields = ['user', 'assigned_by']
    filter_horizontal = ['permission']
    ordering = ['user__username']
    readonly_fields = ['assigned_by', 'created_at', 'updated_at']
    list_editable = ['is_active']
    
    fieldsets = (
        ('User Assignment', {
            'fields': ('user', 'permission_type')
        }),
        ('Permissions', {
            'fields': ('permission',)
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
    
    def get_permissions_count(self, obj):
        try:
            count = obj.permission.count()
            permissions_list = []
            for perm in obj.permission.all()[:2]:
                perm_name = perm.permission_name or f"{perm.feature.name}-Permission"
                permissions_list.append(perm_name)
            
            permissions_display = ", ".join(permissions_list)
            if obj.permission.count() > 2:
                permissions_display += f" ... (+{obj.permission.count() - 2} more)"
            return f"{count} permissions: {permissions_display}" if permissions_display else f"{count} permissions"
        except:
            return "Error loading permissions"
    get_permissions_count.short_description = 'Direct Permissions'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user', 'assigned_by').prefetch_related('permission__feature')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set assigned_by for new objects
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)

# Custom Admin Site Configuration
admin.site.site_header = "HRM Permissions Administration"
admin.site.site_title = "HRM Permissions Admin"
admin.site.index_title = "Permissions Management"