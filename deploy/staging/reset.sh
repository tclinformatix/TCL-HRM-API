#!/bin/bash
# Empty staging's HRM and ERP databases and seed them again, by hand
# (.github/workflows/reset-staging.yml). Everything entered on staging is lost. The commands refuse any database but staging's.
set -eo pipefail
[ "$(id -un)" = nexora-staging ] || { echo "Run as nexora-staging."; exit 1; }

ROOT=/srv/nexora-staging
ctl() { sudo /usr/local/sbin/nexora-staging-ctl "$1"; }
hrm() { (cd $ROOT/hrm-api && venv/bin/python manage.py "$@"); }
erp() { (cd $ROOT/erp-api && venv/bin/python manage.py "$@"); }

set -a; . $ROOT/demo.env; set +a
ctl stop
# Whatever happens below, staging comes back up.
trap 'ctl start' EXIT

hrm reset_staging --yes
erp reset_staging --yes
hrm register_sync_schedules
hrm register_attendance_schedules
erp register_sync_schedules
ctl start-apis
sleep 10

hrm reconcile_permissions --apply
hrm seed_demo_company
hrm seed_default_permissions --apply
erp seed_demo_company
