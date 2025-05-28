from django.urls import path, include
from .views import PayrollSettingsViewSet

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

# Main URL patterns
urlpatterns = [
    path('payroll-settings/', include(payroll_settings_routes)),
]