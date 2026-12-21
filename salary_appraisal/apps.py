from django.apps import AppConfig


class SalaryAppraisalConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'salary_appraisal'

    def ready(self):
        import salary_appraisal.signals
        from salary_appraisal.utils.utils_signatory_handler import register as _register_salary_increment_request_signatory_handler
        _register_salary_increment_request_signatory_handler()
        from salary_appraisal.utils.utils_appraisal_signatory_handler import register as _register_salary_appraisal_signatory_handler
        _register_salary_appraisal_signatory_handler()
