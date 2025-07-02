# from rest_framework import serializers
# from .models import Category, Item, ItemRequest,ItemAssignment
# from django.utils import timezone


# from rest_framework import serializers
# from .models import Store, Company, CompanyLocation

# # Basic Store Serializer
# class StoreSerializer(serializers.ModelSerializer):
#     class Meta:
#         model = Store
#         fields = ['id', 'name', 'company', 'location', 'is_active', 'created_at']
#         read_only_fields = ['id', 'created_at']

#     def validate_name(self, value):
#         """Validate store name"""
#         if len(value.strip()) < 2:
#             raise serializers.ValidationError("Store name must be at least 2 characters long")
#         return value.strip()

#     def validate(self, data):
#         """Custom validation for store creation/update"""
#         company = data.get('company')
#         location = data.get('location')
#         name = data.get('name')
        
#         # Check if location belongs to the company
#         if company and location and location.company != company:
#             raise serializers.ValidationError({
#                 'location': 'Selected location does not belong to the selected company'
#             })
        
#         # Check for duplicate store names within same company and location
#         queryset = Store.objects.filter(
#             company=company,
#             location=location,
#             name__iexact=name
#         )
        
#         # Exclude current instance during update
#         if self.instance:
#             queryset = queryset.exclude(pk=self.instance.pk)
        
#         if queryset.exists():
#             raise serializers.ValidationError({
#                 'name': 'A store with this name already exists in this location'
#             })
        
#         return data
# class CategorySerializer(serializers.ModelSerializer):
#     class Meta:
#         model = Category
#         fields = '__all__'
#         read_only_fields = ['created_at']


# class ItemSerializer(serializers.ModelSerializer):
#     class Meta:
#         model = Item
#         fields = '__all__'
#         read_only_fields = ['created_at']
    
#     def validate_name(self, value):
#         """Validate item name"""
#         if not value or len(value.strip()) < 2:
#             raise serializers.ValidationError("Item name must be at least 2 characters long")
#         return value.strip()
    
#     def validate_total_quantity(self, value):
#         """Validate total quantity"""
#         if value is None:
#             return 0
#         if value < 0:
#             raise serializers.ValidationError("Total quantity cannot be negative")
#         return value
    
#     def validate_quantity_available(self, value):
#         """Validate available quantity"""
#         if value is None:
#             return 0
#         if value < 0:
#             raise serializers.ValidationError("Available quantity cannot be negative")
#         return value
    
#     def validate_store(self, value):
#         """Validate store exists and is active"""
#         if not value:
#             raise serializers.ValidationError("Store is required")
        
#         try:
#             store = Store.objects.get(pk=value.id if hasattr(value, 'id') else value)
#             if not store.is_active:
#                 raise serializers.ValidationError("Selected store is not active")
#             return value
#         except Store.DoesNotExist:
#             raise serializers.ValidationError("Invalid store selected")
    
#     def validate_category(self, value):
#         """Validate category exists"""
#         if not value:
#             raise serializers.ValidationError("Category is required")
        
#         try:
#             Category.objects.get(pk=value.id if hasattr(value, 'id') else value)
#             return value
#         except Category.DoesNotExist:
#             raise serializers.ValidationError("Invalid category selected")
    
#     def validate(self, attrs):
#         """Cross-field validation"""
#         print(f"DEBUG: Serializer validate() called with attrs: {attrs}")  # Debug log
        
#         # Get quantity values, handling both new and existing instances
#         total_quantity = attrs.get('total_quantity')
#         quantity_available = attrs.get('quantity_available')
        
#         # If this is an update, get existing values if not provided
#         if self.instance:
#             if total_quantity is None:
#                 total_quantity = self.instance.total_quantity
#             if quantity_available is None:
#                 quantity_available = self.instance.quantity_available
        
#         # Set defaults if still None
#         if total_quantity is None:
#             total_quantity = 0
#         if quantity_available is None:
#             quantity_available = 0
        
#         print(f"DEBUG: Validating quantities - total: {total_quantity}, available: {quantity_available}")  # Debug log
        
#         # Validate quantity relationship
#         if quantity_available > total_quantity:
#             raise serializers.ValidationError({
#                 'quantity_available': ["Available quantity cannot exceed total quantity"]
#             })
        
#         # Validate required fields for new instances
#         if not self.instance:  # Only for creation
#             required_fields = ['name', 'store', 'category']
#             for field in required_fields:
#                 if field not in attrs or not attrs[field]:
#                     raise serializers.ValidationError({
#                         field: [f"{field.replace('_', ' ').title()} is required"]
#                     })
        
#         print(f"DEBUG: Validation passed")  # Debug log
#         return attrs
    
#     def to_representation(self, instance):
#         """Custom representation to include related object names"""
#         representation = super().to_representation(instance)
        
#         # Add store name for easier frontend handling
#         if instance.store:
#             representation['store_name'] = instance.store.name
        
#         # Add category name for easier frontend handling
#         if instance.category:
#             representation['category_name'] = instance.category.name
            
#         return representation


# class ItemRequestSerializer(serializers.ModelSerializer):
#     class Meta:
#         model = ItemRequest
#         fields = '__all__'
    
#     def validate_quantity(self, value):
#         try:
#             quantity = int(value)
#             if quantity <= 0:
#                 raise serializers.ValidationError("Quantity must be greater than 0")
#             return str(quantity)
#         except ValueError:
#             raise serializers.ValidationError("Quantity must be a valid number")
    
#     def validate(self, attrs):
#         item = attrs.get('item')
#         quantity = attrs.get('quantity', '1')
        
#         if item:
#             try:
#                 quantity_int = int(quantity)
#                 if quantity_int > item.quantity_available:
#                     raise serializers.ValidationError(
#                         f"Requested quantity ({quantity_int}) exceeds available stock ({item.quantity_available})"
#                     )
#             except ValueError:
#                 pass
        
#         return attrs


# class ItemAssignmentSerializer(serializers.ModelSerializer):
#     # Employee fields
#     employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
#     employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
#     employee_department = serializers.CharField(source='employee.employee_department.name', read_only=True)
#     employee_status = serializers.CharField(source='employee.employee_status', read_only=True)
    
#     # Item fields
#     item_name = serializers.CharField(source='item.name', read_only=True)
#     item_category = serializers.CharField(source='item.category.name', read_only=True)
#     item_brand = serializers.CharField(source='item.brand', read_only=True)
    
#     # Request fields
#     request_priority = serializers.CharField(source='item_request.priority', read_only=True)
#     request_date = serializers.DateField(source='item_request.requested_date', read_only=True)
    
#     # Computed return fields
#     quantity_outstanding = serializers.SerializerMethodField()
#     is_fully_returned = serializers.SerializerMethodField()
#     days_assigned = serializers.SerializerMethodField()
    
#     class Meta:
#         model = ItemAssignment
#         fields = [
#             'id',
#             'employee',
#             'employee_id',
#             'employee_name',
#             'employee_department',
#             'employee_status',
#             'item',
#             'item_name',
#             'item_category',
#             'item_brand',
#             'item_request',
#             'request_priority',
#             'request_date',
#             'quantity_assigned',
#             'quantity_returned',
#             'quantity_outstanding',
#             'assigned_date',
#             'return_date',
#             'status',
#             'return_condition',
#             'return_reason',
#             'is_fully_returned',
#             'notes',
#             'days_assigned'
#         ]
#         read_only_fields = [
#             'id',
#             'assigned_date',
#             'employee_id',
#             'employee_name',
#             'employee_department',
#             'employee_status',
#             'item_name',
#             'item_category',
#             'item_brand',
#             'request_priority',
#             'request_date',
#             'quantity_outstanding',
#             'is_fully_returned',
#             'days_assigned'
#         ]

#     def get_quantity_outstanding(self, obj):
#         """Get quantity still with employee"""
#         return obj.quantity_assigned - obj.quantity_returned

#     def get_is_fully_returned(self, obj):
#         """Check if all items have been returned"""
#         return obj.quantity_returned >= obj.quantity_assigned

#     def get_days_assigned(self, obj):
#         """Calculate number of days since assignment"""
#         if obj.assigned_date:
#             return (timezone.now().date() - obj.assigned_date.date()).days
#         return 0

#     def validate_quantity_assigned(self, value):
#         """Validate quantity is positive"""
#         if value <= 0:
#             raise serializers.ValidationError("Quantity assigned must be greater than 0")
#         return value

#     def validate_quantity_returned(self, value):
#         """Validate returned quantity doesn't exceed assigned"""
#         if self.instance and value > self.instance.quantity_assigned:
#             raise serializers.ValidationError(
#                 f"Returned quantity ({value}) cannot exceed assigned quantity ({self.instance.quantity_assigned})"
#             )
#         return value

#     def validate_employee(self, value):
#         """Validate employee is active"""
#         if value.employee_status not in ['Active']:
#             raise serializers.ValidationError(f"Cannot assign items to {value.employee_status.lower()} employee")
#         return value

#     def validate(self, attrs):
#         """Cross-field validation"""
#         # Validate status transitions
#         if self.instance:
#             old_status = self.instance.status
#             new_status = attrs.get('status', old_status)
            
#             # Valid status transitions
#             valid_transitions = {
#                 'assigned': ['returned', 'lost', 'damaged'],
#                 'returned': [],  # Cannot change from returned
#                 'lost': ['damaged'],
#                 'damaged': ['lost']
#             }
            
#             if old_status != new_status and new_status not in valid_transitions.get(old_status, []):
#                 raise serializers.ValidationError({
#                     'status': f'Invalid status transition from {old_status} to {new_status}'
#                 })

#         # Validate return fields consistency
#         status = attrs.get('status') or (self.instance.status if self.instance else None)
#         return_condition = attrs.get('return_condition')
#         quantity_returned = attrs.get('quantity_returned', 0)
        
#         if status == 'returned' and not return_condition:
#             raise serializers.ValidationError({
#                 'return_condition': 'Return condition is required when status is returned'
#             })
        
#         if quantity_returned > 0 and not return_condition:
#             raise serializers.ValidationError({
#                 'return_condition': 'Return condition is required when items are returned'
#             })

#         return attrs