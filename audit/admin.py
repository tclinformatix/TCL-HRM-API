from django.contrib import admin
from .models import CRUDLog
# Register your models here

@admin.register(CRUDLog)
class CRUDLogAdmin(admin.ModelAdmin):
    list_display = ('id','user', 'action', 'model_name', 'record_id', 'timestamp')
    search_fields = ('user__username', 'action', 'model_name', 'record_id','ip_address')
    list_filter = ('action', 'model_name')
    date_hierarchy = 'timestamp'
    ordering = ('-timestamp',)
    readonly_fields = ('changes',)
    
    def has_add_permission(self, request):
        return False
    
    def has_change_permission(self, request, obj=None):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False
