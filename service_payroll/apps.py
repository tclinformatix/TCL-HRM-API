from django.apps import AppConfig


class ServicePayrollConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'service_payroll'

    def ready(self):
        """Import signals when the app is ready"""
        import service_payroll.signals