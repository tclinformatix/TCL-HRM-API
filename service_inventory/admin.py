from django.contrib import admin

# Register your models here.
from . models import *

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    pass
@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    pass

@admin.register(ItemRequest)
class ItemRequestAdmin(admin.ModelAdmin):
    list_display = [
        'id', 
        'employee', 
        'item', 
        'quantity', 
        'status', 
        'priority', 
        'requested_date'
    ]
    list_filter = ['status', 'priority', 'requested_date']
    search_fields = ['employee__employee_id', 'item__name']
    readonly_fields = ['id', 'requested_date']
    
    def get_queryset(self, request):
        # Force fresh queryset without caching
        return super().get_queryset(request).select_related('employee', 'item')
    
    def changelist_view(self, request, extra_context=None):
        # Force refresh of changelist every time
        return super().changelist_view(request, extra_context)
@admin.register(ItemAssignment)
class ItemAssignmentAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'employee_id', 
        'employee_name',
        'item_name',
        'quantity_assigned',
        'status',
        'assigned_date'
    ]
    list_filter = ['status', 'assigned_date']
    search_fields = ['employee__employee_id', 'item__name']
    readonly_fields = ['assigned_date']
    
    def employee_id(self, obj):
        return obj.employee.employee_id
    employee_id.short_description = 'Employee ID'
    
    def employee_name(self, obj):
        return obj.employee.employee_full_name()
    employee_name.short_description = 'Employee Name'
    
    def item_name(self, obj):
        return obj.item.name
    item_name.short_description = 'Item Name'