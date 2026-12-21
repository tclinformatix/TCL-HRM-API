# hrm → staging. Moved verbatim from TCL HRM API/.github/workflows/deploy-staging.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -eo pipefail
cd /srv/nexora-staging/hrm-api
git fetch origin staging
git reset --hard origin/staging
venv/bin/pip install -r requirements.txt --quiet
venv/bin/python manage.py check
venv/bin/python manage.py migrate --noinput
venv/bin/python manage.py register_sync_schedules
venv/bin/python manage.py register_attendance_schedules
sudo /usr/local/sbin/nexora-staging-ctl hrm
# Once the web and ERP are up this finds every permission; before that,
# what it can. The seeder then grants the demo user all there are.
venv/bin/python manage.py reconcile_permissions --apply || true
set -a; . ../demo.env; set +a
venv/bin/python manage.py seed_demo_company
# The default employee role, held by every employee: without it the
# Default Permissions page has nothing to show. Idempotent.
venv/bin/python manage.py seed_default_permissions --apply
