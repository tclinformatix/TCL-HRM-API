from django.apps import AppConfig


class SalaryAppraisalConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'salary_appraisal'

    def ready(self):
        import salary_appraisal.signals