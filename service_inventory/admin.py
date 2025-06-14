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
    pass
@admin.register(ItemRequestApproval)
class ItemRequestApprovalAdmin(admin.ModelAdmin):
    pass