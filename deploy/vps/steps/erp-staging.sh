# erp → staging. Moved verbatim from TCL ERP API/.github/workflows/deploy-staging.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -eo pipefail
cd /srv/nexora-staging/erp-api
git fetch origin staging
git reset --hard origin/staging
venv/bin/pip install -r requirements.txt --quiet
venv/bin/python manage.py check
venv/bin/python manage.py migrate --noinput
sudo /usr/local/sbin/nexora-staging-ctl erp
venv/bin/python manage.py register_sync_schedules
venv/bin/python manage.py seed_demo_company
