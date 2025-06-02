from django.contrib import admin
from .models import *

# Register your models here.
@admin.register(Feature)
class FeatureAdmin(admin.ModelAdmin):
    pass

@admin.register(Action)
class ActionAdmin(admin.ModelAdmin):
    pass

@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    pass

@admin.register(UserPermission)
class UserPermissionAdmin(admin.ModelAdmin):
    pass

@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    pass

@admin.register(RolePermission)
class RolePermissionAdmin(admin.ModelAdmin):
    pass

@admin.register(UserRole)
class UserRoleAdmin(admin.ModelAdmin):
    pass