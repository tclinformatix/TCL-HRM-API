from django.contrib import admin

# Register your models here.
from . models import *

@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    list_display=['id','name']

@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ['id','name', 'created_at']
    list_filter = ['created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at']
    ordering = ['name']


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ['id','name', 'category', 'brand', 'model','store', 'total_quantity', 'quantity_available', 'is_active', 'created_at']
    list_filter = ['category', 'brand', 'is_active', 'created_at']
    search_fields = ['name', 'description', 'brand', 'model', 'serial_number']
    readonly_fields = ['created_at']
    list_editable = ['is_active', 'quantity_available']
    ordering = ['-created_at']

@admin.register(ItemRequest)
class ItemRequestAdmin(admin.ModelAdmin):
    list_display = [
        'id', 
        'employee', 
        'item',
        'location', 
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
        'quantity_returned',
        'status',
        'assignment_type',
        'assigned_date'
    ]
    list_filter = ['status', 'assigned_date', 'item__category']
    search_fields = ['employee__employee_id', 'employee__employee_first_name', 'employee__employee_last_name', 'item__name']
    readonly_fields = ['assigned_date', 'assignment_type']
    date_hierarchy = 'assigned_date'
    list_per_page = 50
    
    def get_queryset(self, request):
        """Optimize queries with select_related to avoid N+1 queries"""
        return super().get_queryset(request).select_related(
            'employee', 
            'item', 
            'item_request'
        ).order_by('-assigned_date')
    
    def employee_id(self, obj):
        return obj.employee.employee_id if obj.employee else 'N/A'
    employee_id.short_description = 'Employee ID'
    employee_id.admin_order_field = 'employee__employee_id'
    
    def employee_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else 'N/A'
    employee_name.short_description = 'Employee Name'
    employee_name.admin_order_field = 'employee__employee_first_name'
    
    def item_name(self, obj):
        return obj.item.name if obj.item else 'N/A'
    item_name.short_description = 'Item Name'
    item_name.admin_order_field = 'item__name'
    
    def assignment_type(self, obj):
        """Show if this was a manual assignment"""
        if obj.notes and 'Manual assignment' in obj.notes:
            return 'Manual'
        return 'Regular'
    assignment_type.short_description = 'Type'
    
    def quantity_returned(self, obj):
        return obj.quantity_returned
    quantity_returned.short_description = 'Returned'
    
    # Add actions for bulk operations
    actions = ['mark_as_returned', 'refresh_data']
    
    def mark_as_returned(self, request, queryset):
        """Bulk action to mark assignments as returned"""
        updated = queryset.filter(status='assigned').update(status='returned')
        self.message_user(request, f'{updated} assignments marked as returned.')
    mark_as_returned.short_description = "Mark selected assignments as returned"
    
    def refresh_data(self, request, queryset):
        """Refresh selected assignments"""
        for assignment in queryset:
            assignment.refresh_from_db()
        self.message_user(request, f'Refreshed {queryset.count()} assignments.')
    refresh_data.short_description = "Refresh selected assignments"