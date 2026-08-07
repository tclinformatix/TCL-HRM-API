from django.apps import AppConfig


class AttendanceConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'attendance'

    def ready(self):
        """Import signals when the app is ready"""
        import attendance.signals
        from attendance.utils.utils_regularization.utils_regularization_signatory import register as _register_regularization_request_signatory_handler
        _register_regularization_request_signatory_handler()