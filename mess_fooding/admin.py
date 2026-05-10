from django.contrib import admin
from .models import MessFooding, MessFoodingHeader, MessFoodingCredited, MessFoodingDebited


class MessFoodingHeaderInline(admin.TabularInline):
    model = MessFoodingHeader
    extra = 0
    readonly_fields = ('created_at', 'updated_at')


class MessFoodingCreditedInline(admin.TabularInline):
    model = MessFoodingCredited
    extra = 0
    readonly_fields = ('created_at', 'updated_at')


class MessFoodingDebitedInline(admin.TabularInline):
    model = MessFoodingDebited
    extra = 0
    readonly_fields = ('created_at', 'updated_at')


@admin.register(MessFooding)
class MessFoodingAdmin(admin.ModelAdmin):
    list_display = ('id', 'company', 'location', 'created_at', 'updated_at')
    list_filter = ('company', 'location')
    search_fields = ('company__name', 'location__name')
    inlines = [MessFoodingHeaderInline]


@admin.register(MessFoodingHeader)
class MessFoodingHeaderAdmin(admin.ModelAdmin):
    list_display = ('id', 'mess_fooding', 'pay_period', 'created_at', 'updated_at')
    list_filter = ('pay_period',)
    search_fields = ('mess_fooding__company__name', 'pay_period__period_name')
    inlines = [MessFoodingCreditedInline]


@admin.register(MessFoodingCredited)
class MessFoodingCreditedAdmin(admin.ModelAdmin):
    list_display = ('id', 'mess_fooding_header', 'date', 'amount', 'created_at', 'updated_at')
    list_filter = ('date', 'mess_fooding_header__pay_period')
    search_fields = ('mess_fooding_header__pay_period__period_name',)
    inlines = [MessFoodingDebitedInline]


@admin.register(MessFoodingDebited)
class MessFoodingDebitedAdmin(admin.ModelAdmin):
    list_display = ('id', 'employee', 'mess_fooding_credited', 'date', 'amount', 'created_at', 'updated_at')
    list_filter = ('date', 'mess_fooding_credited__mess_fooding_header__pay_period')
    search_fields = ('employee__employee_first_name', 'employee__employee_last_name', 'employee__employee_id')
