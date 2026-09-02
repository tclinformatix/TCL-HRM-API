from celery import Celery
import os

from tcl_hrm_api.settings_module import setup_settings_module

# Also loads .env, so the REDIS_*/PROJECT_ENVIRONMENT reads below see it.
setup_settings_module()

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

# Attendance ingestion runs every 60 seconds and must not queue behind a multi-day
# BioTime resync or an Excel export on the shared pool - nor behind the thousands of
# individual ERP webhook deliveries a large sync emits.
#
# Routing is opt-in and defaults to the *existing* default queue, so this changes
# nothing until a worker is actually consuming the new one. Point CELERY_ATTENDANCE_QUEUE
# at a dedicated queue only after adding a worker for it:
#
#     celery -A tcl_hrm_api worker -Q production_hrm_attendance_queue -c 2
#
# Setting it without that worker would strand every attendance task.
_attendance_queue = os.environ.get('CELERY_ATTENDANCE_QUEUE')
if _attendance_queue:
    app.conf.task_routes = {
        'attendance.tasks.poll_biotime_punches': {'queue': _attendance_queue},
        'attendance.tasks.poll_all_biotime_punches': {'queue': _attendance_queue},
        'attendance.tasks.reconcile_all_biotime_punches': {'queue': _attendance_queue},
        'attendance.tasks.sweep_all_biotime_punches': {'queue': _attendance_queue},
        'attendance.tasks.drain_attendance_recompute_queue': {'queue': _attendance_queue},
    }

app.autodiscover_tasks()

@app.task(bind=True)
def debug_task(self):
    print(f'Request: {self.request!r}')