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

# Custom Admin Classes

@admin.register(Feature)
class FeatureAdmin(admin.ModelAdmin):
    list_display = ['name', 'parent_feature', 'is_active', 'created_at']
    list_filter = ['is_active', 'parent_feature', 'created_at']
    search_fields = ['name','description']
    ordering = ['-pk']
    list_editable = ['is_active']
    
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
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('parent_feature')

@admin.register(Action)
class ActionAdmin(admin.ModelAdmin):
    list_display = ['name', 'get_display_name', 'is_active', 'created_at']
    list_filter = ['is_active', 'name', 'created_at']
    search_fields = ['name', 'description']
    ordering = ['name']
    list_editable = ['is_active']
    
    def get_display_name(self, obj):
        return obj.get_name_display()
    get_display_name.short_description = 'Display Name'

class RolePermissionInline(admin.TabularInline):
    model = RolePermission
    extra = 0
    autocomplete_fields = ['permission']
    readonly_fields = ['granted_by', 'created_at']
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('permission__feature')

@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    list_display = ['permission_name', 'feature', 'get_actions_display', 'is_active', 'created_at']
    list_filter = ['is_active', 'feature', 'actions', 'created_at']
    search_fields = ['permission_name', 'feature__name', 'feature__feature_code', 'description']
    autocomplete_fields = ['feature']
    filter_horizontal = ['actions']
    ordering = ['feature__name', 'permission_name']
    list_editable = ['is_active']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('permission_name', 'description')
        }),
        ('Feature & Actions', {
            'fields': ('feature', 'actions')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    def get_actions_display(self, obj):
        actions = obj.actions.all()[:3]  # Show first 3 actions
        action_names = [action.get_name_display() for action in actions]
        if obj.actions.count() > 3:
            action_names.append(f"... (+{obj.actions.count() - 3} more)")
        return ", ".join(action_names)
    get_actions_display.short_description = 'Actions'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('feature').prefetch_related('actions')

@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ['name', 'get_permissions_count', 'get_users_count', 'is_active', 'is_system_role']
    list_filter = ['is_active', 'is_system_role', 'created_at']
    search_fields = ['name','description']
    ordering = ['-pk']
    list_editable = ['is_active']
    inlines = [RolePermissionInline]
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('role_code', 'name', 'description')
        }),
        ('Settings', {
            'fields': ('is_active', 'is_system_role')
        }),
    )
    
    def get_permissions_count(self, obj):
        count = obj.role_permissions.count()
        if count > 0:
            url = reverse('admin:permissions_rolepermission_changelist')
            return format_html(
                '<a href="{}?role__id__exact={}">{} permissions</a>',
                url, obj.id, count
            )
        return "0 permissions"
    get_permissions_count.short_description = 'Permissions'
    
    def get_users_count(self, obj):
        count = obj.user_roles.filter(is_active=True).count()
        if count > 0:
            url = reverse('admin:permissions_userrole_changelist')
            return format_html(
                '<a href="{}?role__id__exact={}">{} users</a>',
                url, obj.id, count
            )
        return "0 users"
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
    list_display = ['role', 'permission', 'granted_by', 'created_at']
    list_filter = ['role', 'permission__feature', 'created_at', 'granted_by']
    search_fields = ['role__name', 'permission__permission_name', 'permission__feature__name']
    autocomplete_fields = ['role', 'permission', 'granted_by']
    ordering = ['role__name', 'permission__feature__name']
    readonly_fields = ['granted_by', 'created_at', 'updated_at']
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'role', 'permission__feature', 'granted_by'
        )
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set granted_by for new objects
            obj.granted_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    list_display = ['user', 'role', 'is_active', 'effective_from', 'effective_to', 'assigned_by']
    list_filter = ['is_active', 'role', 'effective_from', 'assigned_by']
    search_fields = ['user__username', 'user__email', 'role__name']
    autocomplete_fields = ['user', 'role', 'assigned_by']
    ordering = ['user__username', 'role__name']
    readonly_fields = ['assigned_by', 'created_at', 'updated_at']
    list_editable = ['is_active']
    
    fieldsets = (
        ('Assignment', {
            'fields': ('user', 'role')
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Status & Tracking', {
            'fields': ('is_active', 'assigned_by')
        }),
    )
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user', 'role', 'assigned_by')
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set assigned_by for new objects
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(UserPermission)
class UserPermissionAdmin(admin.ModelAdmin):
    list_display = ['user', 'permission', 'permission_type', 'is_active', 'effective_from', 'effective_to', 'assigned_by']
    list_filter = ['permission_type', 'is_active', 'permission__feature', 'effective_from', 'assigned_by']
    search_fields = ['user__username', 'user__email', 'permission__permission_name', 'permission__feature__name']
    autocomplete_fields = ['user', 'permission', 'assigned_by']
    ordering = ['user__username', 'permission__feature__name']
    readonly_fields = ['assigned_by', 'created_at', 'updated_at']
    list_editable = ['is_active']
    
    fieldsets = (
        ('Assignment', {
            'fields': ('user', 'permission', 'permission_type')
        }),
        ('Effective Period', {
            'fields': ('effective_from', 'effective_to')
        }),
        ('Status & Tracking', {
            'fields': ('is_active', 'assigned_by', 'reason')
        }),
    )
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'user', 'permission__feature', 'assigned_by'
        )
    
    def save_model(self, request, obj, form, change):
        if not change:  # Only set assigned_by for new objects
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)

# Custom Admin Site Configuration
admin.site.site_header = "HRM Permissions Administration"
admin.site.site_title = "HRM Permissions Admin"
admin.site.index_title = "Permissions Management"