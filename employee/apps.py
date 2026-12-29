from django.apps import AppConfig


class EmployeeConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'employee'

    def ready(self):
        from employee.utils.utils_employee_resignation.utils_signatory_handler import register as _register_employee_resignation_signatory_handler
        from employee.utils.utils_employee_termination.utils_signatory_handler import register as _register_employee_termination_signatory_handler
        from employee.utils.utils_employee_working_location_transfer.utils_signatory_handler import register as _register_employee_working_location_transfer_signatory_handler
        from employee.utils.utils_employee_investment.utils_signatory_handler import register as _register_employee_investment_signatory_handler
        from employee.utils.utils_employee_onboarding.utils_signatory_handler import register as _register_employee_onboarding_signatory_handler
        _register_employee_resignation_signatory_handler()
        _register_employee_termination_signatory_handler()
        _register_employee_working_location_transfer_signatory_handler()
        _register_employee_investment_signatory_handler()
        _register_employee_onboarding_signatory_handler()
