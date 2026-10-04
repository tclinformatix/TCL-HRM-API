from celery import Celery
import os

from tcl_hrm_api.settings_module import setup_settings_module

# Also loads .env, so the settings module sees the REDIS_*/PROJECT_ENVIRONMENT values.
setup_settings_module()

app = Celery('tcl_hrm_api')

# Broker and result backend come from CELERY_BROKER_URL / CELERY_RESULT_BACKEND
# in the settings module, so the worker and the web app always agree.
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