from rest_framework import serializers
from .models import Category, Item, ItemRequest, ItemRequestApproval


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


class ItemRequestApprovalSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemRequestApproval
        fields = '__all__'
        read_only_fields = ['created_at']
    
    def validate_quantity_approved(self, value):
        if value < 0:
            raise serializers.ValidationError("Approved quantity cannot be negative")
        return value
    
    def validate(self, attrs):
        item = attrs.get('item')
        quantity_approved = attrs.get('quantity_approved', 0)
        request = attrs.get('request')
        status = attrs.get('status')
        
        # If approving, check available quantity
        if status == 'approved' and item and quantity_approved > 0:
            if quantity_approved > item.quantity_available:
                raise serializers.ValidationError(
                    f"Cannot approve {quantity_approved} items. Only {item.quantity_available} available"
                )
        
        # If request exists, check against requested quantity
        if request and quantity_approved > 0:
            try:
                requested_qty = int(request.quantity)
                if quantity_approved > requested_qty:
                    raise serializers.ValidationError(
                        f"Approved quantity ({quantity_approved}) cannot exceed requested quantity ({requested_qty})"
                    )
            except ValueError:
                pass
        
        # If rejected, quantity should be 0
        if status == 'rejected':
            attrs['quantity_approved'] = 0
        
        return attrs