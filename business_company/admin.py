from django.contrib import admin
from .models import *

# Register your models here.
@admin.register(Industry)
class IndustryAdmin(admin.ModelAdmin):
    list_display = ('name', 'industry_type')
    search_fields = ('name', 'industry_type')
    list_filter = ('industry_type',)

@admin.register(CompanyGroup)
class CompanyGroupAdmin(admin.ModelAdmin):
    list_display = ('name', 'headquarters_country', 'headquarters_city', 'created_at')
    search_fields = ('name', 'headquarters_country', 'headquarters_city')
    list_filter = ('headquarters_country', 'headquarters_city', 'created_at')

@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'industry', 'company_type', 'company_group', 'headquarters_city','status', 'created_at')
    search_fields = ('name', 'industry__name', 'company_group__name', 'headquarters_city')
    list_filter = ('industry', 'company_group', 'headquarters_city', 'created_at')