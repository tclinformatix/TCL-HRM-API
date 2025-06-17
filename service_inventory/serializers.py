from rest_framework import serializers
from .models import Category, Item, ItemRequest,ItemAssignment
from django.utils import timezone


from rest_framework import serializers
from .models import Store, Company, CompanyLocation

# Basic Store Serializer
class StoreSerializer(serializers.ModelSerializer):
    class Meta:
        model = Store
        fields = ['id', 'name', 'company', 'location', 'is_active', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_name(self, value):
        """Validate store name"""
        if len(value.strip()) < 2:
            raise serializers.ValidationError("Store name must be at least 2 characters long")
        return value.strip()

    def validate(self, data):
        """Custom validation for store creation/update"""
        company = data.get('company')
        location = data.get('location')
        name = data.get('name')
        
        # Check if location belongs to the company
        if company and location and location.company != company:
            raise serializers.ValidationError({
                'location': 'Selected location does not belong to the selected company'
            })
        
        # Check for duplicate store names within same company and location
        queryset = Store.objects.filter(
            company=company,
            location=location,
            name__iexact=name
        )
        
        # Exclude current instance during update
        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)
        
        if queryset.exists():
            raise serializers.ValidationError({
                'name': 'A store with this name already exists in this location'
            })
        
        return data
class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = '__all__'
        read_only_fields = ['created_at']


class ItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = Item
        fields = '__all__'
        read_only_fields = ['created_at']
    
    def validate(self, attrs):
        if 'quantity_available' in attrs and 'total_quantity' in attrs:
            if attrs['quantity_available'] > attrs['total_quantity']:
                raise serializers.ValidationError("Available quantity cannot exceed total quantity")
        return attrs


class ItemRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemRequest
        fields = '__all__'
    
    def validate_quantity(self, value):
        try:
            quantity = int(value)
            if quantity <= 0:
                raise serializers.ValidationError("Quantity must be greater than 0")
            return str(quantity)
        except ValueError:
            raise serializers.ValidationError("Quantity must be a valid number")
    
    def validate(self, attrs):
        item = attrs.get('item')
        quantity = attrs.get('quantity', '1')
        
        if item:
            try:
                quantity_int = int(quantity)
                if quantity_int > item.quantity_available:
                    raise serializers.ValidationError(
                        f"Requested quantity ({quantity_int}) exceeds available stock ({item.quantity_available})"
                    )
            except ValueError:
                pass
        
        return attrs


class ItemAssignmentSerializer(serializers.ModelSerializer):
    # Read-only related fields for employee
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    employee_department = serializers.CharField(source='employee.employee_department.name', read_only=True)
    employee_designation = serializers.CharField(source='employee.employee_designation.title', read_only=True)
    employee_status = serializers.CharField(source='employee.employee_status', read_only=True)
    
    # Read-only related fields for item
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_category = serializers.CharField(source='item.category.name', read_only=True)
    item_brand = serializers.CharField(source='item.brand', read_only=True)
    item_model = serializers.CharField(source='item.model', read_only=True)
    
    # Read-only related fields for request
    request_priority = serializers.CharField(source='item_request.priority', read_only=True)
    request_date = serializers.DateField(source='item_request.requested_date', read_only=True)
    request_status = serializers.CharField(source='item_request.status', read_only=True)
    
    # Computed fields
    days_assigned = serializers.SerializerMethodField()
    
    class Meta:
        model = ItemAssignment
        fields = [
            'id',
            'employee',
            'employee_id',
            'employee_name',
            'employee_department',
            'employee_designation',
            'employee_status',
            'item',
            'item_name',
            'item_category',
            'item_brand',
            'item_model',
            'item_request',
            'request_priority',
            'request_date',
            'request_status',
            'quantity_assigned',
            'assigned_date',
            'status',
            'notes',
            'days_assigned'
        ]
        read_only_fields = [
            'id',
            'assigned_date',
            'employee_id',
            'employee_name',
            'employee_department',
            'employee_designation',
            'employee_status',
            'item_name',
            'item_category',
            'item_brand',
            'item_model',
            'request_priority',
            'request_date',
            'request_status',
            'days_assigned'
        ]

    def get_days_assigned(self, obj):
        """Calculate number of days since assignment"""
        if obj.assigned_date:
            return (timezone.now().date() - obj.assigned_date.date()).days
        return 0

    def validate_quantity_assigned(self, value):
        """Validate quantity is positive"""
        if value <= 0:
            raise serializers.ValidationError("Quantity assigned must be greater than 0")
        return value

    def validate_employee(self, value):
        """Validate employee is active"""
        if value.employee_status not in ['Active']:
            raise serializers.ValidationError(f"Cannot assign items to {value.employee_status.lower()} employee")
        return value

    def validate(self, attrs):
        """Cross-field validation"""
        # Validate status transitions
        if self.instance:
            old_status = self.instance.status
            new_status = attrs.get('status', old_status)
            
            # Define valid status transitions
            valid_transitions = {
                'assigned': ['lost', 'damaged'],
                'lost': ['damaged'],
                'damaged': ['lost']
            }
            
            if old_status != new_status and new_status not in valid_transitions.get(old_status, []):
                raise serializers.ValidationError({
                    'status': f'Invalid status transition from {old_status} to {new_status}'
                })

        # Validate employee and item belong to same company
        employee = attrs.get('employee') or (self.instance.employee if self.instance else None)
        item = attrs.get('item') or (self.instance.item if self.instance else None)
        
        if employee and item:
            if hasattr(item, 'company') and employee.employee_company != item.company:
                raise serializers.ValidationError({
                    'item': 'Item and employee must belong to the same company'
                })

        return attrs