from django.apps import AppConfig


class ServicePayrollConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'service_payroll'

    def ready(self):
        """Import signals when the app is ready"""
        from . import signals  # noqa: F401
        from service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler import register as _register_salary_advance_signatory_handler
        from service_payroll.utils._utils_loan.utils_loan_signatory_handler import register as _register_employee_loan_signatory_handler
        from service_payroll.utils.utils_payroll.utils_payroll_signatory_handler import register as _register_payroll_run_signatory_handler
        from service_payroll.utils.utils_payroll_payment_collection.utils_payroll_payment_collection_signatory_handler import register as _register_payroll_payment_collection_signatory_handler
        from service_payroll.utils._utils_loan.settlement.signatory_handler import register as _register_loan_settlement_signatory_handler
        _register_payroll_payment_collection_signatory_handler()
        _register_loan_settlement_signatory_handler()
        _register_salary_advance_signatory_handler()
        _register_employee_loan_signatory_handler()
        _register_payroll_run_signatory_handler()

        from service_payroll import payroll_sync
        payroll_sync.setup()

        from service_payroll.utils.utils_emergency_advance_payout.resolution import (
            connect_signals as _connect_emergency_record_signals,
        )
        _connect_emergency_record_signals()