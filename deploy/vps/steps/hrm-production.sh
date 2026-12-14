# hrm → production. Moved verbatim from TCL HRM API/.github/workflows/deploy.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -e

cd /root/app/nexora/backend/hrm-api.tclinformatix

# Retry only the network steps. Everything after them runs under
# set -e: a step that fails stops the deploy before the services
# restart, so the old version keeps serving. (Inside an
# `until deploy` loop bash ignores set -e, which used to restart
# the services on a half-finished deploy.)
MAX_RETRIES=3
RETRY_DELAY=600
ATTEMPT=0
until git pull origin production && venv/bin/pip install -r requirements.txt --quiet; do
  ATTEMPT=$((ATTEMPT + 1))
  if [ "$ATTEMPT" -ge "$MAX_RETRIES" ]; then
    echo "Fetching code/dependencies failed $MAX_RETRIES times. Deployment aborted."
    exit 1
  fi
  echo "Attempt $ATTEMPT failed. Retrying in 10 minutes..."
  sleep $RETRY_DELAY
done

source venv/bin/activate
# Loads the production settings: stops here if .env is missing a
# required value (e.g. SECRET_KEY still a django-insecure placeholder).
python3 manage.py check
# Migrations come from the repository; never generate them on the server.
python3 manage.py migrate
# Self-healing: create any Feature/Action/Permission the new code
# requires. Only ever ADDS rows (deactivation is opt-in and off),
# so a deploy can never revoke access.
python3 manage.py reconcile_permissions --apply
# Periodic tasks are django_celery_beat rows, not a static beat_schedule,
# so they only exist if something creates them. Neither of these had ever
# run here, which means the outbox drain/cleanup schedules were absent in
# production. Both commands are update_or_create and safe to repeat.
python3 manage.py register_sync_schedules
python3 manage.py register_attendance_schedules
sudo systemctl restart hrm-api.tclinformatix.socket hrm-api.tclinformatix.service nginx
supervisorctl restart hrm-celery-worker hrm-celery-beat
# Then fail loudly if anything is still ungrantable — e.g. ERP was
# unreachable, so its decorators were never seen and the run was
# incomplete. Runs after the restart so it marks the deploy red
# without holding back the new code.
python3 manage.py reconcile_permissions --check
echo "Deployment complete!"
