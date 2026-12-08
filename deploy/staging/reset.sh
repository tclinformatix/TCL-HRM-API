#!/bin/bash
# Empty staging's HRM and ERP databases and seed them again, by hand
# (.github/workflows/reset-staging.yml). Everything entered on staging is lost. The commands refuse any database but staging's.
set -eo pipefail

ROOT=/root/app/nexora/staging
hrm() { (cd $ROOT/hrm-api && venv/bin/python manage.py "$@"); }
erp() { (cd $ROOT/erp-api && venv/bin/python manage.py "$@"); }
SERVICES="nexora-staging-hrm nexora-staging-erp"
BACKGROUND="nexora-staging-hrm-worker nexora-staging-hrm-beat nexora-staging-erp-worker nexora-staging-erp-beat"

set -a; . $ROOT/demo.env; set +a
systemctl stop $SERVICES $BACKGROUND
# Whatever happens below, staging comes back up.
trap 'systemctl start $SERVICES $BACKGROUND' EXIT

hrm reset_staging --yes
erp reset_staging --yes
hrm register_sync_schedules
hrm register_attendance_schedules
erp register_sync_schedules
systemctl start $SERVICES
sleep 10

hrm reconcile_permissions --apply
hrm seed_demo_company
erp seed_demo_company
