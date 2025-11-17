from django.apps import AppConfig


class ServiceLeaveManagementConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'service_leave_management'

    def ready(self):
        import service_leave_management.signals