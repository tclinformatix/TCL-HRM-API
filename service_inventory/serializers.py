from rest_framework import serializers
from .models import Store, ItemCategory, ItemSubCategory, Units, Item


class StoreSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    location_name = serializers.CharField(source='location.name', read_only=True)
    
    class Meta:
        model = Store
        fields = ['id', 'name', 'company', 'company_name', 'location', 'location_name', 'is_active', 'created_at']
        read_only_fields = ['id', 'created_at']


class ItemCategorySerializer(serializers.ModelSerializer):
    subcategories_count = serializers.SerializerMethodField()
    items_count = serializers.SerializerMethodField()
    
    class Meta:
        model = ItemCategory
        fields = ['id', 'name', 'description', 'created_at', 'subcategories_count', 'items_count']
        read_only_fields = ['id', 'created_at']
    
    def get_subcategories_count(self, obj):
        return obj.subcategories.count()
    
    def get_items_count(self, obj):
        return obj.materials.count()


class ItemSubCategorySerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    items_count = serializers.SerializerMethodField()
    
    class Meta:
        model = ItemSubCategory
        fields = ['id', 'name', 'description', 'category', 'category_name', 'created_at', 'items_count']
        read_only_fields = ['id', 'created_at']
    
    def get_items_count(self, obj):
        return obj.materials.count()


class UnitsSerializer(serializers.ModelSerializer):
    items_count = serializers.SerializerMethodField()
    
    class Meta:
        model = Units
        fields = ['id', 'name', 'symbol', 'scale', 'items_count']
        read_only_fields = ['id']
    
    def get_items_count(self, obj):
        return obj.items.count()


class ItemSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    subcategory_name = serializers.CharField(source='subcategory.name', read_only=True)
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    
    class Meta:
        model = Item
        fields = [
            'id', 'name', 'description', 'unit', 'unit_name', 'unit_symbol',
            'category', 'category_name', 'subcategory', 'subcategory_name', 'created_at'
        ]
        read_only_fields = ['id', 'created_at']

    def validate(self, data):
        # Validate that subcategory belongs to the selected category
        if data.get('subcategory') and data.get('category'):
            if data['subcategory'].category != data['category']:
                raise serializers.ValidationError(
                    "Subcategory must belong to the selected category"
                )
        return data


# List serializers for minimal data
class StoreListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    location_name = serializers.CharField(source='location.name', read_only=True)
    
    class Meta:
        model = Store
        fields = ['id', 'name', 'company_name', 'location_name', 'is_active']


class ItemCategoryListSerializer(serializers.ModelSerializer):
    class Meta:
        model = ItemCategory
        fields = ['id', 'name', 'description']


class ItemSubCategoryListSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    
    class Meta:
        model = ItemSubCategory
        fields = ['id', 'name', 'description', 'category_name']


class UnitsListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Units
        fields = ['id', 'name', 'symbol', 'scale']


class ItemListSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    subcategory_name = serializers.CharField(source='subcategory.name', read_only=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    
    class Meta:
        model = Item
        fields = ['id', 'name', 'category_name', 'subcategory_name', 'unit_symbol']