from django.urls import path, include
from .views import *

# PayrollSettings routes
payroll_settings_routes = [
    path('fetch-all/', PayrollSettingsViewSet.as_view({'get': 'fetch_all'}), name='payroll-settings-fetch-all'),
    path('<int:pk>/fetch-payroll-settings/', PayrollSettingsViewSet.as_view({'get': 'fetch_payroll_settings'}), name='payroll-settings-fetch'),
    path('fetch-by-company/', PayrollSettingsViewSet.as_view({'get': 'fetch_by_company'}), name='payroll-settings-fetch-by-company'),
    path('create/', PayrollSettingsViewSet.as_view({'post': 'create_payroll_settings'}), name='payroll-settings-create'),
    path('<int:pk>/update/', PayrollSettingsViewSet.as_view({'put': 'update_payroll_settings'}), name='payroll-settings-update'),
    path('<int:pk>/delete/', PayrollSettingsViewSet.as_view({'delete': 'delete_payroll_settings'}), name='payroll-settings-delete'),
    path('frequency-choices/', PayrollSettingsViewSet.as_view({'get': 'get_frequency_choices'}), name='payroll-settings-frequency-choices'),
    path('currency-choices/', PayrollSettingsViewSet.as_view({'get': 'get_currency_choices'}), name='payroll-settings-currency-choices'),
    path('companies-without-settings/', PayrollSettingsViewSet.as_view({'get': 'get_companies_without_settings'}), name='payroll-settings-companies-without'),
    path('<int:pk>/clone/', PayrollSettingsViewSet.as_view({'post': 'clone_settings'}), name='payroll-settings-clone'),
]

# PayPeriod routes
pay_period_routes = [
    path('fetch-all/', PayPeriodViewSet.as_view({'get': 'fetch_all'}), name='pay-period-fetch-all'),
    path('<int:pk>/fetch-pay-period/', PayPeriodViewSet.as_view({'get': 'fetch_pay_period'}), name='pay-period-fetch'),
    path('fetch-by-company/', PayPeriodViewSet.as_view({'get': 'fetch_by_company'}), name='pay-period-fetch-by-company'),
    path('fetch-by-status/', PayPeriodViewSet.as_view({'get': 'fetch_by_status'}), name='pay-period-fetch-by-status'),
    path('create/', PayPeriodViewSet.as_view({'post': 'create_pay_period'}), name='pay-period-create'),
    path('<int:pk>/update/', PayPeriodViewSet.as_view({'put': 'update_pay_period'}), name='pay-period-update'),
    path('<int:pk>/partial-update/', PayPeriodViewSet.as_view({'patch': 'partial_update_pay_period'}), name='pay-period-partial-update'),
    path('<int:pk>/delete/', PayPeriodViewSet.as_view({'delete': 'delete_pay_period'}), name='pay-period-delete'),
    path('<int:pk>/update-status/', PayPeriodViewSet.as_view({'post': 'update_status'}), name='pay-period-update-status'),
    path('status-choices/', PayPeriodViewSet.as_view({'get': 'get_status_choices'}), name='pay-period-status-choices'),
    path('active-periods/', PayPeriodViewSet.as_view({'get': 'get_active_periods'}), name='pay-period-active'),
    path('current-period/', PayPeriodViewSet.as_view({'get': 'get_current_period'}), name='pay-period-current'),
    path('generate-periods/', PayPeriodViewSet.as_view({'post': 'generate_periods'}), name='pay-period-generate'),
    path('bulk-status-update/', PayPeriodViewSet.as_view({'post': 'bulk_status_update'}), name='pay-period-bulk-status-update'),
]

# Main URL patterns
urlpatterns = [
    path('payroll-settings/', include(payroll_settings_routes)),
    path('pay-periods/', include(pay_period_routes)),
]