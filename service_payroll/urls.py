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

# SalaryGrade routes
salary_grade_routes = [
    path('fetch-all/', SalaryGradeViewSet.as_view({'get': 'fetch_all'}), name='salary-grade-fetch-all'),
    path('<int:pk>/fetch-salary-grade/', SalaryGradeViewSet.as_view({'get': 'fetch_salary_grade'}), name='salary-grade-fetch'),
    path('fetch-by-company/', SalaryGradeViewSet.as_view({'get': 'fetch_by_company'}), name='salary-grade-fetch-by-company'),
    path('fetch-active-grades/', SalaryGradeViewSet.as_view({'get': 'fetch_active_grades'}), name='salary-grade-fetch-active'),
    path('fetch-by-salary-range/', SalaryGradeViewSet.as_view({'get': 'fetch_by_salary_range'}), name='salary-grade-fetch-by-range'),
    path('create/', SalaryGradeViewSet.as_view({'post': 'create_salary_grade'}), name='salary-grade-create'),
    path('<int:pk>/update/', SalaryGradeViewSet.as_view({'put': 'update_salary_grade'}), name='salary-grade-update'),
    path('<int:pk>/partial-update/', SalaryGradeViewSet.as_view({'patch': 'partial_update_salary_grade'}), name='salary-grade-partial-update'),
    path('<int:pk>/delete/', SalaryGradeViewSet.as_view({'delete': 'delete_salary_grade'}), name='salary-grade-delete'),
    path('<int:pk>/toggle-status/', SalaryGradeViewSet.as_view({'post': 'toggle_status'}), name='salary-grade-toggle-status'),
    path('bulk-status-update/', SalaryGradeViewSet.as_view({'post': 'bulk_status_update'}), name='salary-grade-bulk-status-update'),
    path('grade-statistics/', SalaryGradeViewSet.as_view({'get': 'get_grade_statistics'}), name='salary-grade-statistics'),
    path('clone-grade/', SalaryGradeViewSet.as_view({'post': 'clone_grade'}), name='salary-grade-clone'),
    path('search-grades/', SalaryGradeViewSet.as_view({'get': 'search_grades'}), name='salary-grade-search'),
]

# AllowanceType routes
allowance_type_routes = [
    # Fetch operations
    path('fetch-all/', AllowanceTypeViewSet.as_view({'get': 'fetch_all'}), name='allowance-type-fetch-all'),
    path('<int:pk>/fetch-allowance-type/', AllowanceTypeViewSet.as_view({'get': 'fetch_allowance_type'}), name='allowance-type-fetch'),
    path('fetch-by-company/', AllowanceTypeViewSet.as_view({'get': 'fetch_by_company'}), name='allowance-type-fetch-by-company'),
    path('fetch-active/', AllowanceTypeViewSet.as_view({'get': 'fetch_active'}), name='allowance-type-fetch-active'),
    
    # Create operations
    path('create/', AllowanceTypeViewSet.as_view({'post': 'create_allowance_type'}), name='allowance-type-create'),
    path('bulk-create/', AllowanceTypeViewSet.as_view({'post': 'bulk_create'}), name='allowance-type-bulk-create'),
    
    # Update operations
    path('<int:pk>/update/', AllowanceTypeViewSet.as_view({'put': 'update_allowance_type'}), name='allowance-type-update'),
    path('<int:pk>/partial-update/', AllowanceTypeViewSet.as_view({'patch': 'partial_update_allowance_type'}), name='allowance-type-partial-update'),
    path('<int:pk>/toggle-status/', AllowanceTypeViewSet.as_view({'patch': 'toggle_active_status'}), name='allowance-type-toggle-status'),
    path('bulk-update-status/', AllowanceTypeViewSet.as_view({'patch': 'bulk_update_status'}), name='allowance-type-bulk-update-status'),
    
    # Delete operations
    path('<int:pk>/delete/', AllowanceTypeViewSet.as_view({'delete': 'delete_allowance_type'}), name='allowance-type-delete'),
]

deduction_type_routes = [
    # Fetch operations
    path('fetch-all/', DeductionTypeViewSet.as_view({'get': 'fetch_all'}), name='deduction-type-fetch-all'),
    path('<int:pk>/fetch-deduction-type/', DeductionTypeViewSet.as_view({'get': 'fetch_deduction_type'}), name='deduction-type-fetch'),
    path('fetch-by-company/', DeductionTypeViewSet.as_view({'get': 'fetch_by_company'}), name='deduction-type-fetch-by-company'),
    path('fetch-active/', DeductionTypeViewSet.as_view({'get': 'fetch_active'}), name='deduction-type-fetch-active'),
    path('fetch-by-category/', DeductionTypeViewSet.as_view({'get': 'fetch_by_category'}), name='deduction-type-fetch-by-category'),
    path('fetch-mandatory/', DeductionTypeViewSet.as_view({'get': 'fetch_mandatory'}), name='deduction-type-fetch-mandatory'),
    
    # Create operations
    path('create/', DeductionTypeViewSet.as_view({'post': 'create_deduction_type'}), name='deduction-type-create'),
    path('bulk-create/', DeductionTypeViewSet.as_view({'post': 'bulk_create'}), name='deduction-type-bulk-create'),
    
    # Update operations
    path('<int:pk>/update/', DeductionTypeViewSet.as_view({'put': 'update_deduction_type'}), name='deduction-type-update'),
    path('<int:pk>/partial-update/', DeductionTypeViewSet.as_view({'patch': 'partial_update_deduction_type'}), name='deduction-type-partial-update'),
    path('<int:pk>/toggle-status/', DeductionTypeViewSet.as_view({'patch': 'toggle_active_status'}), name='deduction-type-toggle-status'),
    path('<int:pk>/toggle-mandatory-status/', DeductionTypeViewSet.as_view({'patch': 'toggle_mandatory_status'}), name='deduction-type-toggle-mandatory-status'),
    path('bulk-update-status/', DeductionTypeViewSet.as_view({'patch': 'bulk_update_status'}), name='deduction-type-bulk-update-status'),
    path('bulk-update-mandatory-status/', DeductionTypeViewSet.as_view({'patch': 'bulk_update_mandatory_status'}), name='deduction-type-bulk-update-mandatory-status'),
    
    # Delete operations
    path('<int:pk>/delete/', DeductionTypeViewSet.as_view({'delete': 'delete_deduction_type'}), name='deduction-type-delete'),
]

# Main URL patterns
urlpatterns = [
    path('payroll-settings/', include(payroll_settings_routes)),
    path('pay-periods/', include(pay_period_routes)),
    path('salary-grades/', include(salary_grade_routes)),
    path('allowance-types/', include(allowance_type_routes)),
    path('deduction-types/', include(deduction_type_routes)),
]