from django.urls import path, include

# PayrollSettings routes
from service_payroll.views.payroll.payroll_settings import PayrollSettingsViewSet
payroll_settings_routes = [

    path('utils/', PayrollSettingsViewSet.as_view({'get': 'utils'}), name='utils'),
    path('company-payroll-settings/',PayrollSettingsViewSet.as_view({'get':'fetch_company_payroll_settings'}),name='fetch-company-payroll-settings'),
    path('create/', PayrollSettingsViewSet.as_view({'post': 'create_payroll_settings'}), name='payroll-settings-create'),
    path('<int:pk>/update/', PayrollSettingsViewSet.as_view({'patch': 'update_payroll_settings'}), name='payroll-settings-update'),
    path('<int:pk>/delete/', PayrollSettingsViewSet.as_view({'delete': 'delete_payroll_settings'}), name='payroll-settings-delete'),
    path('<int:pk>/history/', PayrollSettingsViewSet.as_view({'get': 'get_payroll_settings_history'}), name='get-payroll-settings-history'),
    path('model-history/', PayrollSettingsViewSet.as_view({'get': 'get_payroll_settings_model_history'}), name='get-payroll-settings-model-history'),



    #### old apis which might be removed ####
    path('fetch-all/', PayrollSettingsViewSet.as_view({'get': 'fetch_all'}), name='payroll-settings-fetch-all'),
    path('<int:pk>/fetch-payroll-settings/', PayrollSettingsViewSet.as_view({'get': 'fetch_payroll_settings'}), name='payroll-settings-fetch'),
    path('fetch-by-company/', PayrollSettingsViewSet.as_view({'get': 'fetch_by_company'}), name='payroll-settings-fetch-by-company'),
    path('frequency-choices/', PayrollSettingsViewSet.as_view({'get': 'get_frequency_choices'}), name='payroll-settings-frequency-choices'),
    path('currency-choices/', PayrollSettingsViewSet.as_view({'get': 'get_currency_choices'}), name='payroll-settings-currency-choices'),
    path('companies-without-settings/', PayrollSettingsViewSet.as_view({'get': 'get_companies_without_settings'}), name='payroll-settings-companies-without'),
    path('<int:pk>/clone/', PayrollSettingsViewSet.as_view({'post': 'clone_settings'}), name='payroll-settings-clone'),
]

# What a day of each attendance status is worth. Nested under payroll-settings and
# gated on the same `payroll-settings` permission feature: it is the same page and the
# same audience, and a separate feature would sit orphaned until the frontend's
# navigation tree grew a matching entry.
from service_payroll.views.payroll.attendance_payroll_rule import AttendancePayrollRuleViewSet
attendance_payroll_rule_routes = [
    path('', AttendancePayrollRuleViewSet.as_view({'get': 'fetch_company_rules'}),
         name='attendance-payroll-rules'),
    path('utils/', AttendancePayrollRuleViewSet.as_view({'get': 'utils'}),
         name='attendance-payroll-rules-utils'),
    path('preview/', AttendancePayrollRuleViewSet.as_view({'get': 'preview'}),
         name='attendance-payroll-rules-preview'),
    path('create/', AttendancePayrollRuleViewSet.as_view({'post': 'create_rule'}),
         name='attendance-payroll-rules-create'),
    path('<int:pk>/update/', AttendancePayrollRuleViewSet.as_view({'patch': 'update_rule'}),
         name='attendance-payroll-rules-update'),
    path('<int:pk>/delete/', AttendancePayrollRuleViewSet.as_view({'delete': 'delete_rule'}),
         name='attendance-payroll-rules-delete'),
    path('<int:pk>/history/', AttendancePayrollRuleViewSet.as_view({'get': 'record_history'}),
         name='attendance-payroll-rules-history'),
    path('model-history/', AttendancePayrollRuleViewSet.as_view({'get': 'model_history'}),
         name='attendance-payroll-rules-model-history'),
]
payroll_settings_routes.append(
    path('attendance-rules/', include(attendance_payroll_rule_routes)))

# PayPeriod routes
from service_payroll.views.payroll.pay_period import PayPeriodViewSet
pay_period_routes = [

    # old to be removed
    path('fetch-all/', PayPeriodViewSet.as_view({'get': 'fetch_all'}), name='pay-period-fetch-all'),


    ############### new ###########
    path('utils/', PayPeriodViewSet.as_view({'get': 'utils'}), name='utils'),
    path('fetch/', PayPeriodViewSet.as_view({'get': 'fetch'}), name='fetch'),
    path('<int:pk>/fetch-pay-period/', PayPeriodViewSet.as_view({'get': 'fetch_pay_period'}), name='pay-period-fetch'),
    path('create/', PayPeriodViewSet.as_view({'post': 'create_pay_period'}), name='pay-period-create'),
    path('<int:pk>/update/', PayPeriodViewSet.as_view({'put': 'update_pay_period'}), name='pay-period-update'),
    path('<int:pk>/delete/', PayPeriodViewSet.as_view({'delete': 'delete_pay_period'}), name='pay-period-delete'),
    path('generate-periods/', PayPeriodViewSet.as_view({'post': 'generate_periods'}), name='pay-period-generate'),
    path('bulk-status-update/', PayPeriodViewSet.as_view({'patch': 'bulk_status_update'}), name='pay-period-bulk-status-update'),
    path('<int:pk>/history/', PayPeriodViewSet.as_view({'get': 'get_history'}), name='get-history'),
    path('model-history/', PayPeriodViewSet.as_view({'get': 'get_model_history'}), name='get-model-history'),
]

# SalaryGrade routes
from service_payroll.views.salary.salary_grade import SalaryGradeViewset_
salary_grade_routes = [
    path('utils/', SalaryGradeViewset_.as_view({'get': 'utils'}), name='utils'),
    path('fetch-all/', SalaryGradeViewset_.as_view({'get': 'fetch_salary_grades'}), name='salary-grade-fetch-all'),
    path('create/', SalaryGradeViewset_.as_view({'post': 'create_salary_grade'}), name='create-salary-grade'),
    path('<int:pk>/update/', SalaryGradeViewset_.as_view({'patch': 'update_salary_grade'}), name='update-salary-grade'),
    path('<int:pk>/clone/', SalaryGradeViewset_.as_view({'post': 'clone_salary_grade'}), name='clone-salary-grade'),
    path('<int:pk>/delete/', SalaryGradeViewset_.as_view({'delete': 'delete_salary_grade'}), name='delete-salary-grade'),
    path('<int:pk>/history/', SalaryGradeViewset_.as_view({'get': 'get_history'}), name='get-history'),
    path('model-history/', SalaryGradeViewset_.as_view({'get': 'get_model_history'}), name='model-history'),
]

# PayrollGroup routes
from service_payroll.views.salary.payroll_group import PayrollGroupViewSet
payroll_group_routes = [
    path('utils/', PayrollGroupViewSet.as_view({'get': 'utils'}), name='payroll-group-utils'),
    path('fetch-all/', PayrollGroupViewSet.as_view({'get': 'fetch_all'}), name='payroll-group-fetch-all'),
    path('options/', PayrollGroupViewSet.as_view({'get': 'options'}), name='payroll-group-options'),
    path('employees/', PayrollGroupViewSet.as_view({'get': 'employees'}), name='payroll-group-employees'),
    path('create/', PayrollGroupViewSet.as_view({'post': 'create_group'}), name='payroll-group-create'),
    path('<int:pk>/', PayrollGroupViewSet.as_view({'get': 'retrieve_group'}), name='payroll-group-detail'),
    path('<int:pk>/update/', PayrollGroupViewSet.as_view({'patch': 'update_group'}), name='payroll-group-update'),
    path('<int:pk>/delete/', PayrollGroupViewSet.as_view({'delete': 'delete_group'}), name='payroll-group-delete'),
    path('<int:pk>/history/', PayrollGroupViewSet.as_view({'get': 'get_history'}), name='payroll-group-history'),
    path('model-history/', PayrollGroupViewSet.as_view({'get': 'get_model_history'}), name='payroll-group-model-history'),
]

# AllowanceType routes
from service_payroll.views.allowance.allowance_type import AllowanceTypeViewSet
allowance_type_routes = [
    path('utils/', AllowanceTypeViewSet.as_view({'get': 'utils'}), name='allowance-type-utils'),
    path('fetch-all/', AllowanceTypeViewSet.as_view({'get': 'fetch_all'}), name='allowance-type-fetch-all'),
    path('<int:pk>/details/', AllowanceTypeViewSet.as_view({'get': 'fetch_details'}), name='allowance-type-details'),
    path('create/', AllowanceTypeViewSet.as_view({'post': 'create_allowance_type'}), name='allowance-type-create'),
    path('<int:pk>/update/', AllowanceTypeViewSet.as_view({'patch': 'update_allowance_type'}), name='allowance-type-update'),
    path('<int:pk>/delete/', AllowanceTypeViewSet.as_view({'delete': 'delete_allowance_type'}), name='allowance-type-delete'),
    path('<int:pk>/history/', AllowanceTypeViewSet.as_view({'get': 'get_history'}), name='allowance-type-history'),
    path('model-history/', AllowanceTypeViewSet.as_view({'get': 'get_model_history'}), name='allowance-type-model-history'),
]

# DeductionType routes
from service_payroll.views.deduction.deduction_type import DeductionTypeViewSet
deduction_type_routes = [
    path('utils/', DeductionTypeViewSet.as_view({'get': 'utils'}), name='deduction-type-utils'),
    path('fetch-all/', DeductionTypeViewSet.as_view({'get': 'fetch_all'}), name='deduction-type-fetch-all'),
    path('<int:pk>/details/', DeductionTypeViewSet.as_view({'get': 'fetch_details'}), name='deduction-type-details'),
    path('create/', DeductionTypeViewSet.as_view({'post': 'create_deduction_type'}), name='deduction-type-create'),
    path('<int:pk>/update/', DeductionTypeViewSet.as_view({'patch': 'update_deduction_type'}), name='deduction-type-update'),
    path('<int:pk>/delete/', DeductionTypeViewSet.as_view({'delete': 'delete_deduction_type'}), name='deduction-type-delete'),
    path('<int:pk>/history/', DeductionTypeViewSet.as_view({'get': 'get_history'}), name='deduction-type-history'),
    path('model-history/', DeductionTypeViewSet.as_view({'get': 'get_model_history'}), name='deduction-type-model-history'),
]

# Salary Structure routes
from service_payroll.views.salary.salary_structure import SalaryStructureViewSet
salary_structure_routes = [
    path('utils/', SalaryStructureViewSet.as_view({'get': 'utils'}), name='salary-structure-utils'),
    path('fetch-all/', SalaryStructureViewSet.as_view({'get': 'fetch_all'}), name='salary-structure-fetch-all'),
    path('<int:pk>/details/', SalaryStructureViewSet.as_view({'get': 'fetch_details'}), name='salary-structure-details'),
    path('create/', SalaryStructureViewSet.as_view({'post': 'create_salary_structure'}), name='salary-structure-create'),
    path('<int:pk>/update/', SalaryStructureViewSet.as_view({'patch': 'update_salary_structure'}), name='salary-structure-update'),
    path('<int:pk>/delete/', SalaryStructureViewSet.as_view({'delete': 'delete_salary_structure'}), name='salary-structure-delete'),
    path('<int:pk>/clone/', SalaryStructureViewSet.as_view({'post': 'clone_salary_structure'}), name='salary-structure-clone'),
    path('<int:pk>/breakdown/', SalaryStructureViewSet.as_view({'get': 'breakdown'}), name='salary-structure-breakdown'),
    path('<int:pk>/validate/', SalaryStructureViewSet.as_view({'get': 'validate_salary_structure'}), name='salary-structure-validate'),
    path('compare/', SalaryStructureViewSet.as_view({'post': 'compare'}), name='salary-structure-compare'),
    path('summary/', SalaryStructureViewSet.as_view({'get': 'summary'}), name='salary-structure-summary'),
    path('<int:pk>/employees/', SalaryStructureViewSet.as_view({'get': 'fetch_employees'}), name='salary-structure-employees'),
    path('<int:pk>/assign-employees/', SalaryStructureViewSet.as_view({'post': 'assign_employees'}), name='salary-structure-assign-employees'),
    path('<int:pk>/remove-employees/', SalaryStructureViewSet.as_view({'post': 'remove_employees'}), name='salary-structure-remove-employees'),
    path('<int:pk>/history/', SalaryStructureViewSet.as_view({'get': 'get_history'}), name='salary-structure-history'),
    path('model-history/', SalaryStructureViewSet.as_view({'get': 'get_model_history'}), name='salary-structure-model-history'),
]

# Employee Salary Structure routes
from service_payroll.views.employee_related.employee_salary_structure import EmployeeSalaryStructureViewSet
employee_salary_structure_routes = [
    path('utils/', EmployeeSalaryStructureViewSet.as_view({'get': 'employee_salary_structure_utils'}), name='employee-salary-structure-utils'),
    path('fetch-all/', EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_all'}), name='employee-salary-structure-fetch-all'),
    path('<int:pk>/details/', EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_details'}), name='employee-salary-structure-details'),
    path('create/', EmployeeSalaryStructureViewSet.as_view({'post': 'create_salary_structure'}), name='employee-salary-structure-create'),
    path('<int:pk>/update/', EmployeeSalaryStructureViewSet.as_view({'patch': 'update_salary_structure'}), name='employee-salary-structure-update'),
    path('<int:pk>/delete/', EmployeeSalaryStructureViewSet.as_view({'delete': 'delete_salary_structure'}), name='employee-salary-structure-delete'),
    path('<int:pk>/history/', EmployeeSalaryStructureViewSet.as_view({'get': 'get_history'}), name='employee-salary-structure-history'),
    path('model-history/', EmployeeSalaryStructureViewSet.as_view({'get': 'get_model_history'}), name='employee-salary-structure-model-history'),
]

# Employee Allowance routes
from service_payroll.views.employee_related.employee_allowance import EmployeeAllowanceViewSet
employee_allowance_routes = [
    path('utils/', EmployeeAllowanceViewSet.as_view({'get': 'employee_allowance_utils'}), name='employee-allowance-utils'),
    path('fetch-all/', EmployeeAllowanceViewSet.as_view({'get': 'fetch_all'}), name='employee-allowance-fetch-all'),
    path('<int:pk>/details/', EmployeeAllowanceViewSet.as_view({'get': 'fetch_details'}), name='employee-allowance-details'),
    path('fetch-by-employee/', EmployeeAllowanceViewSet.as_view({'get': 'fetch_by_employee'}), name='employee-allowance-by-employee'),
    path('create/', EmployeeAllowanceViewSet.as_view({'post': 'create_allowance'}), name='employee-allowance-create'),
    path('<int:pk>/update/', EmployeeAllowanceViewSet.as_view({'put': 'update_allowance', 'patch': 'update_allowance'}), name='employee-allowance-update'),
    path('<int:pk>/delete/', EmployeeAllowanceViewSet.as_view({'delete': 'delete_allowance'}), name='employee-allowance-delete'),
    path('bulk-create/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_create_allowances'}), name='employee-allowance-bulk-create'),
    # Bulk upload (bulk_operations engine)
    path('bulk/options/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_options'}), name='employee-allowance-bulk-options'),
    path('bulk/template/excel/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_template_excel'}), name='employee-allowance-bulk-template-excel'),
    path('bulk/template/csv/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_template_csv'}), name='employee-allowance-bulk-template-csv'),
    path('bulk/template/json/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_template_json'}), name='employee-allowance-bulk-template-json'),
    path('bulk/upload/excel/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_upload_excel'}), name='employee-allowance-bulk-upload-excel'),
    path('bulk/upload/csv/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_upload_csv'}), name='employee-allowance-bulk-upload-csv'),
    path('bulk/upload/json/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_upload_json'}), name='employee-allowance-bulk-upload-json'),
    path('bulk/history/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_history'}), name='employee-allowance-bulk-history'),
    path('bulk/<uuid:pk>/status/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_job_status'}), name='employee-allowance-bulk-status'),
    path('bulk/<uuid:pk>/rows/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_job_rows'}), name='employee-allowance-bulk-rows'),
    path('bulk/<uuid:pk>/error-report/', EmployeeAllowanceViewSet.as_view({'get': 'bulk_job_error_report'}), name='employee-allowance-bulk-error-report'),
    path('bulk/<uuid:pk>/commit/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_job_commit'}), name='employee-allowance-bulk-commit'),
    path('bulk/<uuid:pk>/cancel/', EmployeeAllowanceViewSet.as_view({'post': 'bulk_job_cancel'}), name='employee-allowance-bulk-cancel'),
    path('<int:pk>/history/', EmployeeAllowanceViewSet.as_view({'get': 'get_history'}), name='employee-allowance-history'),
    path('model-history/', EmployeeAllowanceViewSet.as_view({'get': 'get_model_history'}), name='employee-allowance-model-history'),
]

# Employee Deduction routes
from service_payroll.views.employee_related.employee_deduction import EmployeeDeductionViewSet
employee_deduction_routes = [
    path('utils/', EmployeeDeductionViewSet.as_view({'get': 'employee_deduction_utils'}), name='employee-deduction-utils'),
    path('fetch-all/', EmployeeDeductionViewSet.as_view({'get': 'fetch_all'}), name='employee-deduction-fetch-all'),
    path('<int:pk>/details/', EmployeeDeductionViewSet.as_view({'get': 'fetch_details'}), name='employee-deduction-details'),
    path('fetch-by-employee/', EmployeeDeductionViewSet.as_view({'get': 'fetch_by_employee'}), name='employee-deduction-by-employee'),
    path('create/', EmployeeDeductionViewSet.as_view({'post': 'create_deduction'}), name='employee-deduction-create'),
    path('<int:pk>/update/', EmployeeDeductionViewSet.as_view({'put': 'update_deduction', 'patch': 'update_deduction'}), name='employee-deduction-update'),
    path('<int:pk>/delete/', EmployeeDeductionViewSet.as_view({'delete': 'delete_deduction'}), name='employee-deduction-delete'),
    path('bulk-create/', EmployeeDeductionViewSet.as_view({'post': 'bulk_create_deductions'}), name='employee-deduction-bulk-create'),
    # Bulk upload (bulk_operations engine)
    path('bulk/options/', EmployeeDeductionViewSet.as_view({'get': 'bulk_options'}), name='employee-deduction-bulk-options'),
    path('bulk/template/excel/', EmployeeDeductionViewSet.as_view({'get': 'bulk_template_excel'}), name='employee-deduction-bulk-template-excel'),
    path('bulk/template/csv/', EmployeeDeductionViewSet.as_view({'get': 'bulk_template_csv'}), name='employee-deduction-bulk-template-csv'),
    path('bulk/template/json/', EmployeeDeductionViewSet.as_view({'get': 'bulk_template_json'}), name='employee-deduction-bulk-template-json'),
    path('bulk/upload/excel/', EmployeeDeductionViewSet.as_view({'post': 'bulk_upload_excel'}), name='employee-deduction-bulk-upload-excel'),
    path('bulk/upload/csv/', EmployeeDeductionViewSet.as_view({'post': 'bulk_upload_csv'}), name='employee-deduction-bulk-upload-csv'),
    path('bulk/upload/json/', EmployeeDeductionViewSet.as_view({'post': 'bulk_upload_json'}), name='employee-deduction-bulk-upload-json'),
    path('bulk/history/', EmployeeDeductionViewSet.as_view({'get': 'bulk_history'}), name='employee-deduction-bulk-history'),
    path('bulk/<uuid:pk>/status/', EmployeeDeductionViewSet.as_view({'get': 'bulk_job_status'}), name='employee-deduction-bulk-status'),
    path('bulk/<uuid:pk>/rows/', EmployeeDeductionViewSet.as_view({'get': 'bulk_job_rows'}), name='employee-deduction-bulk-rows'),
    path('bulk/<uuid:pk>/error-report/', EmployeeDeductionViewSet.as_view({'get': 'bulk_job_error_report'}), name='employee-deduction-bulk-error-report'),
    path('bulk/<uuid:pk>/commit/', EmployeeDeductionViewSet.as_view({'post': 'bulk_job_commit'}), name='employee-deduction-bulk-commit'),
    path('bulk/<uuid:pk>/cancel/', EmployeeDeductionViewSet.as_view({'post': 'bulk_job_cancel'}), name='employee-deduction-bulk-cancel'),
    path('<int:pk>/history/', EmployeeDeductionViewSet.as_view({'get': 'get_history'}), name='employee-deduction-history'),
    path('model-history/', EmployeeDeductionViewSet.as_view({'get': 'get_model_history'}), name='employee-deduction-model-history'),
]
# Tax Bracket routes
from service_payroll.views.tax_bracket.tax_bracket import TaxBracketViewSet
tax_bracket_routes = [
    # Basic CRUD operations
    path('utils/', TaxBracketViewSet.as_view({'get': 'utils'}), name='tax-bracket-utils'),
    path('fetch-all/', TaxBracketViewSet.as_view({'get': 'fetch_all'}), name='tax-bracket-fetch-all'),
    path('<int:pk>/details/', TaxBracketViewSet.as_view({'get': 'fetch_tax_bracket'}), name='tax-bracket-fetch'),
    path('create/', TaxBracketViewSet.as_view({'post': 'create_tax_bracket'}), name='tax-bracket-create'),
    path('<int:pk>/update/', TaxBracketViewSet.as_view({'patch': 'update_tax_bracket'}), name='tax-bracket-update'),
    path('<int:pk>/delete/', TaxBracketViewSet.as_view({'delete': 'delete_tax_bracket'}), name='tax-bracket-delete'),
    path('<int:pk>/history/', TaxBracketViewSet.as_view({'get': 'get_tax_bracket_history'}), name='tax-bracket-history'),
    path('model-history/', TaxBracketViewSet.as_view({'get': 'get_tax_bracket_model_history'}), name='tax-bracket-model-history'),
]

from service_payroll.views.tax_manual.tax_manual import ManualTaxViewSet
manual_tax_routes = [
    path('utils/', ManualTaxViewSet.as_view({'get': 'utils'}), name='manual-tax-utils'),
    path('fetch-all/', ManualTaxViewSet.as_view({'get': 'fetch_all'}), name='manual-tax-fetch-all'),
    path('<int:pk>/details/', ManualTaxViewSet.as_view({'get': 'get_detail'}), name='manual-tax-fetch'),
    path('create/', ManualTaxViewSet.as_view({'post': 'create_manual_tax'}), name='manual-tax-create'),
    path('<int:pk>/update/', ManualTaxViewSet.as_view({'patch': 'update_manual_tax'}), name='manual-tax-update'),
    path('<int:pk>/delete/', ManualTaxViewSet.as_view({'delete': 'delete_manual_tax'}), name='manual-tax-delete'),
    path('<int:pk>/history/', ManualTaxViewSet.as_view({'get': 'get_manual_tax_history'}), name='manual-tax-history'),
    path('model-history/', ManualTaxViewSet.as_view({'get': 'get_manual_tax_model_history'}), name='manual-tax-model-history'),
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
    path('utils/', BonusTypeViewSet.as_view({'get': 'utils'}), name='bonus-type-utils'),
    path('fetch-all/', BonusTypeViewSet.as_view({'get': 'fetch_all'}), name='bonus-type-fetch-all'),
    path('<int:pk>/details/', BonusTypeViewSet.as_view({'get': 'fetch_details'}), name='bonus-type-details'),
    path('create/', BonusTypeViewSet.as_view({'post': 'create_bonus_type'}), name='bonus-type-create'),
    path('<int:pk>/update/', BonusTypeViewSet.as_view({'patch': 'update_bonus_type'}), name='bonus-type-update'),
    path('<int:pk>/delete/', BonusTypeViewSet.as_view({'delete': 'delete_bonus_type'}), name='bonus-type-delete'),
    path('<int:pk>/history/', BonusTypeViewSet.as_view({'get': 'get_history'}), name='bonus-type-history'),
    path('model-history/', BonusTypeViewSet.as_view({'get': 'get_model_history'}), name='bonus-type-model-history'),
]

# Bonus Record routes
from service_payroll.views.bonus.bonus_record import BonusRecordViewSet
bonus_record_routes = [
    path('utils/', BonusRecordViewSet.as_view({'get': 'utils'}), name='bonus-record-utils'),
    path('fetch-all/', BonusRecordViewSet.as_view({'get': 'fetch_all'}), name='bonus-record-fetch-all'),
    path('<int:pk>/details/', BonusRecordViewSet.as_view({'get': 'fetch_details'}), name='bonus-record-details'),
    path('calculate-amount/', BonusRecordViewSet.as_view({'get': 'calculate_amount'}), name='bonus-record-calculate-amount'),
    path('create/', BonusRecordViewSet.as_view({'post': 'create_bonus_record'}), name='bonus-record-create'),
    path('<int:pk>/update/', BonusRecordViewSet.as_view({'patch': 'update_bonus_record'}), name='bonus-record-update'),
    path('<int:pk>/delete/', BonusRecordViewSet.as_view({'delete': 'delete_bonus_record'}), name='bonus-record-delete'),
    path('<int:pk>/approve/', BonusRecordViewSet.as_view({'post': 'approve_bonus'}), name='bonus-record-approve'),
    path('<int:pk>/reject/', BonusRecordViewSet.as_view({'post': 'reject_bonus'}), name='bonus-record-reject'),
    path('bulk-action/', BonusRecordViewSet.as_view({'post': 'bulk_action'}), name='bonus-record-bulk-action'),
    path('<int:pk>/mark-as-paid/', BonusRecordViewSet.as_view({'post': 'mark_as_paid'}), name='bonus-record-mark-paid'),
    # Bulk upload (bulk_operations engine)
    path('bulk/options/', BonusRecordViewSet.as_view({'get': 'bulk_options'}), name='bonus-record-bulk-options'),
    path('bulk/template/excel/', BonusRecordViewSet.as_view({'get': 'bulk_template_excel'}), name='bonus-record-bulk-template-excel'),
    path('bulk/template/csv/', BonusRecordViewSet.as_view({'get': 'bulk_template_csv'}), name='bonus-record-bulk-template-csv'),
    path('bulk/template/json/', BonusRecordViewSet.as_view({'get': 'bulk_template_json'}), name='bonus-record-bulk-template-json'),
    path('bulk/upload/excel/', BonusRecordViewSet.as_view({'post': 'bulk_upload_excel'}), name='bonus-record-bulk-upload-excel'),
    path('bulk/upload/csv/', BonusRecordViewSet.as_view({'post': 'bulk_upload_csv'}), name='bonus-record-bulk-upload-csv'),
    path('bulk/upload/json/', BonusRecordViewSet.as_view({'post': 'bulk_upload_json'}), name='bonus-record-bulk-upload-json'),
    path('bulk/history/', BonusRecordViewSet.as_view({'get': 'bulk_history'}), name='bonus-record-bulk-history'),
    path('bulk/<uuid:pk>/status/', BonusRecordViewSet.as_view({'get': 'bulk_job_status'}), name='bonus-record-bulk-status'),
    path('bulk/<uuid:pk>/rows/', BonusRecordViewSet.as_view({'get': 'bulk_job_rows'}), name='bonus-record-bulk-rows'),
    path('bulk/<uuid:pk>/error-report/', BonusRecordViewSet.as_view({'get': 'bulk_job_error_report'}), name='bonus-record-bulk-error-report'),
    path('bulk/<uuid:pk>/commit/', BonusRecordViewSet.as_view({'post': 'bulk_job_commit'}), name='bonus-record-bulk-commit'),
    path('bulk/<uuid:pk>/cancel/', BonusRecordViewSet.as_view({'post': 'bulk_job_cancel'}), name='bonus-record-bulk-cancel'),
    path('<int:pk>/history/', BonusRecordViewSet.as_view({'get': 'get_history'}), name='bonus-record-history'),
    path('model-history/', BonusRecordViewSet.as_view({'get': 'get_model_history'}), name='bonus-record-model-history'),
]

# Loan Type routes
from service_payroll.views.loan.loan_type import LoanTypeViewSet
loan_type_routes = [
    path('utils/', LoanTypeViewSet.as_view({'get': 'utils'}), name='loan-type-utils'),
    path('fetch-all/', LoanTypeViewSet.as_view({'get': 'fetch_all'}), name='loan-type-fetch-all'),
    path('<int:pk>/details/', LoanTypeViewSet.as_view({'get': 'fetch_details'}), name='loan-type-details'),
    path('create/', LoanTypeViewSet.as_view({'post': 'create_loan_type'}), name='loan-type-create'),
    path('<int:pk>/update/', LoanTypeViewSet.as_view({'patch': 'update_loan_type'}), name='loan-type-update'),
    path('<int:pk>/delete/', LoanTypeViewSet.as_view({'delete': 'delete_loan_type'}), name='loan-type-delete'),
    path('<int:pk>/history/', LoanTypeViewSet.as_view({'get': 'get_history'}), name='loan-type-history'),
    path('model-history/', LoanTypeViewSet.as_view({'get': 'get_model_history'}), name='loan-type-model-history'),
]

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
    path('utils/', LoanCalculatorViewSet.as_view({'get': 'utils'}), name='loan-calc-utils'),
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

# Salary Advance routes
from service_payroll.views.salary.salary_advance.salary_advance_viewset import SalaryAdvanceViewSet
from service_payroll.views.salary.salary_advance.salary_advance_employee_viewset import EmployeeSalaryAdvanceViewSet
salary_advance_routes = [

    #employee
    path('employee/fetch-employee-utils/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_employee_utils'}),name='fetch-employee-utils'),
    # The two advance caps (basic salary, projected net pay) for the apply form.
    path('employee/advance-headroom/',EmployeeSalaryAdvanceViewSet.as_view({'get':'advance_headroom'}),name='employee-advance-headroom'),
    # The self-service portal at /salary/my-advances.
    path('employee/my-portfolio/',EmployeeSalaryAdvanceViewSet.as_view({'get':'my_portfolio'}),name='my-advance-portfolio'),
    path('employee/<int:pk>/fetch_advance/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_advance'}),name='fetch-advance'),
    path('employee/fetch-employee-salary-advance/',EmployeeSalaryAdvanceViewSet.as_view({'get':'fetch_employee_salary_advance'}),name='fetch-employee-salary-advance'),
    path('employee/create/',EmployeeSalaryAdvanceViewSet.as_view({'post':'create_advance'}),name='create-advance'),
    path('employee/<int:pk>/update/',EmployeeSalaryAdvanceViewSet.as_view({'put':'update_advance'}),name='update-advance'),
    path('employee/<int:pk>/delete/',EmployeeSalaryAdvanceViewSet.as_view({'delete':'delete_advance'}),name='delete-advance'),
    path('employee/<int:pk>/submit/',EmployeeSalaryAdvanceViewSet.as_view({'post':'submit_advance'}),name='submit-advance'),

    # Basic CRUD operations
    path('utils/',SalaryAdvanceViewSet.as_view({'get':'fetch_utils'}),name='fetch-utils'),
    path('advance-headroom/',SalaryAdvanceViewSet.as_view({'get':'advance_headroom'}),name='salary-advance-headroom'),
    path('fetch-all/', SalaryAdvanceViewSet.as_view({'get': 'fetch_all'}), name='salary-advance-fetch-all'),
    path('<int:pk>/fetch-advance/', SalaryAdvanceViewSet.as_view({'get': 'fetch_advance'}),name='salary-advance-fetch'),
    path('create/', SalaryAdvanceViewSet.as_view({'post': 'create_advance'}), name='salary-advance-create'),
    path('<int:pk>/update/', SalaryAdvanceViewSet.as_view({'put': 'update_advance'}), name='salary-advance-update'),
    path('<int:pk>/delete/', SalaryAdvanceViewSet.as_view({'delete': 'delete_advance'}), name='salary-advance-delete'),
    # Disbursement. `mark_paid` was removed in favour of `disburse` — it flipped the
    # status to PAID and recorded nothing else, so no accounting entry could be built from
    # it — but its route was left behind pointing at a method that no longer exists (a
    # guaranteed 500), and the three endpoints that replaced it were never routed at all.
    # The frontend has been calling all three since, and getting 404s.
    path('<int:pk>/disburse/', SalaryAdvanceViewSet.as_view({'post': 'disburse'}), name='salary-advance-disburse'),
    path('<int:pk>/convert-to-salary-payment/', SalaryAdvanceViewSet.as_view({'post': 'convert_to_salary_payment'}), name='salary-advance-convert-to-salary-payment'),
    path('<int:pk>/void-disbursement/', SalaryAdvanceViewSet.as_view({'post': 'void_disbursement'}), name='salary-advance-void-disbursement'),
    path('<int:pk>/disbursements/', SalaryAdvanceViewSet.as_view({'get': 'disbursements'}), name='salary-advance-disbursements'),
    # The batch counterpart the list page's "Select to Disburse" calls. The action existed
    # and the frontend called it, but it was never routed, so every bulk payout 404'd.
    path('disburse-batch/', SalaryAdvanceViewSet.as_view({'post': 'disburse_batch'}), name='salary-advance-disburse-batch'),
    path('erp-bank-accounts/', SalaryAdvanceViewSet.as_view({'get': 'erp_bank_accounts'}), name='salary-advance-erp-bank-accounts'),
    # The other payment-source pickers, from ERPDisbursementLookupMixin. Cash, cheque and
    # bank each need a different one — the method is a mechanism, not a label.
    path('erp-cash-accounts/', SalaryAdvanceViewSet.as_view({'get': 'erp_cash_accounts'}), name='salary-advance-erp-cash-accounts'),
    path('erp-cheque-books/', SalaryAdvanceViewSet.as_view({'get': 'erp_cheque_books'}), name='salary-advance-erp-cheque-books'),
    path('erp-cheque-leaves/', SalaryAdvanceViewSet.as_view({'get': 'erp_cheque_leaves'}), name='salary-advance-erp-cheque-leaves'),
    path('erp-cost-centers/', SalaryAdvanceViewSet.as_view({'get': 'erp_cost_centers'}), name='salary-advance-erp-cost-centers'),
    path('erp-config-status/', SalaryAdvanceViewSet.as_view({'get': 'erp_config_status'}), name='salary-advance-erp-config-status'),
    path('<int:pk>/submit/', SalaryAdvanceViewSet.as_view({'post': 'submit_advance'}), name='submit-advance'),
    path('<int:pk>/history/',SalaryAdvanceViewSet.as_view({'get':'get_salary_advance_history'}),name='get-salary-advance-history'),
    path('history/',SalaryAdvanceViewSet.as_view({'get':'get_salary_advance_model_history'}),name='get-salary-advance-model-history'),

    # export
    path('reports/company/',SalaryAdvanceViewSet.as_view({'get':'company_advance_report'}),name='advance-report-company'),
    path('reports/pay-period/',SalaryAdvanceViewSet.as_view({'get':'pay_period_advance_report'}),name='advance-report-pay-period'),
    path('reports/employee/',SalaryAdvanceViewSet.as_view({'get':'employee_advance_report'}),name='advance-report-employee'),
    path('reports/<int:pk>/advance-detail/',SalaryAdvanceViewSet.as_view({'get':'advance_detail_report'}),name='advance-report-detail'),

    # export - excel
    path('reports/company/excel/',SalaryAdvanceViewSet.as_view({'get':'company_advance_report_excel'}),name='advance-report-company-excel'),
    path('reports/pay-period/excel/',SalaryAdvanceViewSet.as_view({'get':'pay_period_advance_report_excel'}),name='advance-report-pay-period-excel'),
    path('reports/employee/excel/',SalaryAdvanceViewSet.as_view({'get':'employee_advance_report_excel'}),name='advance-report-employee-excel'),

    # statistics
    path('company-statistics/',SalaryAdvanceViewSet.as_view({'get':'company_stats'}),name='company-stats'),
    path('employee-statistics/',SalaryAdvanceViewSet.as_view({'get':'employee_stats'}),name='employee-stats'),
]

# PayrollRun routes
from service_payroll.views.payroll.payroll_run import PayrollRunViewSet
from service_payroll.views.payroll.payroll_run_simulation import PayrollRunSimulationViewSet
payroll_run_routes = [

    path('utils/', PayrollRunViewSet.as_view({'get': 'utility'}), name='utils'),
    path('fetch/', PayrollRunViewSet.as_view({'get': '_fetch_all'}), name='_fetch-all'),
    path('status-summary/', PayrollRunViewSet.as_view({'get': 'status_summary'}), name='payroll-run-status-summary'),
    path('<int:pk>/detail/', PayrollRunViewSet.as_view({'get': '_details'}), name='_fetch-all'),
    path('verify/', PayrollRunViewSet.as_view({'get': 'verify_payroll_run'}), name='verify-payroll-run'),
    path('verify/excluded/', PayrollRunViewSet.as_view({'get': 'verify_payroll_run_excluded'}), name='verify-payroll-run-excluded'),
    # Simulations: calculated and rolled back, never a payroll run. See utils_payroll.simulation.
    path('simulations/simulate/', PayrollRunSimulationViewSet.as_view({'post': 'simulate'}), name='payroll-run-simulate'),
    path('simulations/', PayrollRunSimulationViewSet.as_view({'get': 'list_simulations', 'post': 'save_simulation'}), name='payroll-run-simulations'),
    path('simulations/<int:pk>/', PayrollRunSimulationViewSet.as_view({'get': 'simulation_detail', 'delete': 'delete_simulation'}), name='payroll-run-simulation-detail'),
    path('create/', PayrollRunViewSet.as_view({'post': 'create_payroll_run'}), name='payroll-run-create'),
    path('<int:pk>/update/', PayrollRunViewSet.as_view({'patch': 'update_payroll_run'}), name='payroll-run-update'),
    path('<int:pk>/delete/', PayrollRunViewSet.as_view({'delete': 'delete_payroll_run'}), name='payroll-run-delete'),
    path('<int:pk>/history/', PayrollRunViewSet.as_view({'get': 'get_payroll_history'}), name='get-payroll-history'),
    path('model-history/', PayrollRunViewSet.as_view({'get': 'get_payroll_model_history'}), name='get-payroll-model-history'),
    path('employees-loans/',PayrollRunViewSet.as_view({'get':'fetch_employees_due_loan'}),name='fetch-employees-due-loan'),
    path('<int:pk>/recovery-preview/', PayrollRunViewSet.as_view({'get': 'recovery_preview'}), name='payroll-run-recovery-preview'),
    path('payroll-employees/',PayrollRunViewSet.as_view({'get':'fetch_employees_in_payroll_run'}),name='fetch-employees-in-payroll-run'),
    path('<int:pk>/add-employees/', PayrollRunViewSet.as_view({'post': 'add_employees'}), name='payroll-run-add-employees'),
    path('<int:pk>/addable-employees/', PayrollRunViewSet.as_view({'get': 'addable_employees'}), name='payroll-run-addable-employees'),
    path('<int:pk>/calculate/', PayrollRunViewSet.as_view({'post': 'calculate_payroll'}), name='payroll-run-calculate'),
    path('<int:pk>/finalize/', PayrollRunViewSet.as_view({'post': 'finalize_payroll'}), name='payroll-run-finalize'),
    path('<int:pk>/mark-paid/', PayrollRunViewSet.as_view({'post': 'mark_as_paid'}), name='payroll-run-mark-paid'),
    # ERP accounting. All four were implemented on the viewset and never routed, so the
    # voucher list, the manual reversal lever, the bank-account picker and the readiness
    # pre-check were unreachable — the payroll frontend had no way to show a voucher or
    # warn that ERP was unconfigured, which is most of why the integration looked absent.
    path('<int:pk>/erp-vouchers/', PayrollRunViewSet.as_view({'get': 'erp_vouchers'}), name='payroll-run-erp-vouchers'),
    path('<int:pk>/cost-center-coverage/', PayrollRunViewSet.as_view({'get': 'cost_center_coverage'}), name='payroll-run-cost-center-coverage'),
    path('<int:pk>/reverse-vouchers/', PayrollRunViewSet.as_view({'post': 'reverse_vouchers'}), name='payroll-run-reverse-vouchers'),
    path('<int:pk>/retry-vouchers/', PayrollRunViewSet.as_view({'post': 'retry_vouchers'}), name='payroll-run-retry-vouchers'),
    path('erp-bank-accounts/', PayrollRunViewSet.as_view({'get': 'erp_bank_accounts'}), name='payroll-run-erp-bank-accounts'),
    path('erp-accounting-status/', PayrollRunViewSet.as_view({'get': 'erp_accounting_status'}), name='payroll-run-erp-accounting-status'),
    # The rest of the disbursement modal's pickers, from PayrollERPLookupMixin. A payroll
    # can now be paid in cash or by cheque, and neither is choosable without these.
    path('erp-cash-accounts/', PayrollRunViewSet.as_view({'get': 'erp_cash_accounts'}), name='payroll-run-erp-cash-accounts'),
    path('erp-cheque-books/', PayrollRunViewSet.as_view({'get': 'erp_cheque_books'}), name='payroll-run-erp-cheque-books'),
    path('erp-cheque-leaves/', PayrollRunViewSet.as_view({'get': 'erp_cheque_leaves'}), name='payroll-run-erp-cheque-leaves'),
    path('erp-cost-centers/', PayrollRunViewSet.as_view({'get': 'erp_cost_centers'}), name='payroll-run-erp-cost-centers'),


    # old apis
    # Basic CRUD operations
    path('fetch-all/', PayrollRunViewSet.as_view({'get': 'fetch_all'}), name='payroll-run-fetch-all'),
    path('fetch-employees-with-loans/',PayrollRunViewSet.as_view({'get':'fetch_employees_with_loan'}),name='fetch-employee-with-loans'),
    path('fetch-payroll-employees/',PayrollRunViewSet.as_view({'get':'fetch_payroll_employees'}),name='fetch-payroll-employees'),
    path('<int:pk>/fetch-payroll-run/', PayrollRunViewSet.as_view({'get': 'fetch_payroll_run'}),name='payroll-run-fetch'),

    
    

    # Summary and reporting
    path('<int:pk>/summary/', PayrollRunViewSet.as_view({'get': 'get_payroll_summary'}), name='payroll-run-summary'),
    path('<int:pk>/run-summary/', PayrollRunViewSet.as_view({'get': 'get_run_summary'}), name='payroll-run-run-summary'),

    # Bulk operations
    path('bulk-action/', PayrollRunViewSet.as_view({'post': 'bulk_action'}), name='payroll-run-bulk-action'),
    path('export-payroll/',PayrollRunViewSet.as_view({'get':'export_payroll_run'}),name='export_payroll_run'),
    path('export-pay-period-summary/',PayrollRunViewSet.as_view({'get':'export_pay_period_summary'}),name='export-pay-period-summary'),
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
from service_payroll.views.payroll.payroll_record_browser import PayrollRecordBrowserViewSet
from service_payroll.views.payroll.my_payroll import MyPayrollHistoryViewSet, MyPayrollViewSet
payroll_record_routes = [
    # My Payroll: the logged-in employee's own, whoever the request names
    path('mine/', MyPayrollViewSet.as_view({'get': 'list'}), name='my-payroll-list'),
    path('mine/<int:pk>/', MyPayrollViewSet.as_view({'get': 'retrieve'}), name='my-payroll-detail'),
    path('mine/reports/payroll-history/preview/', MyPayrollHistoryViewSet.as_view({'get': 'preview'}), name='my-payroll-history-preview'),
    path('mine/reports/payroll-history/pdf/', MyPayrollHistoryViewSet.as_view({'get': 'export_pdf'}), name='my-payroll-history-pdf'),

    # The Payroll Records menu: read-only, limited to the reader's locations
    path('browse/utils/', PayrollRecordBrowserViewSet.as_view({'get': 'utils'}), name='payroll-record-browse-utils'),
    path('browse/compare/', PayrollRecordBrowserViewSet.as_view({'get': 'compare'}), name='payroll-record-browse-compare'),
    path('browse/runs/', PayrollRecordBrowserViewSet.as_view({'get': 'runs'}), name='payroll-record-browse-runs'),
    path('browse/forecast/', PayrollRecordBrowserViewSet.as_view({'get': 'forecast'}), name='payroll-record-browse-forecast'),
    path('browse/<int:pk>/', PayrollRecordBrowserViewSet.as_view({'get': 'payslip'}), name='payroll-record-browse-detail'),
    path('browse/', PayrollRecordBrowserViewSet.as_view({'get': 'browse'}), name='payroll-record-browse'),

    # Basic CRUD operations
    path('utils/', PayrollRecordViewSet.as_view({'get': 'utils'}), name='utils'),
    path('fetch-all/', PayrollRecordViewSet.as_view({'get': 'fetch_all'}), name='payroll-record-fetch-all'),
    path('<int:pk>/fetch-payroll-record/', PayrollRecordViewSet.as_view({'get': 'fetch_payroll_record'}),name='payroll-record-fetch'),
    path('update/', PayrollRecordViewSet.as_view({'patch': 'update_payroll_record'}),name='payroll-record-update'),
    path('recalculate/', PayrollRecordViewSet.as_view({'post': 'recalculate_payroll_record'}),name='payroll-record-recalculate'),
    path('<int:pk>/delete/', PayrollRecordViewSet.as_view({'delete': 'delete_payroll_record'}),name='payroll-record-delete'),
    # Bulk update (bulk_operations engine) - replaces export-template/ and bulk-update/
    path('bulk/options/', PayrollRecordViewSet.as_view({'get': 'bulk_options'}), name='payroll-record-bulk-options'),
    path('bulk/template/excel/', PayrollRecordViewSet.as_view({'get': 'bulk_template_excel'}), name='payroll-record-bulk-template-excel'),
    path('bulk/template/csv/', PayrollRecordViewSet.as_view({'get': 'bulk_template_csv'}), name='payroll-record-bulk-template-csv'),
    path('bulk/template/json/', PayrollRecordViewSet.as_view({'get': 'bulk_template_json'}), name='payroll-record-bulk-template-json'),
    path('bulk/upload/excel/', PayrollRecordViewSet.as_view({'post': 'bulk_upload_excel'}), name='payroll-record-bulk-upload-excel'),
    path('bulk/upload/csv/', PayrollRecordViewSet.as_view({'post': 'bulk_upload_csv'}), name='payroll-record-bulk-upload-csv'),
    path('bulk/upload/json/', PayrollRecordViewSet.as_view({'post': 'bulk_upload_json'}), name='payroll-record-bulk-upload-json'),
    path('bulk/history/', PayrollRecordViewSet.as_view({'get': 'bulk_history'}), name='payroll-record-bulk-history'),
    path('bulk/<uuid:pk>/status/', PayrollRecordViewSet.as_view({'get': 'bulk_job_status'}), name='payroll-record-bulk-status'),
    path('bulk/<uuid:pk>/rows/', PayrollRecordViewSet.as_view({'get': 'bulk_job_rows'}), name='payroll-record-bulk-rows'),
    path('bulk/<uuid:pk>/error-report/', PayrollRecordViewSet.as_view({'get': 'bulk_job_error_report'}), name='payroll-record-bulk-error-report'),
    path('bulk/<uuid:pk>/commit/', PayrollRecordViewSet.as_view({'post': 'bulk_job_commit'}), name='payroll-record-bulk-commit'),
    path('bulk/<uuid:pk>/cancel/', PayrollRecordViewSet.as_view({'post': 'bulk_job_cancel'}), name='payroll-record-bulk-cancel'),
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

from service_payroll.views.tax.tax_viewset import TaxViewSet
tax_routes=[
    path('utils/',TaxViewSet.as_view({'get':'utils'}),name='utils'),
    path('fetch-all/',TaxViewSet.as_view({'get':'fetch_all'}),name='fetch-all'),
    path('fiscal-year-summary/',TaxViewSet.as_view({'get':'fiscal_year_summary'}),name='fiscal-year-summary'),
    path('<int:pk>/payroll-run-summary/',TaxViewSet.as_view({'get':'payroll_run_summary'}),name='payroll-run-summary'),
    path('employee-with-tax/',TaxViewSet.as_view({'get':'employees_with_tax'}),name='employees-with-tax'),
    path('employee-tax-details/',TaxViewSet.as_view({'get':'employee_tax_details'}),name='employee-tax-details'),

    path('export-fiscal-year-summary/',TaxViewSet.as_view({'get':'export_fiscal_year_summary'}), name='export-fiscal-year-summary'),
    path('<int:pk>/export-payroll-run-summary/',TaxViewSet.as_view({'get':'export_payroll_run_summary'}), name='export-payroll-run-summary'),
    path('export-employee-tax-details/',TaxViewSet.as_view({'get':'export_employee_tax_details'}), name='export-employee-tax-details')
]

from service_payroll.views.loan.loan_requests.loan_employee_viewset import EmployeeLoanViewSet
employee_loan = [
    path('utils/',EmployeeLoanViewSet.as_view({'get':'fetch_employee_utils'}),name='fetch-employee-utils'),
    # The self-service portal at /loan/my-loans — balances, schedule and next
    # deduction for the caller's own loans, in one call.
    path('my-portfolio/',EmployeeLoanViewSet.as_view({'get':'my_portfolio'}),name='my-loan-portfolio'),
    path('<int:pk>/details/',EmployeeLoanViewSet.as_view({'get':'fetch_loan'}),name='fetch-loan'),
    # The borrower's own amortization table. Only meaningful once the company has
    # interest enabled, which the payload reports alongside the rows.
    path('<int:pk>/installment-schedule/',EmployeeLoanViewSet.as_view({'get':'installment_schedule'}),name='employee-loan-installment-schedule'),
    path('suggestive-recovery/',EmployeeLoanViewSet.as_view({'get':'suggestive_recovery_date'},name='suggestive-recovery-date')),
    path('fetch-employee-loan/',EmployeeLoanViewSet.as_view({'get':'fetch_employee_loan'}),name='fetch-employee-loan'),
    path('create/',EmployeeLoanViewSet.as_view({'post':'create_loan'}),name='create-loan'),
    path('<int:pk>/update/',EmployeeLoanViewSet.as_view({'patch':'update_loan'}),name='update-loan'),
    path('<int:pk>/delete/',EmployeeLoanViewSet.as_view({'delete':'delete_loan'}),name='delete-loan'),
    path('<int:pk>/submit/',EmployeeLoanViewSet.as_view({'post':'submit'}),name='submit'),
]

from service_payroll.views.loan.loan_requests.loan_viewset import LoanViewSet
loan = [
    path('utils/',LoanViewSet.as_view({'get':'fetch_loan_utils'}),name='fetch-loan-utils'),
    path('fetch/',LoanViewSet.as_view({'get':'fetch_all'}),name='fetch-all'),
    path('<int:pk>/detail/',LoanViewSet.as_view({'get':'fetch_loan'}),name='fetch-loan'),
    path('<int:pk>/installment-schedule/',LoanViewSet.as_view({'get':'installment_schedule'}),name='loan-installment-schedule'),
    path('suggestive-recovery/',LoanViewSet.as_view({'get':'suggestive_recovery_date'},name='suggestive-recovery-date')),
    path('create/',LoanViewSet.as_view({'post':'create_loan'}),name='create-loan'),
    path('<int:pk>/update/',LoanViewSet.as_view({'patch':'update_loan'}),name='update-loan'),
    path('<int:pk>/delete/',LoanViewSet.as_view({'delete':'delete_loan'}),name='delete_loan'),
    path('<int:pk>/history/',LoanViewSet.as_view({'get':'get_employee_loan_history'}),name='get-employee-loan-history'),
    path('model-history/',LoanViewSet.as_view({'get':'get_employee_loan_model_history'}),name='get-employee-loan-model-history'),
    path('<int:pk>/submit/',LoanViewSet.as_view({'post':'submit'}),name='submit'),

    # Disbursement. These existed on the viewset but were never routed — the same defect
    # the salary-advance block above records, and with the same symptom: the frontend has
    # a Disburse button that hides itself when `disbursements/` fails, so a 404 here made
    # the whole feature invisible rather than broken. Routed now, alongside the pickers
    # each payment method needs.
    path('<int:pk>/disburse/',LoanViewSet.as_view({'post':'disburse'}),name='loan-disburse'),
    path('<int:pk>/void-disbursement/',LoanViewSet.as_view({'post':'void_disbursement'}),name='loan-void-disbursement'),
    path('<int:pk>/disbursements/',LoanViewSet.as_view({'get':'disbursements'}),name='loan-disbursements'),
    # Batch payout from the loan list page. Unrouted until now, like the advance one.
    path('disburse-batch/',LoanViewSet.as_view({'post':'disburse_batch'}),name='loan-disburse-batch'),
    path('erp-bank-accounts/',LoanViewSet.as_view({'get':'erp_bank_accounts'}),name='loan-erp-bank-accounts'),
    path('erp-cash-accounts/',LoanViewSet.as_view({'get':'erp_cash_accounts'}),name='loan-erp-cash-accounts'),
    path('erp-cheque-books/',LoanViewSet.as_view({'get':'erp_cheque_books'}),name='loan-erp-cheque-books'),
    path('erp-cheque-leaves/',LoanViewSet.as_view({'get':'erp_cheque_leaves'}),name='loan-erp-cheque-leaves'),
    path('erp-cost-centers/',LoanViewSet.as_view({'get':'erp_cost_centers'}),name='loan-erp-cost-centers'),
    path('erp-config-status/',LoanViewSet.as_view({'get':'erp_config_status'}),name='loan-erp-config-status'),

    # export
    path('reports/company/',LoanViewSet.as_view({'get':'company_loan_report'}),name='loan-report-company'),
    path('reports/pay-period/',LoanViewSet.as_view({'get':'pay_period_loan_report'}),name='loan-report-pay-period'),
    path('reports/employee/',LoanViewSet.as_view({'get':'employee_loan_report'}),name='loan-report-employee'),
    path('reports/<int:pk>/loan-detail/',LoanViewSet.as_view({'get':'loan_detail_report'}),name='loan-report-detail'),

    # export - excel
    path('reports/company/excel/',LoanViewSet.as_view({'get':'company_loan_report_excel'}),name='loan-report-company-excel'),
    path('reports/pay-period/excel/',LoanViewSet.as_view({'get':'pay_period_loan_report_excel'}),name='loan-report-pay-period-excel'),
    path('reports/employee/excel/',LoanViewSet.as_view({'get':'employee_loan_report_excel'}),name='loan-report-employee-excel'),

    # statistics
    path('company-statistics/',LoanViewSet.as_view({'get':'company_stats'}),name='company-stats'),
    path('employee-statistics/',LoanViewSet.as_view({'get':'employee_stats'}),name='employee-stats'),
]

from service_payroll.reports.urls import (
    advance_dashboard_routes, advance_report_routes, loan_dashboard_routes,
    loan_report_routes, pay_period_dashboard_routes, payroll_record_report_routes,
    payroll_report_routes,
)
from service_payroll.views.application_template_viewset import (
    AdvanceApplicationDocumentViewSet, ApplicationTemplateViewSet,
    EmployeeAdvanceApplicationDocumentViewSet, EmployeeLoanApplicationDocumentViewSet,
    LoanApplicationDocumentViewSet,
)

application_template_routes = [
    path('', ApplicationTemplateViewSet.as_view({'get': 'fetch_all', 'post': 'create_template'}), name='application-templates'),
    path('placeholders/', ApplicationTemplateViewSet.as_view({'get': 'placeholder_catalogue'}), name='application-template-placeholders'),
    path('preview/', ApplicationTemplateViewSet.as_view({'post': 'preview_draft'}), name='application-template-preview-draft'),
    path('<int:pk>/', ApplicationTemplateViewSet.as_view({'get': 'fetch_one', 'patch': 'update_template', 'delete': 'delete_template'}), name='application-template-detail'),
    path('<int:pk>/preview/', ApplicationTemplateViewSet.as_view({'get': 'preview'}), name='application-template-preview'),
    path('<int:pk>/preview/pdf/', ApplicationTemplateViewSet.as_view({'get': 'preview_pdf'}), name='application-template-preview-pdf'),
    path('<int:pk>/set-default/', ApplicationTemplateViewSet.as_view({'post': 'set_default'}), name='application-template-set-default'),
    path('<int:pk>/duplicate/', ApplicationTemplateViewSet.as_view({'post': 'duplicate'}), name='application-template-duplicate'),
]

from service_payroll.views.payroll.bank_advice import (
    BankAdviceTemplateViewSet, BankAdviceViewSet,
)

# Company-authored bank advice layouts. Configured from the payroll settings page,
# which is also the feature they are gated on.
bank_advice_template_routes = [
    path('', BankAdviceTemplateViewSet.as_view({'get': 'fetch_all', 'post': 'create_template'}), name='bank-advice-templates'),
    path('placeholders/', BankAdviceTemplateViewSet.as_view({'get': 'placeholder_catalogue'}), name='bank-advice-template-placeholders'),
    path('preview/', BankAdviceTemplateViewSet.as_view({'post': 'preview_draft'}), name='bank-advice-template-preview-draft'),
    path('<int:pk>/', BankAdviceTemplateViewSet.as_view({'get': 'fetch_one', 'patch': 'update_template', 'delete': 'delete_template'}), name='bank-advice-template-detail'),
    path('<int:pk>/preview/', BankAdviceTemplateViewSet.as_view({'get': 'preview'}), name='bank-advice-template-preview'),
    path('<int:pk>/preview/pdf/', BankAdviceTemplateViewSet.as_view({'get': 'preview_pdf'}), name='bank-advice-template-preview-pdf'),
    path('<int:pk>/set-default/', BankAdviceTemplateViewSet.as_view({'post': 'set_default'}), name='bank-advice-template-set-default'),
    path('<int:pk>/duplicate/', BankAdviceTemplateViewSet.as_view({'post': 'duplicate'}), name='bank-advice-template-duplicate'),
]

# The letters themselves.
bank_advice_routes = [
    path('', BankAdviceViewSet.as_view({'get': 'fetch_all'}), name='bank-advices'),
    path('generate/', BankAdviceViewSet.as_view({'post': 'generate'}), name='bank-advice-generate'),
    path('eligible-employees/', BankAdviceViewSet.as_view({'get': 'eligible_employees'}), name='bank-advice-eligible-employees'),
    path('erp-bank-accounts/', BankAdviceViewSet.as_view({'get': 'erp_bank_accounts'}), name='bank-advice-erp-bank-accounts'),
    path('templates/', BankAdviceViewSet.as_view({'get': 'templates'}), name='bank-advice-template-options'),
    path('<int:pk>/', BankAdviceViewSet.as_view({'get': 'fetch_one', 'patch': 'update_advice', 'delete': 'delete_advice'}), name='bank-advice-detail'),
    path('<int:pk>/pdf/', BankAdviceViewSet.as_view({'get': 'download'}), name='bank-advice-pdf'),
    path('<int:pk>/issue/', BankAdviceViewSet.as_view({'post': 'issue'}), name='bank-advice-issue'),
    path('<int:pk>/cancel/', BankAdviceViewSet.as_view({'post': 'cancel'}), name='bank-advice-cancel'),
]

# The Payroll Disbursement page — paying, part-paying and holding salaries. Distinct from
# `payroll/disbursement-settings/`, which is the company's defaults.
from service_payroll.views.payroll.payroll_disbursement import PayrollDisbursementViewSet
payroll_disbursement_routes = [
    path('utils/', PayrollDisbursementViewSet.as_view({'get': 'utils'}), name='payroll-disbursement-utils'),
    path('runs/', PayrollDisbursementViewSet.as_view({'get': 'runs'}), name='payroll-disbursement-runs'),
    path('summary/', PayrollDisbursementViewSet.as_view({'get': 'summary'}), name='payroll-disbursement-summary'),
    path('settings/', PayrollDisbursementViewSet.as_view({'get': 'read_settings'}), name='payroll-disbursement-read-settings'),
    path('hold-categories/', PayrollDisbursementViewSet.as_view({'get': 'hold_categories'}), name='payroll-disbursement-hold-categories'),
    path('holds/', PayrollDisbursementViewSet.as_view({'get': 'holds'}), name='payroll-disbursement-holds'),
    path('holds/release/', PayrollDisbursementViewSet.as_view({'post': 'release_holds'}), name='payroll-disbursement-release-holds'),
    path('<int:pk>/', PayrollDisbursementViewSet.as_view({'get': 'run_detail'}), name='payroll-disbursement-run'),
    path('<int:pk>/records/', PayrollDisbursementViewSet.as_view({'get': 'records'}), name='payroll-disbursement-records'),
    path('<int:pk>/payments/', PayrollDisbursementViewSet.as_view({'get': 'payments'}), name='payroll-disbursement-payments'),
    path('<int:pk>/disburse/', PayrollDisbursementViewSet.as_view({'post': 'disburse'}), name='payroll-disbursement-disburse'),
    path('<int:pk>/hold/', PayrollDisbursementViewSet.as_view({'post': 'hold'}), name='payroll-disbursement-hold'),
]

# The Download Application button on each details page.
loan_application_routes = [
    path('<int:pk>/application/pdf/', LoanApplicationDocumentViewSet.as_view({'get': 'download'}), name='loan-application-pdf'),
    path('<int:pk>/application/templates/', LoanApplicationDocumentViewSet.as_view({'get': 'options'}), name='loan-application-templates'),
]
employee_loan_application_routes = [
    path('<int:pk>/application/pdf/', EmployeeLoanApplicationDocumentViewSet.as_view({'get': 'download'}), name='employee-loan-application-pdf'),
    path('<int:pk>/application/templates/', EmployeeLoanApplicationDocumentViewSet.as_view({'get': 'options'}), name='employee-loan-application-templates'),
]
advance_application_routes = [
    path('<int:pk>/application/pdf/', AdvanceApplicationDocumentViewSet.as_view({'get': 'download'}), name='advance-application-pdf'),
    path('<int:pk>/application/templates/', AdvanceApplicationDocumentViewSet.as_view({'get': 'options'}), name='advance-application-templates'),
]
employee_advance_application_routes = [
    path('<int:pk>/application/pdf/', EmployeeAdvanceApplicationDocumentViewSet.as_view({'get': 'download'}), name='employee-advance-application-pdf'),
    path('<int:pk>/application/templates/', EmployeeAdvanceApplicationDocumentViewSet.as_view({'get': 'options'}), name='employee-advance-application-templates'),
]

# Per-company module settings — the General tab of each settings page.
from service_payroll.views.module_settings_viewset import (
    AdvanceSettingsViewSet, LoanSettingsViewSet, PayrollDisbursementSettingsViewSet,
    PayrollPaymentCollectionSettingsViewSet,
)


def _module_settings_routes(viewset, prefix):
    return [
        path('', viewset.as_view({'get': 'fetch_company_settings'}), name=f'{prefix}-settings'),
        path('utils/', viewset.as_view({'get': 'utils'}), name=f'{prefix}-settings-utils'),
        path('create/', viewset.as_view({'post': 'create_settings'}), name=f'{prefix}-settings-create'),
        path('<int:pk>/update/', viewset.as_view({'patch': 'update_settings'}), name=f'{prefix}-settings-update'),
        path('<int:pk>/delete/', viewset.as_view({'delete': 'delete_settings'}), name=f'{prefix}-settings-delete'),
        path('<int:pk>/history/', viewset.as_view({'get': 'record_history'}), name=f'{prefix}-settings-history'),
        path('model-history/', viewset.as_view({'get': 'model_history'}), name=f'{prefix}-settings-model-history'),
    ]


loan_settings_routes = _module_settings_routes(LoanSettingsViewSet, 'loan')
advance_settings_routes = _module_settings_routes(AdvanceSettingsViewSet, 'advance')
disbursement_settings_routes = _module_settings_routes(
    PayrollDisbursementSettingsViewSet, 'payroll-disbursement')
payroll_payment_collection_settings_routes = _module_settings_routes(
    PayrollPaymentCollectionSettingsViewSet, 'payroll-payment-collection')



# Emergency Advance & Early Payouts routes
from service_payroll.views.salary.emergency_advance_payout.emergency_advance_payout_viewset import (
    EmergencyAdvancePayoutViewSet,
)
emergency_advance_payout_routes = [
    path('utils/', EmergencyAdvancePayoutViewSet.as_view({'get': 'utils'}), name='emergency-advance-payout-utils'),
    path('employee-context/', EmergencyAdvancePayoutViewSet.as_view({'get': 'employee_context'}), name='emergency-advance-payout-employee-context'),
    path('creation-state/', EmergencyAdvancePayoutViewSet.as_view({'get': 'creation_state'}), name='emergency-advance-payout-creation-state'),
    path('fetch-all/', EmergencyAdvancePayoutViewSet.as_view({'get': 'fetch_all'}), name='emergency-advance-payout-fetch-all'),
    path('summary/', EmergencyAdvancePayoutViewSet.as_view({'get': 'summary'}), name='emergency-advance-payout-summary'),
    path('for-run/', EmergencyAdvancePayoutViewSet.as_view({'get': 'for_run'}), name='emergency-advance-payout-for-run'),
    path('<int:pk>/fetch/', EmergencyAdvancePayoutViewSet.as_view({'get': 'fetch'}), name='emergency-advance-payout-fetch'),
    path('<int:pk>/resolution/', EmergencyAdvancePayoutViewSet.as_view({'get': 'resolution'}), name='emergency-advance-payout-resolution'),
    path('<int:pk>/resolve/payroll/', EmergencyAdvancePayoutViewSet.as_view({'post': 'resolve_via_payroll'}), name='emergency-advance-payout-resolve-payroll'),
    path('<int:pk>/resolve/advance/', EmergencyAdvancePayoutViewSet.as_view({'post': 'start_advance'}), name='emergency-advance-payout-resolve-advance'),
    path('bulk-resolution/', EmergencyAdvancePayoutViewSet.as_view({'get': 'bulk_resolution'}), name='emergency-advance-payout-bulk-resolution'),
    path('bulk-resolve/payroll/', EmergencyAdvancePayoutViewSet.as_view({'post': 'bulk_resolve_via_payroll'}), name='emergency-advance-payout-bulk-resolve-payroll'),
    path('bulk-resolve/advance/', EmergencyAdvancePayoutViewSet.as_view({'post': 'bulk_start_advance'}), name='emergency-advance-payout-bulk-resolve-advance'),
    path('create/', EmergencyAdvancePayoutViewSet.as_view({'post': 'create_record'}), name='emergency-advance-payout-create'),
    path('bulk-create/', EmergencyAdvancePayoutViewSet.as_view({'post': 'bulk_create'}), name='emergency-advance-payout-bulk-create'),
    path('<int:pk>/update/', EmergencyAdvancePayoutViewSet.as_view({'patch': 'update_record', 'put': 'update_record'}), name='emergency-advance-payout-update'),
    path('<int:pk>/delete/', EmergencyAdvancePayoutViewSet.as_view({'delete': 'delete_record'}), name='emergency-advance-payout-delete'),
    path('<int:pk>/history/', EmergencyAdvancePayoutViewSet.as_view({'get': 'get_instant_history'}), name='emergency-advance-payout-history'),
    path('model-history/', EmergencyAdvancePayoutViewSet.as_view({'get': 'get_model_history'}), name='emergency-advance-payout-model-history'),
]

# Payroll sync issues: payroll inputs changed after a run was calculated.
from service_payroll.views.payroll.payroll_sync_issue import PayrollSyncIssueViewSet
payroll_sync_issue_routes = [
    path('for-run/', PayrollSyncIssueViewSet.as_view({'get': 'for_run'}), name='payroll-sync-issues-for-run'),
    path('<int:pk>/dismiss/', PayrollSyncIssueViewSet.as_view({'post': 'dismiss'}), name='payroll-sync-issues-dismiss'),
]

# Employees the last whole-run calculation skipped.
from service_payroll.views.payroll.payroll_calculation_skip import PayrollCalculationSkipViewSet
payroll_calculation_skip_routes = [
    path('for-run/', PayrollCalculationSkipViewSet.as_view({'get': 'for_run'}), name='payroll-calculation-skips-for-run'),
    path('<int:pk>/dismiss/', PayrollCalculationSkipViewSet.as_view({'post': 'dismiss'}), name='payroll-calculation-skips-dismiss'),
]

# My Payroll Payment Collection (employee self-service) routes
from service_payroll.views.payroll.payroll_payment_collection.my_payroll_payment_collection_viewset import (
    MyPayrollPaymentCollectionViewSet,
)
my_payroll_payment_collection_routes = [
    path('utils/', MyPayrollPaymentCollectionViewSet.as_view({'get': 'utils'}), name='my-payment-collection-utils'),
    path('fetch-all/', MyPayrollPaymentCollectionViewSet.as_view({'get': 'fetch_all'}), name='my-payment-collection-fetch-all'),
    path('<int:pk>/fetch/', MyPayrollPaymentCollectionViewSet.as_view({'get': 'fetch'}), name='my-payment-collection-fetch'),
    path('create/', MyPayrollPaymentCollectionViewSet.as_view({'post': 'create_request'}), name='my-payment-collection-create'),
    path('<int:pk>/update/', MyPayrollPaymentCollectionViewSet.as_view({'put': 'update_request', 'patch': 'update_request'}), name='my-payment-collection-update'),
    path('<int:pk>/delete/', MyPayrollPaymentCollectionViewSet.as_view({'delete': 'delete_request'}), name='my-payment-collection-delete'),
    path('<int:pk>/submit/', MyPayrollPaymentCollectionViewSet.as_view({'post': 'submit_request'}), name='my-payment-collection-submit'),
    path('<int:pk>/application/pdf/', MyPayrollPaymentCollectionViewSet.as_view({'get': 'download_application'}), name='my-payment-collection-application-pdf'),
    path('<int:pk>/application/templates/', MyPayrollPaymentCollectionViewSet.as_view({'get': 'application_templates'}), name='my-payment-collection-application-templates'),
]

# Payroll Payment Collection (HR / admin on behalf of employees) routes
from service_payroll.views.payroll.payroll_payment_collection.employee_payroll_payment_collection_viewset import (
    EmployeePayrollPaymentCollectionViewSet,
)
employee_payroll_payment_collection_routes = [
    path('utils/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'utils'}), name='payment-collection-utils'),
    path('fetch-all/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'fetch_all'}), name='payment-collection-fetch-all'),
    path('<int:pk>/fetch/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'fetch'}), name='payment-collection-fetch'),
    path('create/', EmployeePayrollPaymentCollectionViewSet.as_view({'post': 'create_request'}), name='payment-collection-create'),
    path('<int:pk>/update/', EmployeePayrollPaymentCollectionViewSet.as_view({'put': 'update_request', 'patch': 'update_request'}), name='payment-collection-update'),
    path('<int:pk>/delete/', EmployeePayrollPaymentCollectionViewSet.as_view({'delete': 'delete_request'}), name='payment-collection-delete'),
    path('<int:pk>/submit/', EmployeePayrollPaymentCollectionViewSet.as_view({'post': 'submit_request'}), name='payment-collection-submit'),
    path('<int:pk>/mark-as-paid/', EmployeePayrollPaymentCollectionViewSet.as_view({'post': 'mark_as_paid'}), name='payment-collection-mark-as-paid'),
    path('<int:pk>/history/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'get_instant_history'}), name='payment-collection-instant-history'),
    path('model-history/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'get_mode_history'}), name='payment-collection-model-history'),
    path('<int:pk>/application/pdf/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'download_application'}), name='payment-collection-application-pdf'),
    path('<int:pk>/application/templates/', EmployeePayrollPaymentCollectionViewSet.as_view({'get': 'application_templates'}), name='payment-collection-application-templates'),
]

# Main URL patterns
urlpatterns = [
    path('payroll-settings/', include(payroll_settings_routes)),
    path('pay-periods/', include(pay_period_routes)),
    # The pay-period detail dashboard — payroll's entry point for a period.
    path('pay-periods/', include(pay_period_dashboard_routes)),

    path('salary-grades/', include(salary_grade_routes)),
    path('payroll-groups/', include(payroll_group_routes)),
    path('allowance-types/', include(allowance_type_routes)),
    path('deduction-types/', include(deduction_type_routes)),
    path('salary-structures/', include(salary_structure_routes)),
    path('employee-salary-structures/', include(employee_salary_structure_routes)),
    path('employee-allowances/', include(employee_allowance_routes)),
    path('employee-deductions/', include(employee_deduction_routes)),

    path('overtime-types/', include(overtime_type_routes)),
    path('overtime-records/', include(overtime_record_routes)),
    
    path('bonus-types/', include(bonus_type_routes)),
    path('bonus-records/', include(bonus_record_routes)),
    path('loan-types/', include(loan_type_routes)),
    # path('loan-approvals/',include(loan_approval_routes)),
    path('loan-repayments/', include(loan_repayment_routes)),
    path('analytics/', include(loan_analytics_routes)),
    path('calculator/', include(loan_calculator_routes)),
    path('reports/', include(loan_reporting_routes)),
    path('salary-advances/', include(salary_advance_routes)),

    path('payroll-runs/', include(payroll_run_routes)),
    path('payroll-records/reports/', include(payroll_record_report_routes)),
    path('payroll-records/', include(payroll_record_routes)),
    path('my-payroll-payment-collection/', include(my_payroll_payment_collection_routes)),
    path('payroll-payment-collection/', include(employee_payroll_payment_collection_routes)),
    path('emergency-advance-payouts/', include(emergency_advance_payout_routes)),
    path('payroll-sync-issues/', include(payroll_sync_issue_routes)),
    path('payroll-calculation-skips/', include(payroll_calculation_skip_routes)),
    path('payment-methods/', include(payment_method_routes)),
    #Tax Management
    path('tax/',include(tax_routes)),
    path('tax-brackets/', include(tax_bracket_routes)),
    path('manual-tax/',include(manual_tax_routes)),

    #loans
    path('loan/',include(loan)),
    path('loan/employee/',include(employee_loan)),

    # Section-spec report hubs (report_engine). Mounted under each module's own
    # prefix so the two carry separate permission features.
    path('loan/reports/', include(loan_report_routes)),
    path('salary-advances/reports/', include(advance_report_routes)),
    path('payroll/reports/', include(payroll_report_routes)),

    # One-call company dashboards, replacing loan-analytics' seven.
    path('loan/dashboard/', include(loan_dashboard_routes)),
    path('salary-advances/dashboard/', include(advance_dashboard_routes)),

    # Per-company module settings (template enforcement, disbursement defaults).
    path('loan/settings/', include(loan_settings_routes)),
    path('salary-advances/settings/', include(advance_settings_routes)),
    path('payroll/disbursement-settings/', include(disbursement_settings_routes)),
    path('payroll-payment-collection/settings/', include(payroll_payment_collection_settings_routes)),

    # Salary advice letters and the layouts they are rendered from.
    path('payroll/bank-advice-templates/', include(bank_advice_template_routes)),
    path('payroll/bank-advice/', include(bank_advice_routes)),
    path('payroll/disbursement/', include(payroll_disbursement_routes)),

    # Company-authored application templates, shared by both modules.
    path('application-templates/', include(application_template_routes)),
    path('loan/', include(loan_application_routes)),
    path('loan/employee/', include(employee_loan_application_routes)),
    path('salary-advances/', include(advance_application_routes)),
    path('salary-advances/employee/', include(employee_advance_application_routes)),

]