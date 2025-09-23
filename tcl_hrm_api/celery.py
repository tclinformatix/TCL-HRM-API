from celery import Celery
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tcl_hrm_api.settings.base')

app = Celery('tcl_hrm_api')

redis_password = os.environ.get('REDIS_SERVER_PASSWORD')
vps_ip = os.environ.get('VPS_SERVER_IP')
redis_port = os.environ.get('REDIS_SERVER_PORT')

if os.environ.get('PROJECT_ENVIRONMENT')=='production':
    broker_url = f"redis://:{redis_password}@localhost:{redis_port}/0"
else:
    broker_url = f"redis://:{redis_password}@{vps_ip}:{redis_port}/0"
app.conf.broker_url = broker_url
app.conf.result_backend = broker_url

app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')