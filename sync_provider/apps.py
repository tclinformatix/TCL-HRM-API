from django.apps import AppConfig

class SyncProviderConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sync_provider'
    
    def ready(self):
        import sync_provider.signals
        return sync_provider.signals