from django.contrib import admin
from .models import AuthenticationLog,HRMUser

# Register your models here.

@admin.register(HRMUser)
class HRMUserAdmin(admin.ModelAdmin):
    list_display = ('id','username', 'email', 'is_staff', 'is_active', 'is_verified')
    search_fields = ('username', 'email')
    list_filter = ('is_staff', 'is_active', 'is_verified')
    ordering = ('username',)
    # readonly_fields = ('employee_profile',)

    # def has_add_permission(self, request):
    #     return False

    # def has_change_permission(self, request, obj=None):
    #     return False

    # def has_delete_permission(self, request, obj=None):
    #     return False

@admin.register(AuthenticationLog)
class AuthenticationLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'action', 'timestamp', 'ip_address', 'user_agent')
    search_fields = ('user__username', 'action', 'ip_address')
    list_filter = ('action',)
    date_hierarchy = 'timestamp'
    ordering = ('-timestamp',)
    readonly_fields = ('user_agent',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False