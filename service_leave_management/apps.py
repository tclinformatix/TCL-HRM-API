from django.apps import AppConfig


class ServiceLeaveManagementConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'service_leave_management'

    def ready(self):
        import service_leave_management.signals
        from service_leave_management.utils.utils_encashment.utils_signatory_handler import register as _register_leave_encashment_signatory_handler
        _register_leave_encashment_signatory_handler()