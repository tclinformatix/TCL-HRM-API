from django.contrib import admin,messages
from django.db import IntegrityError
from pint import UnitRegistry
# Register your models here.
from . models import *

@admin.register(Store)
class StoreAdmin(admin.ModelAdmin):
    list_display = ['name', 'company', 'location', 'is_active', 'created_at']
    list_filter = ['company', 'location', 'is_active', 'created_at']
    search_fields = ['name', 'company__name', 'location__name']
    readonly_fields = ['created_at']

@admin.register(ItemCategory)
class ItemCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'description', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at']

@admin.register(ItemSubCategory)
class ItemSubCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'category', 'description', 'created_at']
    list_filter = ['category']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at']

@admin.register(Units)
class UnitsAdmin(admin.ModelAdmin):
    list_display = ('name', 'symbol', 'scale')
    search_fields = ('name', 'symbol')
    
    actions = ['update_units_from_pint']

    def update_units_from_pint(self, request, queryset):
        """
        Admin action to pull in all Pint units:
        - Create any missing Units records
        - Update symbol/scale on existing ones if Pint has changed
        """
        ureg = UnitRegistry()
        unit_defs = {d for d in ureg._units.values()}

        created_count = 0
        updated_count = 0

        for d in unit_defs:
            try:
                obj, created = Units.objects.get_or_create(
                    name=d.name,
                    defaults={
                        'symbol': d.defined_symbol,
                        'scale': d.converter.scale
                    }
                )
            except IntegrityError:
                # If a unit with the same name already exists, skip it
                continue
            if created:
                created_count += 1
            else:
                # if Pint’s definition changed, sync it
                needs_save = False
                if obj.symbol != d.defined_symbol:
                    obj.symbol = d.defined_symbol
                    needs_save = True
                if obj.scale != d.converter.scale:
                    obj.scale = d.converter.scale
                    needs_save = True
                if needs_save:
                    obj.save(update_fields=['symbol', 'scale'])
                    updated_count += 1

        self.message_user(
            request,
            f"Pint sync complete: {created_count} added, {updated_count} updated.",
            level=messages.SUCCESS
        )

    update_units_from_pint.short_description = "Update Units from Pint"

@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ['name', 'description', 'unit', 'category', 'subcategory', 'created_at']
    list_filter = ['category', 'subcategory']
    search_fields = ['name', 'description','category__name', 'subcategory__name']
    readonly_fields = ['created_at']
