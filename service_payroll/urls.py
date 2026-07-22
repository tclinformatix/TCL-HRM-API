from django.urls import path, include

# PayrollSettings routes
from service_payroll.views.payroll.payroll_settings import PayrollSettingsViewSet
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
from service_payroll.views.payroll.pay_period import PayPeriodViewSet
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
from service_payroll.views.salary.salary_grade import SalaryGradeViewSet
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
from service_payroll.views.allowance.allowance_type import AllowanceTypeViewSet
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

from service_payroll.views.deduction.deduction_type import DeductionTypeViewSet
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

# Salary Structure routes
from service_payroll.views.salary.salary_structure import SalaryStructureViewSet
salary_structure_routes = [
    path('fetch-employees/',SalaryStructureViewSet.as_view({'get':'fetch_all_employees'}),name='fetch-all-employee'),
    path('fetch-all/', SalaryStructureViewSet.as_view({'get': 'fetch_all'}), name='salary-structure-fetch-all'),
    path('<int:pk>/fetch-salary-structure/', SalaryStructureViewSet.as_view({'get': 'fetch_salary_structure'}), name='salary-structure-fetch'),
    path('create/', SalaryStructureViewSet.as_view({'post': 'create_salary_structure'}), name='salary-structure-create'),
    path('<int:pk>/update/', SalaryStructureViewSet.as_view({'put': 'update_salary_structure'}), name='salary-structure-update'),
    path('<int:pk>/delete/', SalaryStructureViewSet.as_view({'delete': 'delete_salary_structure'}), name='salary-structure-delete'),
    path('get-related-data/', SalaryStructureViewSet.as_view({'get': 'get_related_data'}), name='salary-structure-related-data'),
    path('<int:pk>/get-employees/',SalaryStructureViewSet.as_view({'get':'get_salary_structure_employees'}),name='get_salary-structure-employees'),
    path('bulk-assign-employees/',SalaryStructureViewSet.as_view({'post':'bulk_assign_employees_to_structure'}),name='bulk-assign-employees-to-structure'),
    path('bulk-remove-employees/',SalaryStructureViewSet.as_view({'post':'bulk_remove_employees_from_structure'},name='bulk-remove-employees-from-structure'))
]

# Salary Structure Allowance and Deduction Management URLs
from service_payroll.views.salary.salary_structure_allowance_deduction import SalaryStructureAllowanceDeductionViewSet
salary_structure_management_routes = [
    # Allowance Management
    path('structure-allowances/fetch/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'get': 'fetch_structure_allowances'}),name='structure-allowances-fetch'),
    path('structure-allowances/add/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'post': 'add_allowance_to_structure'}),name='structure-allowances-add'),
    path('structure-allowances/remove/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'delete': 'remove_allowance_from_structure'}),name='structure-allowances-remove'),
    path('structure-allowances/bulk-update/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'post': 'bulk_update_allowances'}),name='structure-allowances-bulk-update'), 
    path('structure-allowances/available/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'get': 'get_available_allowances'}),name='structure-allowances-available'),
    
    # Deduction Management
    path('structure-deductions/fetch/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'get': 'fetch_structure_deductions'}),name='structure-deductions-fetch'),
    path('structure-deductions/add/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'post': 'add_deduction_to_structure'}),name='structure-deductions-add'),
    path('structure-deductions/remove/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'delete': 'remove_deduction_from_structure'}),name='structure-deductions-remove'),

    path('structure-deductions/bulk-update/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'post': 'bulk_update_deductions'}),name='structure-deductions-bulk-update'),
    
    path('structure-deductions/available/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'get': 'get_available_deductions'}),name='structure-deductions-available'),
    # Summary and Utility
    path('structure-summary/', 
         SalaryStructureAllowanceDeductionViewSet.as_view({'get': 'get_structure_summary'}),name='structure-summary'),
]

# Advanced Salary Structure Management URLs
from service_payroll.views.salary.salary_structure_advanced import SalaryStructureAdvancedViewSet
salary_structure_advanced_routes = [
    # Structure Operations (Detail actions - require structure ID)
    path('salary-structures/<int:pk>/copy/',SalaryStructureAdvancedViewSet.as_view({'post': 'copy_structure'}), name='salary-structure-copy'),
    path('salary-structures/<int:pk>/calculate-breakdown/',SalaryStructureAdvancedViewSet.as_view({'get': 'calculate_salary_breakdown'}),name='salary-structure-calculate-breakdown'),
    path('salary-structures/<int:pk>/validate/',SalaryStructureAdvancedViewSet.as_view({'get': 'validate_structure'}), name='salary-structure-validate'),
    path('salary-structures/<int:pk>/bulk-update-allowances/',SalaryStructureAdvancedViewSet.as_view({'put': 'bulk_update_allowances'}),name='salary-structure-bulk-update-allowances'),
    path('salary-structures/<int:pk>/bulk-update-deductions/',SalaryStructureAdvancedViewSet.as_view({'put': 'bulk_update_deductions'}),name='salary-structure-bulk-update-deductions'),
    path('salary-structures/<int:pk>/payslip-preview/',SalaryStructureAdvancedViewSet.as_view({'post': 'generate_payslip_preview'}),name='salary-structure-payslip-preview'),

    # List Operations (No structure ID required)
    path('salary-structures/compare/', 
         SalaryStructureAdvancedViewSet.as_view({'post': 'compare_structures'}), 
         name='salary-structures-compare'),
    
    path('salary-structures/company-summary/', 
         SalaryStructureAdvancedViewSet.as_view({'get': 'get_company_structures_summary'}), 
         name='salary-structures-company-summary'),
]

# Employee Salary Structure routes
from service_payroll.views.employee_related.employee_salary_structure import EmployeeSalaryStructureViewSet
employee_salary_structure_routes = [
    path('fetch-all/', EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_all'}), name='employee-salary-structure-fetch-all'),
    path('<int:pk>/fetch-assignment/', EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_assignment'}), name='employee-salary-structure-fetch'),
    path('fetch-by-employee/', EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_by_employee'}), name='employee-salary-structure-by-employee'),
    path('fetch-current-assignment/', EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_current_assignment'}), name='employee-salary-structure-current'),
    path('create/', EmployeeSalaryStructureViewSet.as_view({'post': 'create_assignment'}), name='employee-salary-structure-create'),
    path('<int:pk>/update/', EmployeeSalaryStructureViewSet.as_view({'put': 'update_assignment'}), name='employee-salary-structure-update'),
    path('<int:pk>/delete/', EmployeeSalaryStructureViewSet.as_view({'delete': 'delete_assignment'}), name='employee-salary-structure-delete'),
    path('<int:pk>/deactivate/', EmployeeSalaryStructureViewSet.as_view({'post': 'deactivate_assignment'}), name='employee-salary-structure-deactivate'),
    path('assignment-history/', EmployeeSalaryStructureViewSet.as_view({'get': 'get_assignment_history'}), name='employee-salary-structure-history'),
    path('related-data/', EmployeeSalaryStructureViewSet.as_view({'get': 'get_related_data'}), name='employee-salary-structure-related-data'),
]

# Employee Allowance routes
from service_payroll.views.employee_related.employee_allowance import EmployeeAllowanceViewSet
employee_allowance_routes = [
    path('fetch-all/', EmployeeAllowanceViewSet.as_view({'get': 'fetch_all'}), name='employee-allowance-fetch-all'),
    path('<int:pk>/fetch-allowance/', EmployeeAllowanceViewSet.as_view({'get': 'fetch_allowance'}), name='employee-allowance-fetch'),
    path('fetch-by-employee/', EmployeeAllowanceViewSet.as_view({'get': 'fetch_by_employee'}), name='employee-allowance-by-employee'),
    path('create/', EmployeeAllowanceViewSet.as_view({'post': 'create_allowance'}), name='employee-allowance-create'),
    path('<int:pk>/update/', EmployeeAllowanceViewSet.as_view({'put': 'update_allowance'}), name='employee-allowance-update'),
    path('<int:pk>/delete/', EmployeeAllowanceViewSet.as_view({'delete': 'delete_allowance'}), name='employee-allowance-delete'),
    path('bulk-create/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_create_allowances'}), name='employee-allowance-bulk-create'),
    path('allowance-types/', EmployeeAllowanceViewSet.as_view({'get': 'get_allowance_types'}), name='employee-allowance-types'),
    path('download-template/', EmployeeAllowanceViewSet.as_view({'get': 'download_template_file'}), name='download-template-file'),
    path('bulk-create-from-excel/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_add_allowances'}), name='bulk-add-allowances'),
]

# Employee Deduction routes
from service_payroll.views.employee_related.employee_deduction import EmployeeDeductionViewSet
employee_deduction_routes = [
    path('fetch-all/', EmployeeDeductionViewSet.as_view({'get': 'fetch_all'}), name='employee-deduction-fetch-all'),
    path('<int:pk>/fetch-deduction/', EmployeeDeductionViewSet.as_view({'get': 'fetch_deduction'}), name='employee-deduction-fetch'),
    path('fetch-by-employee/', EmployeeDeductionViewSet.as_view({'get': 'fetch_by_employee'}), name='employee-deduction-by-employee'),
    path('create/', EmployeeDeductionViewSet.as_view({'post': 'create_deduction'}), name='employee-deduction-create'),
    path('<int:pk>/update/', EmployeeDeductionViewSet.as_view({'put': 'update_deduction'}), name='employee-deduction-update'),
    path('<int:pk>/delete/', EmployeeDeductionViewSet.as_view({'delete': 'delete_deduction'}), name='employee-deduction-delete'),
    path('bulk-create/', EmployeeDeductionViewSet.as_view({'post': 'bulk_create_deductions'}), name='employee-deduction-bulk-create'),
    path('deduction-types/', EmployeeDeductionViewSet.as_view({'get': 'get_deduction_types'}), name='employee-deduction-types'),
    path('download-template/', EmployeeDeductionViewSet.as_view({'get': 'download_template_file'}), name='download-template-file'),
    path('bulk-create-from-excel/', EmployeeDeductionViewSet.as_view({'post': 'bulk_add_deductions'}), name='bulk-add-deductions'),
]

# Employee Salary Management routes (Advanced operations)
from service_payroll.views.employee_related.employee_salary_management import EmployeeSalaryManagementViewSet
employee_salary_management_routes = [
    path('salary-breakdown/', EmployeeSalaryManagementViewSet.as_view({'get': 'get_employee_salary_breakdown'}), name='employee-salary-breakdown'),
    path('employees-without-structure/', EmployeeSalaryManagementViewSet.as_view({'get': 'get_employees_without_salary_structure'}), name='employees-without-salary-structure'),
    path('bulk-assign-structure/', EmployeeSalaryManagementViewSet.as_view({'post': 'assign_salary_structure_to_employees'}), name='bulk-assign-salary-structure'),
]

# Tax Bracket routes
from service_payroll.views.tax_bracket.tax_bracket import TaxBracketViewSet
tax_bracket_routes = [
    # Basic CRUD operations
    path('fetch-all/', TaxBracketViewSet.as_view({'get': 'fetch_all'}), name='tax-bracket-fetch-all'),
    path('<int:pk>/fetch-tax-bracket/', TaxBracketViewSet.as_view({'get': 'fetch_tax_bracket'}), name='tax-bracket-fetch'),
    path('create/', TaxBracketViewSet.as_view({'post': 'create_tax_bracket'}), name='tax-bracket-create'),
    path('<int:pk>/update/', TaxBracketViewSet.as_view({'put': 'update_tax_bracket'}), name='tax-bracket-update'),
    path('<int:pk>/delete/', TaxBracketViewSet.as_view({'delete': 'delete_tax_bracket'}), name='tax-bracket-delete'),
    
    # Additional operations
    path('<int:pk>/toggle-status/', TaxBracketViewSet.as_view({'patch': 'toggle_active_status'}), name='tax-bracket-toggle-status'),
    path('company-tax-brackets/', TaxBracketViewSet.as_view({'get': 'fetch_company_tax_brackets'}), name='tax-bracket-by-company'),
    path('bulk-create/', TaxBracketViewSet.as_view({'post': 'bulk_create_tax_brackets'}), name='tax-bracket-bulk-create'),
]

# Overtime Type routes
from service_payroll.views.overtime.overtime_type import OvertimeTypeViewSet
overtime_type_routes = [
    path('fetch-all/', OvertimeTypeViewSet.as_view({'get': 'fetch_all'}), name='overtime-type-fetch-all'),
    path('<int:pk>/fetch-overtime-type/', OvertimeTypeViewSet.as_view({'get': 'fetch_overtime_type'}), name='overtime-type-fetch'),
    path('create/', OvertimeTypeViewSet.as_view({'post': 'create_overtime_type'}), name='overtime-type-create'),
    path('<int:pk>/update/', OvertimeTypeViewSet.as_view({'put': 'update_overtime_type'}), name='overtime-type-update'),
    path('<int:pk>/delete/', OvertimeTypeViewSet.as_view({'delete': 'delete_overtime_type'}), name='overtime-type-delete'),
    path('<int:pk>/toggle-active/', OvertimeTypeViewSet.as_view({'patch': 'toggle_active'}), name='overtime-type-toggle-active'),
]

# Overtime Record routes
from service_payroll.views.overtime.overtime_record import OvertimeRecordViewSet
overtime_record_routes = [
    path('fetch-all/', OvertimeRecordViewSet.as_view({'get': 'fetch_all'}), name='overtime-record-fetch-all'),
    path('<int:pk>/fetch-overtime-record/', OvertimeRecordViewSet.as_view({'get': 'fetch_overtime_record'}), name='overtime-record-fetch'),
    path('create/', OvertimeRecordViewSet.as_view({'post': 'create_overtime_record'}), name='overtime-record-create'),
    path('<int:pk>/update/', OvertimeRecordViewSet.as_view({'put': 'update_overtime_record'}), name='overtime-record-update'),
    path('<int:pk>/delete/', OvertimeRecordViewSet.as_view({'delete': 'delete_overtime_record'}), name='overtime-record-delete'),
    path('<int:pk>/approve/', OvertimeRecordViewSet.as_view({'patch': 'approve_overtime'}), name='overtime-record-approve'),
    path('pending-approvals/', OvertimeRecordViewSet.as_view({'get': 'pending_approvals'}), name='overtime-record-pending-approvals'),
    path('employee-summary/', OvertimeRecordViewSet.as_view({'get': 'employee_overtime_summary'}), name='overtime-record-employee-summary'),
]

# Bonus Type routes
from service_payroll.views.bonus.bonus_type import BonusTypeViewSet
bonus_type_routes = [
    path('fetch-all/', BonusTypeViewSet.as_view({'get': 'fetch_all'}), name='bonus-type-fetch-all'),
    path('<int:pk>/fetch-bonus-type/', BonusTypeViewSet.as_view({'get': 'fetch_bonus_type'}), name='bonus-type-fetch'),
    path('fetch-by-company/', BonusTypeViewSet.as_view({'get': 'fetch_by_company'}), name='bonus-type-fetch-by-company'),
    path('create/', BonusTypeViewSet.as_view({'post': 'create_bonus_type'}), name='bonus-type-create'),
    path('<int:pk>/update/', BonusTypeViewSet.as_view({'put': 'update_bonus_type'}), name='bonus-type-update'),
    path('<int:pk>/delete/', BonusTypeViewSet.as_view({'delete': 'delete_bonus_type'}), name='bonus-type-delete'),
    path('<int:pk>/toggle-active/', BonusTypeViewSet.as_view({'patch': 'toggle_active_status'}), name='bonus-type-toggle-active'),
]

# Bonus Record routes
from service_payroll.views.bonus.bonus_record import BonusRecordViewSet
bonus_record_routes = [
    path('fetch-all/', BonusRecordViewSet.as_view({'get': 'fetch_all'}), name='bonus-record-fetch-all'),
    path('fetch-bonus-amount/', BonusRecordViewSet.as_view({'get': 'fetch_bonus_amount'}), name='bonus-record-fetch-bonus-amount'),
    path('<int:pk>/fetch-bonus-record/', BonusRecordViewSet.as_view({'get': 'fetch_bonus_record'}), name='bonus-record-fetch'),
    path('fetch-by-employee/', BonusRecordViewSet.as_view({'get': 'fetch_by_employee'}), name='bonus-record-fetch-by-employee'),
    path('fetch-by-status/', BonusRecordViewSet.as_view({'get': 'fetch_by_status'}), name='bonus-record-fetch-by-status'),
    path('fetch-pending-approvals/', BonusRecordViewSet.as_view({'get': 'fetch_pending_approvals'}), name='bonus-record-pending-approvals'),
    path('create/', BonusRecordViewSet.as_view({'post': 'create_bonus_record'}), name='bonus-record-create'),
    path('<int:pk>/update/', BonusRecordViewSet.as_view({'put': 'update_bonus_record'}), name='bonus-record-update'),
    path('<int:pk>/approve/', BonusRecordViewSet.as_view({'patch': 'approve_bonus'}), name='bonus-record-approve'),
    path('<int:pk>/reject/', BonusRecordViewSet.as_view({'patch': 'reject_bonus'}), name='bonus-record-reject'),
    path('<int:pk>/mark-as-paid/', BonusRecordViewSet.as_view({'patch': 'mark_as_paid'}), name='bonus-record-mark-paid'),
    path('<int:pk>/delete/', BonusRecordViewSet.as_view({'delete': 'delete_bonus_record'}), name='bonus-record-delete'),
    path('download-template/', BonusRecordViewSet.as_view({'get': 'download_template_file'}), name='bonus-record-download-template'),
    path('bulk-add-bonus-records/', BonusRecordViewSet.as_view({'post': 'bulk_add_bonus_records'}), name='bonus-record-bulk-add'),
]

# Loan Type routes
from service_payroll.views.loan.loan_type import LoanTypeViewSet
loan_type_routes = [
    path('fetch-all/', LoanTypeViewSet.as_view({'get': 'fetch_all'}), name='loan-type-fetch-all'),
    path('<int:pk>/fetch-loan-type/', LoanTypeViewSet.as_view({'get': 'fetch_loan_type'}), name='loan-type-fetch'),
    path('fetch-by-company/', LoanTypeViewSet.as_view({'get': 'fetch_by_company'}), name='loan-type-fetch-by-company'),
    path('create/', LoanTypeViewSet.as_view({'post': 'create_loan_type'}), name='loan-type-create'),
    path('<int:pk>/update/', LoanTypeViewSet.as_view({'put': 'update_loan_type'}), name='loan-type-update'),
    path('<int:pk>/delete/', LoanTypeViewSet.as_view({'delete': 'delete_loan_type'}), name='loan-type-delete'),
]

# Employee Loan routes
# from service_payroll.views.employee_related.employee_loan import EmployeeLoanViewSet
# from service_payroll.views.employee_related.my_loan import MyLoanViewSet
# employee_loan_routes = [
#     # Reviewer/Admin loan management
#     path('utils/',EmployeeLoanViewSet.as_view({'get':'fetch_utils'}),name='fetch-utils'),
#     path('fetch-all/', EmployeeLoanViewSet.as_view({'get': 'fetch_all'}), name='employee-loan-fetch-all'),
#     path('pending-for-review/', EmployeeLoanViewSet.as_view({'get': 'pending_for_review'}), name='employee-loan-pending-review'),
#     path('<int:pk>/fetch-loan/', EmployeeLoanViewSet.as_view({'get': 'fetch_loan'}), name='employee-loan-fetch'),
#     path('<int:pk>/fetch-loan-detail/', EmployeeLoanViewSet.as_view({'get': 'fetch_loan_detail'}), name='employee-loan-fetch-detail'),
#     path('<int:pk>/approve/', EmployeeLoanViewSet.as_view({'post': 'approve_loan'}), name='employee-loan-approve'),
#     path('<int:pk>/reject/', EmployeeLoanViewSet.as_view({'post': 'reject_loan'}), name='employee-loan-reject'),
#     path('<int:pk>/activate/', EmployeeLoanViewSet.as_view({'post': 'activate_loan'}), name='employee-loan-activate'),
#     path('create/', EmployeeLoanViewSet.as_view({'post': 'create_loan'}), name='create-loan'),
#     path('<int:pk>/update/', EmployeeLoanViewSet.as_view({'put': 'update_loan'}), name='update-loan'),
#     path('<int:pk>/delete/', EmployeeLoanViewSet.as_view({'delete': 'delete_loan'}), name='delete-loan'),
#     path('bulk-approve/', EmployeeLoanViewSet.as_view({'post': 'bulk_approve'}), name='employee-loan-bulk-approve'),
#     path('bulk-reject/', EmployeeLoanViewSet.as_view({'post': 'bulk_reject'}), name='employee-loan-bulk-reject'),
#     path('review-dashboard/', EmployeeLoanViewSet.as_view({'get': 'review_dashboard'}), name='employee-loan-review-dashboard'),
#     path('summary/', EmployeeLoanViewSet.as_view({'get': 'loan_summary'}), name='employee-loan-summary'),
#     path('download-template/', EmployeeLoanViewSet.as_view({'get': 'download_loan_template'}), name='download-loan-template'),
#     path('upload-bulk-loans/', EmployeeLoanViewSet.as_view({'post': 'upload_bulk_loans'}), name='upload-bulk-loans'),
#     path('export-pdf/', EmployeeLoanViewSet.as_view({'get': 'export_loans_pdf'}),name='export-loans-pdf'),
#     path('export-excel/', EmployeeLoanViewSet.as_view({'get': 'export_loans_excel'}),name='export-loans-excel'),
#     path('export-employee-loan-periods/',EmployeeLoanViewSet.as_view({'get':'export_employee_loan_period_details'}),name='export-employee-loan-period-details'),

#     # Employee loan requests (My Loans)
#     path('my-loans/', MyLoanViewSet.as_view({'get': 'my_loans'}), name='my-loans'),
#     path('loan-type-eligibility/', MyLoanViewSet.as_view({'get': 'loan_type_eligibility'}), name='loan-type-eligibility'),
#     path('loan-details-table/', MyLoanViewSet.as_view({'get': 'loan_details_table'}), name='loan-details-table'),
#     path('my-pending-requests/', MyLoanViewSet.as_view({'get': 'pending_requests'}), name='my-pending-requests'),
#     path('available-loan-types/', MyLoanViewSet.as_view({'get': 'available_loan_types'}), name='available-loan-types'),
#     path('request-loan/', MyLoanViewSet.as_view({'post': 'request_loan'}), name='request-loan'),
#     path('<int:pk>/update-loan-request/', MyLoanViewSet.as_view({'put': 'update_loan_request'}), name='update-loan-request'),
#     path('<int:pk>/cancel-loan-request/', MyLoanViewSet.as_view({'delete': 'cancel_loan_request'}), name='cancel-loan-request'),
#     path('my-loan-summary/', MyLoanViewSet.as_view({'get': 'loan_summary'}), name='my-loan-summary'),
# ]

# Loan Repayment routes
from service_payroll.views.loan.loan_repayment import LoanRepaymentViewSet
loan_repayment_routes = [
    path('fetch-all/', LoanRepaymentViewSet.as_view({'get': 'fetch_all'}), name='loan-repayment-fetch-all'),
    path('<int:pk>/fetch-repayment/', LoanRepaymentViewSet.as_view({'get': 'fetch_repayment'}), name='loan-repayment-fetch'),
    path('fetch-by-loan/', LoanRepaymentViewSet.as_view({'get': 'fetch_by_loan'}), name='loan-repayment-fetch-by-loan'),
    path('create/', LoanRepaymentViewSet.as_view({'post': 'create_repayment'}), name='loan-repayment-create'),
    path('<int:pk>/update/', LoanRepaymentViewSet.as_view({'put': 'update_repayment'}), name='loan-repayment-update'),
    path('<int:pk>/delete/', LoanRepaymentViewSet.as_view({'delete': 'delete_repayment'}), name='loan-repayment-delete'),
]

# Loan Analytics routes
from service_payroll.views.loan.loan_analytics import LoanAnalyticsViewSet
loan_analytics_routes = [
    path('portfolio-summary/', LoanAnalyticsViewSet.as_view({'get': 'portfolio_summary'}), name='loan-analytics-portfolio'),
    path('disbursement-trend/', LoanAnalyticsViewSet.as_view({'get': 'disbursement_trend'}), name='loan-analytics-disbursement'),
    path('repayment-performance/', LoanAnalyticsViewSet.as_view({'get': 'repayment_performance'}), name='loan-analytics-repayment'),
    path('loan-type-analysis/', LoanAnalyticsViewSet.as_view({'get': 'loan_type_analysis'}), name='loan-analytics-types'),
    path('overdue-payments/', LoanAnalyticsViewSet.as_view({'get': 'overdue_payments'}), name='loan-analytics-overdue'),
    path('monthly-collections/', LoanAnalyticsViewSet.as_view({'get': 'monthly_collections'}), name='loan-analytics-collections'),
    path('employee-summary/', LoanAnalyticsViewSet.as_view({'get': 'employee_loan_summary'}), name='loan-analytics-employee'),
]

# Loan Calculator routes
from service_payroll.views.loan.loan_calculator import LoanCalculatorViewSet
loan_calculator_routes = [
    path('calculate-installment/', LoanCalculatorViewSet.as_view({'post': 'calculate_installment'}), name='loan-calc-installment'),
    path('generate-schedule/', LoanCalculatorViewSet.as_view({'post': 'generate_amortization_schedule'}), name='loan-calc-schedule'),
    path('<int:pk>/early-settlement/', LoanCalculatorViewSet.as_view({'post': 'calculate_early_settlement'}), name='loan-calc-settlement'),
    path('check-eligibility/', LoanCalculatorViewSet.as_view({'post': 'check_eligibility'}), name='loan-calc-eligibility'),
]

# Loan Reporting routes
from service_payroll.views.loan.loan_reporting import LoanReportingViewSet
loan_reporting_routes = [
    path('detailed-report/', LoanReportingViewSet.as_view({'get': 'detailed_loan_report'}), name='loan-report-detailed'),
    path('schedule-report/', LoanReportingViewSet.as_view({'get': 'repayment_schedule_report'}), name='loan-report-schedule'),
]
# from service_payroll.views.loan.loan_approval import LoanApprovalViewSet
# loan_approval_routes = [

#     path('pending-requests/',LoanApprovalViewSet.as_view({'get':'pending_requests'}),name='pending-requests'),
#     path('<int:pk>/approve-loan/',LoanApprovalViewSet.as_view({'post':'approve_loan'}),name='approve-loan'),
#     path('<int:pk>/reject-loan/',LoanApprovalViewSet.as_view({'post':'reject_loan'}),name='reject-loan'),
#     path('<int:pk>/request-more-info/',LoanApprovalViewSet.as_view({'post':'request_more_info'}),name='request-more-info'),
#     path('bulk-approve/',LoanApprovalViewSet.as_view({'post':'bulk_approve'}),name='bulk-approve'),
#     path('bulk-reject/',LoanApprovalViewSet.as_view({'post':'bulk_reject'}),name='bulk-reject'),
#     path('approval-dashboard/',LoanApprovalViewSet.as_view({'get':'approval_dashboard'}),name='approval-dashboard'),
#     path('my-approvals/',LoanApprovalViewSet.as_view({'get':'my_approvals'}),name='my-approvals'),
#     path('<int:pk>/delegate-approval/',LoanApprovalViewSet.as_view({'post':'delegate_approval'}),name='delegate-approval')
# ]

# Salary Advance routes
from service_payroll.views.salary.salary_advance.salary_advance_viewset import SalaryAdvanceViewSet
from service_payroll.views.salary.salary_advance.salary_advance_signatory_viewset import SalaryAdvanceSignatoryLayerViewset
from service_payroll.views.salary.salary_advance.salary_advance_approval_viewset import SalaryAdvanceApprovalViewset
from service_payroll.views.salary.salary_advance.salary_advance_employee_viewset import EmployeeSalaryAdvanceViewSet
from service_payroll.views.salary.salary_advance.salary_advance_settings_viewset import SalaryAdvanceSettingsViewset
salary_advance_routes = [

    #employee
    path('employee/fetch-all/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_all'}),name='fetch-all'),
    path('employee/fetch-employee-utils/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_employee_utils'}),name='fetch-employee-utils'),
    path('employee/<int:pk>/fetch_advance/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_advance'}),name='fetch-advance'),
    path('employee/fetch-employee-salary-advance/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_employee_salary_advance'}),name='fetch-employee-salary-advance'),
    path('employee/create/',EmployeeSalaryAdvanceViewSet.as_view({'post':'create_advance'}),name='create-advance'),
    path('employee/<int:pk>/update/',EmployeeSalaryAdvanceViewSet.as_view({'put':'update_advance'}),name='update-advance'),
    path('employee/<int:pk>/delete/',EmployeeSalaryAdvanceViewSet.as_view({'delete':'delete_advance'}),name='delete-advance'),

    #settings
    path('settings/utils/',SalaryAdvanceSettingsViewset.as_view({'get':'fetch_utils'}),name='fetch-utils'),
    path('settings/',SalaryAdvanceSettingsViewset.as_view({'get':'fetch_salary_advance_settings'}),name='fetch-salary-advance-settings'),
    path('settings/create/',SalaryAdvanceSettingsViewset.as_view({'post':'create_salary_advance_settings'}),name='create-salary-advance-settings'),
    path('settings/<int:pk>/update/',SalaryAdvanceSettingsViewset.as_view({'patch':'update_salary_advance_settings'}),name='update-salary-advance-settings'),
    path('settings/<int:pk>/delete/',SalaryAdvanceSettingsViewset.as_view({'delete':'delete_salary_advance_settings'}),name='delete-salary-advance-settings'),
    path('settings/<int:pk>/history/',SalaryAdvanceSettingsViewset.as_view({'get':'get_salary_advance_settings_history'}),name='get-salary-advance-settings-history'),
    path('settings/history/',SalaryAdvanceSettingsViewset.as_view({'get':'get_salary_advance_settings_model_history'}),name='get-salary-advance-settings-model-history'),

    #signatories
    path('signatory/fetch-utils/',SalaryAdvanceSignatoryLayerViewset.as_view({'get':'fetch_utils'}),name='fetch-utils'),
    path('signatory/fetch-all/',SalaryAdvanceSignatoryLayerViewset.as_view({'get':'get_all_signatory_layers'}),name='get-all-signatory-layers'),
    path('signatory/<int:pk>/',SalaryAdvanceSignatoryLayerViewset.as_view({'get':'get_individual_signatory_layer'}),name='get-individual-signatory-layer'),
    path('signatory/create/',SalaryAdvanceSignatoryLayerViewset.as_view({'post':'create_salary_advance_signatory_layer'}),name='create-salary-advance-signatory-layer'),
    path('signatory/<int:pk>/update/',SalaryAdvanceSignatoryLayerViewset.as_view({'patch':'update_salary_advance_signatory_layer'}),name='update-salary-advance-signatory-layer'),
    path('signatory/<int:pk>/delete/',SalaryAdvanceSignatoryLayerViewset.as_view({'delete':'delete_salary_advance_signatory_layer'}),name='delete-salary-advance-signatory-layer'),
    path('signatory/<int:pk>/history/',SalaryAdvanceSignatoryLayerViewset.as_view({'get':'get_salary_advance_signatory_layer_history'}),name='get-salary-advance-signatory-layer-history'),
    path('signatory/history/',SalaryAdvanceSignatoryLayerViewset.as_view({'get':'get_salary_advance_signatory_layer_model_history'}),name='get-salary-advance-signatory-layer-model-history'),


    # Basic CRUD operations
    path('utils/',SalaryAdvanceViewSet.as_view({'get':'fetch_utils'}),name='fetch-utils'),
    path('fetch-all/', SalaryAdvanceViewSet.as_view({'get': 'fetch_all'}), name='salary-advance-fetch-all'),
    path('<int:pk>/fetch-advance/', SalaryAdvanceViewSet.as_view({'get': 'fetch_advance'}),name='salary-advance-fetch'),
    path('create/', SalaryAdvanceViewSet.as_view({'post': 'create_advance'}), name='salary-advance-create'),
    path('<int:pk>/update/', SalaryAdvanceViewSet.as_view({'put': 'update_advance'}), name='salary-advance-update'),
    path('<int:pk>/delete/', SalaryAdvanceViewSet.as_view({'delete': 'delete_advance'}), name='salary-advance-delete'),
    path('<int:pk>/approve/',SalaryAdvanceApprovalViewset.as_view({'post':'approve'}),name='approve'),
    path('<int:pk>/reject/',SalaryAdvanceApprovalViewset.as_view({'post':'reject'}),name='reject'),
    path('<int:pk>/override/',SalaryAdvanceApprovalViewset.as_view({'post':'override'}),name='override'),
    path('<int:pk>/mark-paid/', SalaryAdvanceViewSet.as_view({'post': 'mark_paid'}), name='salary-advance-mark-paid'),
    path('<int:pk>/history/',SalaryAdvanceViewSet.as_view({'get':'get_salary_advance_history'}),name='get-salary-advance-history'),
    path('history/',SalaryAdvanceViewSet.as_view({'get':'get_salary_advance_model_history'}),name='get-salary-advance-model-history'),

    # path('salary-table/', SalaryAdvanceViewSet.as_view({'get': 'advance_salary_table'}), name='advance_salary-table'),
    # path('export-pdf/', SalaryAdvanceViewSet.as_view({'get': 'export_advances_pdf'}), name='export-advances-pdf'),
    # path('export-excel/',SalaryAdvanceViewSet.as_view({'get': 'export_advances_excel'}), name='export-advances-excel'),
    # path('export-periodic-report/',SalaryAdvanceViewSet.as_view({'get':'export_employee_advance_period_details'}),name='export-employee-advance-period-details'),
    # path('<int:pk>/export-signatory-details/',SalaryAdvanceViewSet.as_view({'get':'export_salary_advance_signatory_details'}),name='export-salary-advance-signatory-details'),
    # Approval workflow operations
    # path('fetch-request/',SalaryAdvanceApprovalViewset.as_view({'get':'fetch_signatory_requests'}),name='fetch-signatory-requests'),
    # path('<int:pk>/fetch-request/',SalaryAdvanceApprovalViewset.as_view({'get':'fetch_request'}),name='fetch-request'),
    # path('can-override/',SalaryAdvanceApprovalViewset.as_view({'get':'fetch_can_override'}),name='fetch-can-override'),
    # path('<int:pk>/can-update/',SalaryAdvanceApprovalViewset.as_view({'get':'can_update'}),name='can-update'),
    # path('<int:pk>/update-in-signatory/',SalaryAdvanceApprovalViewset.as_view({'put':'update_salary_advance_in_signatory'}),name='update-salary-advance-in-signatory'),
    # path('<int:pk>/can-approve-or-reject/',SalaryAdvanceApprovalViewset.as_view({'get':'can_approve_or_reject'}),name='can-approve-or-reject'),
    # Recovery operations
    # path('<int:pk>/record-recovery/', SalaryAdvanceViewSet.as_view({'post': 'record_recovery'}),name='salary-advance-record-recovery'),

    # Reporting and statistics
    # path('statistics/', SalaryAdvanceViewSet.as_view({'get': 'get_statistics'}), name='salary-advance-statistics'),
    # path('pending-recoveries/', SalaryAdvanceViewSet.as_view({'get': 'pending_recoveries'}),name='salary-advance-pending-recoveries'),
]

# PayrollRun routes
from service_payroll.views.payroll.payroll_run import PayrollRunViewSet
payroll_run_routes = [
    # Basic CRUD operations
    path('fetch-all/', PayrollRunViewSet.as_view({'get': 'fetch_all'}), name='payroll-run-fetch-all'),
    path('fetch-payroll-employees/',PayrollRunViewSet.as_view({'get':'fetch_payroll_employees'}),name='fetch-payroll-employees'),
    path('fetch-employees-with-loans/',PayrollRunViewSet.as_view({'get':'fetch_employees_with_loan'}),name='fetch-employee-with-loans'),
    path('<int:pk>/fetch-payroll-run/', PayrollRunViewSet.as_view({'get': 'fetch_payroll_run'}),name='payroll-run-fetch'),
    path('create/', PayrollRunViewSet.as_view({'post': 'create_payroll_run'}), name='payroll-run-create'),
    path('verify/', PayrollRunViewSet.as_view({'post': 'verify_payroll_run'}), name='verify-payroll-run'),
    path('<int:pk>/update/', PayrollRunViewSet.as_view({'put': 'update_payroll_run'}), name='payroll-run-update'),
    path('<int:pk>/delete/', PayrollRunViewSet.as_view({'delete': 'delete_payroll_run'}), name='payroll-run-delete'),

    # Payroll processing operations
    path('<int:pk>/calculate/', PayrollRunViewSet.as_view({'post': 'calculate_payroll'}), name='payroll-run-calculate'),
    path('<int:pk>/finalize/', PayrollRunViewSet.as_view({'post': 'finalize_payroll'}), name='payroll-run-finalize'),
    path('<int:pk>/mark-paid/', PayrollRunViewSet.as_view({'post': 'mark_as_paid'}), name='payroll-run-mark-paid'),

    # Summary and reporting
    path('<int:pk>/summary/', PayrollRunViewSet.as_view({'get': 'get_payroll_summary'}), name='payroll-run-summary'),

    # Bulk operations
    path('bulk-action/', PayrollRunViewSet.as_view({'post': 'bulk_action'}), name='payroll-run-bulk-action'),
    path('export-payroll/',PayrollRunViewSet.as_view({'get':'export_payroll_run'}),name='export_payroll_run'),
    path('export-main-report/',PayrollRunViewSet.as_view({'get':'export_main_report'}),name='export-main-report'),
    path('export-location-reports/',PayrollRunViewSet.as_view({'get':'export_location_reports'}),name='export-location-reports'),
    path('get-tax-report-by-location/',PayrollRunViewSet.as_view({'get':'get_tax_report_by_location'}),name='get-tax-report-by-location'),
    path('compare-payroll-runs/',PayrollRunViewSet.as_view({'get':'compare_payroll_runs'}),name='compare-payroll-runs'),

    # export payroll doc 
    path('export-payroll-doc/',PayrollRunViewSet.as_view({'get':'export_payroll_doc'}),name='export-payroll-doc'),
    path('export-my-payroll-doc/',PayrollRunViewSet.as_view({'get':'export_my_payroll_doc'}),name='export-my-payroll-doc'),
    path('export-payroll-batch-doc/',PayrollRunViewSet.as_view({'get':'export_payroll_batch_doc'}),name='export-payroll-batch-doc'),
]

# PayrollRecord routes
from service_payroll.views.payroll.payroll_record import PayrollRecordViewSet
payroll_record_routes = [
    # Basic CRUD operations
    path('fetch-all/', PayrollRecordViewSet.as_view({'get': 'fetch_all'}), name='payroll-record-fetch-all'),
    path('<int:pk>/fetch-payroll-record/', PayrollRecordViewSet.as_view({'get': 'fetch_payroll_record'}),name='payroll-record-fetch'),
    path('update/', PayrollRecordViewSet.as_view({'put': 'update_payroll_record'}),name='payroll-record-update'),
    path('<int:pk>/update/individual/', PayrollRecordViewSet.as_view({'put': 'update_payroll_record_individual'}),name='update_payroll_record_individual'),
    path('export-template/', PayrollRecordViewSet.as_view({'get': 'export_template'}), name='export-template'),
    path('bulk-update/', PayrollRecordViewSet.as_view({'post': 'bulk_update_from_excel'}), name='bulk-update-from-excel'),
]

# PaymentMethod routes
from service_payroll.views.payroll.payment_method import PaymentMethodViewSet
payment_method_routes = [
    # Basic CRUD operations
    path('fetch-all/', PaymentMethodViewSet.as_view({'get': 'fetch_all'}), name='payment-method-fetch-all'),
    path('<int:pk>/fetch-payment-method/', PaymentMethodViewSet.as_view({'get': 'fetch_payment_method'}), name='payment-method-fetch'),
    path('create/', PaymentMethodViewSet.as_view({'post': 'create_payment_method'}), name='payment-method-create'),
    path('<int:pk>/update/', PaymentMethodViewSet.as_view({'put': 'update_payment_method'}),name='payment-method-update'),
    path('<int:pk>/delete/', PaymentMethodViewSet.as_view({'delete': 'delete_payment_method'}),name='payment-method-delete'),

    # Special operations
    path('<int:pk>/set-primary/', PaymentMethodViewSet.as_view({'post': 'set_as_primary'}),name='payment-method-set-primary'),
]

from service_payroll.views.payroll.payroll_signatory_layers import PayrollSignatoryLayerViewSet
payroll_signatory_layer = [
    path('fetch-all/',PayrollSignatoryLayerViewSet.as_view({'get':'fetch_all'},name='fetch-all')),
    path('<int:pk>/fetch-signatory-layer/',PayrollSignatoryLayerViewSet.as_view({'get':'fetch_signatory_layer'}),name='fetch-signatory-layer'),
    path('create/',PayrollSignatoryLayerViewSet.as_view({'post':'create_payroll_signatory_layer'}),name='create-payroll-signatory-layer'),
    path('<int:pk>/update/',PayrollSignatoryLayerViewSet.as_view({'put':'update_payroll_signatory_layer'}),name='update-payroll-signatory-layer'),
    path('<int:pk>/delete/',PayrollSignatoryLayerViewSet.as_view({'delete':'delete_payroll_signatory_layer'}),name='delete-payroll-signatory-layer')

]

from service_payroll.views.payroll.payroll_approval import PayrollApprovalViewSet
payroll_approval = [

    path('fetch-all-approval-status/',PayrollApprovalViewSet.as_view({'get':'fetch_all_payroll_approval_status'}),name='fetch-all-payroll-approval-status'),
    path('fetch-all/',PayrollApprovalViewSet.as_view({'get':'fetch_all'},name='fetch-all')),
    path('<int:pk>/fetch-approval/',PayrollApprovalViewSet.as_view({'get':'fetch_approval'}),name='fetch-approval'),
    path('<int:pk>/approve/',PayrollApprovalViewSet.as_view({'post':'approve'}),name='approve'),
    path('<int:pk>/reject/',PayrollApprovalViewSet.as_view({'post':'reject'}),name='reject')
]

from service_payroll.views.tax.tax_viewset import TaxViewSet
tax_routes=[
    path('fetch-all/',TaxViewSet.as_view({'get':'fetch_all'}),name='fetch-all'),
    path('fiscal-year-summary/',TaxViewSet.as_view({'get':'fiscal_year_summary'}),name='fiscal-year-summary'),
    path('<int:pk>/payroll-run-summary/',TaxViewSet.as_view({'get':'payroll_run_summary'}),name='payroll-run-summary'),
    path('employee-with-tax/',TaxViewSet.as_view({'get':'employees_with_tax'}),name='employees-with-tax'),
    path('employee-tax-details/',TaxViewSet.as_view({'get':'employee_tax_details'}),name='employee-tax-details'),

    path('export-fiscal-year-summary/',TaxViewSet.as_view({'get':'export_fiscal_year_summary'}), name='export-fiscal-year-summary'),
    path('<int:pk>/export-payroll-run-summary/',TaxViewSet.as_view({'get':'export_payroll_run_summary'}), name='export-payroll-run-summary'),
    path('export-employee-tax-details/',TaxViewSet.as_view({'get':'export_employee_tax_details'}), name='export-employee-tax-details')
]

from service_payroll.views.loan.loan_requests.loan_settings_viewset import LoanSettingsViewset
loan_settings=[
    path('fetch/utils/',LoanSettingsViewset.as_view({'get':'fetch_utils'}),name='fetch-utils'),
    path('fetch/',LoanSettingsViewset.as_view({'get':'fetch_loan_settings'}),name='fetch-loan-settings'),
    path('create/',LoanSettingsViewset.as_view({'post':'create_loan_settings'}),name='create-loan-settings'),
    path('<int:pk>/update/',LoanSettingsViewset.as_view({'patch':'update_loan_settings'}),name='update-loan-settings'),
    path('<int:pk>/delete/',LoanSettingsViewset.as_view({'delete':'delete_loan_settings'}),name='delete-loan-settings')
]

from service_payroll.views.loan.loan_requests.loan_signatory_viewset import LoanSignatoryLayerViewset
loan_signatory_layer = [
    path('fetch-utils/',LoanSignatoryLayerViewset.as_view({'get':'fetch_utils'}),name='fetch-utils'),
    path('fetch-all/',LoanSignatoryLayerViewset.as_view({'get':'get_all_signatory_layers'}),name='get-all-signatory-layers'),
    path('<int:pk>/fetch/',LoanSignatoryLayerViewset.as_view({'get':'get_individual_signatory_layer'}),name='get-individual-signatory-layer'),
    path('create/',LoanSignatoryLayerViewset.as_view({'post':'create_loan_signatory_layer'}),name='create-loan-signatory-layer'),
    path('<int:pk>/update/',LoanSignatoryLayerViewset.as_view({'patch':'update_loan_signatory_layer'}),name='update-loan-signatory-layer'),
    path('<int:pk>/delete/',LoanSignatoryLayerViewset.as_view({'delete':'delete_loan_signatory_layer'}),name='delete-loan-signatory-layer'), 
]

from service_payroll.views.loan.loan_requests.loan_approval_viewset import LoanApprovalViewset
loan_approval = [
    path('fetch-signatory-requests/',LoanApprovalViewset.as_view({'get':'fetch_signatory_requests'}),name='fetch-signatory-requests'),
    path('<int:pk>/fetch/',LoanApprovalViewset.as_view({'get':'fetch_request'}),name='fetch-request'),
    path('<int:pk>/can-update/',LoanApprovalViewset.as_view({'get':'can_update'}),name='can-update'),
    path('<int:pk>/update-in-signatory/',LoanApprovalViewset.as_view({'put':'update_loan_in_signatory'}),name='update-loan-in-signatory'),
    path('can-override/',LoanApprovalViewset.as_view({'get':'fetch_can_override'}),name='fetch-can-override'),
    path('<int:pk>/can-approve-reject/',LoanApprovalViewset.as_view({'get':'can_approve_or_reject'}),name='can-approve-or-reject'),
    path('<int:pk>/approve/',LoanApprovalViewset.as_view({'post':'approve'}),name='approve'),
    path('<int:pk>/reject/',LoanApprovalViewset.as_view({'post':'reject'}),name='reject'),
    path('<int:pk>/override/',LoanApprovalViewset.as_view({'post':'override'}),name='override'),
]

from service_payroll.views.loan.loan_requests.loan_employee_viewset import EmployeeLoanViewSet
employee_loan = [
    path('utils/',EmployeeLoanViewSet.as_view({'get':'fetch_employee_utils'}),name='fetch-employee-utils'),
    path('fetch/',EmployeeLoanViewSet.as_view({'get':'fetch_all'}),name='fetch-all'),
    path('<int:pk>/fetch/',EmployeeLoanViewSet.as_view({'get':'fetch_loan'}),name='fetch-loan'),
    path('fetch-employee-loan/',EmployeeLoanViewSet.as_view({'get':'fetch_employee_loan'}),name='fetch-employee-loan'),
    path('create/',EmployeeLoanViewSet.as_view({'post':'create_loan'}),name='create-loan'),
    path('<int:pk>/update/',EmployeeLoanViewSet.as_view({'put':'update_loan'}),name='update-loan'),
    path('<int:pk>/delete/',EmployeeLoanViewSet.as_view({'delete':'delete_loan'}),name='delete-loan'),
]

from service_payroll.views.loan.loan_requests.loan_viewset import LoanViewSet
loan = [
    path('utils/',LoanViewSet.as_view({'get':'fetch_loan_utils'}),name='fetch-loan-utils'),
    path('fetch/',LoanViewSet.as_view({'get':'fetch_all'}),name='fetch-all'),
    path('<int:pk>/fetch/',LoanViewSet.as_view({'get':'fetch_loan'}),name='fetch-loan'),
    path('create/',LoanViewSet.as_view({'post':'create_loan'}),name='create-loan'),
    path('<int:pk>/update/',LoanViewSet.as_view({'put':'update_loan'}),name='update-loan'),
    path('<int:pk>/delete/',LoanViewSet.as_view({'delete':'delete_loan'}),name='delete_loan'),

    path('download-template/', LoanViewSet.as_view({'get': 'download_loan_template'}), name='download-loan-template'),
    path('upload-bulk-loans/', LoanViewSet.as_view({'post': 'upload_bulk_loans'}), name='upload-bulk-loans'),
    path('export-pdf/', LoanViewSet.as_view({'get': 'export_loans_pdf'}),name='export-loans-pdf'),
    path('export-excel/', LoanViewSet.as_view({'get': 'export_loans_excel'}),name='export-loans-excel'),
    path('export-employee-loan-periods/',LoanViewSet.as_view({'get':'export_employee_loan_period_details'}),name='export-employee-loan-period-details'),
    path('<int:pk>/get_loan_periodic_breakdown/',LoanViewSet.as_view({'get':'get_loan_periodic_breakdown'}),name='get-loan-periodic-breakdown'),
    path('<int:pk>/export-signatory-details/',LoanViewSet.as_view({'get':'export_loan_signatory_details'}),name='export-loan-signatory-details'),
]

# Main URL patterns
urlpatterns = [
    path('payroll-settings/', include(payroll_settings_routes)),
    path('pay-periods/', include(pay_period_routes)),
    path('salary-grades/', include(salary_grade_routes)),
    path('allowance-types/', include(allowance_type_routes)),
    path('deduction-types/', include(deduction_type_routes)),
    path('salary-structures/', include(salary_structure_routes)),
    path('salary-structures-advanced/', include(salary_structure_advanced_routes)),
    path('employee-salary-structures/', include(employee_salary_structure_routes)),
    path('employee-allowances/', include(employee_allowance_routes)),
    path('employee-deductions/', include(employee_deduction_routes)),
    path('employee-salary-management/', include(employee_salary_management_routes)),
    path('tax-brackets/', include(tax_bracket_routes)),
    path('overtime-types/', include(overtime_type_routes)),
    path('overtime-records/', include(overtime_record_routes)),
    path('bonus-types/', include(bonus_type_routes)),
    path('bonus-records/', include(bonus_record_routes)),
    path('loan-types/', include(loan_type_routes)),
    # path('employee-loans/', include(employee_loan_routes)),
    # path('loan-approvals/',include(loan_approval_routes)),
    path('loan-repayments/', include(loan_repayment_routes)),
    path('analytics/', include(loan_analytics_routes)),
    path('calculator/', include(loan_calculator_routes)),
    path('reports/', include(loan_reporting_routes)),
    path('salary-advances/', include(salary_advance_routes)),
    # Payroll Run URLs
    path('payroll-runs/', include(payroll_run_routes)),
    # Payroll Record URLs
    path('payroll-records/', include(payroll_record_routes)),
    #payroll signatory layer
    path('payroll-signatory-layers/',include(payroll_signatory_layer)),
    #payroll Approval urls
    path('payroll-approval/',include(payroll_approval)),
    # Payment Method URLs
    path('payment-methods/', include(payment_method_routes)),
    #Tax Management
    path('tax/',include(tax_routes)),

    #loans
    path('loan/settings/',include(loan_settings)),
    path('loan/signatory-layer/',include(loan_signatory_layer)),
    path('loan/approval/',include(loan_approval)),
    path('loan/',include(loan)),
    path('loan/employee/',include(employee_loan)),
    
]+salary_structure_management_routes+salary_structure_advanced_routes