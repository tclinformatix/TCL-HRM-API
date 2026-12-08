#!/bin/bash
# Set up staging on the server. Run once, as root, after reading README.md:
#
#   bash setup.sh            # everything but nginx and certificates
#   bash setup.sh --nginx    # those, once DNS points here
#
# Only adds: a Postgres role that can reach nothing but staging's databases, those three
# databases, /root/app/nexora/staging, units named nexora-staging-*, and one nginx file.
# Safe to run again. Production's files, databases and services are not touched.
set -euo pipefail

ROOT=/root/app/nexora/staging
HERE=$(cd "$(dirname "$0")" && pwd)
DOMAIN=tclinformatix.com
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }

if [ "${1:-}" = --nginx ]; then
  mkdir -p /var/www/html
  install -m 644 "$HERE/nginx.conf" /etc/nginx/sites-available/nexora-staging
  ln -sf ../sites-available/nexora-staging /etc/nginx/sites-enabled/nexora-staging
  # A file nginx rejects would stop production's next reload too: take it out again.
  nginx -t || { rm /etc/nginx/sites-enabled/nexora-staging; echo "nginx rejected it; removed."; exit 1; }
  systemctl reload nginx
  certbot --nginx -d staging-hrm-api.$DOMAIN -d staging-erp-api.$DOMAIN -d staging-hrm.$DOMAIN -d staging-ai.$DOMAIN
  exit
fi

for f in hrm-api erp-api ai frontend; do
  [ -d "$ROOT/$f/.git" ] || { echo "Clone the staging branch into $ROOT/$f first (README.md)."; exit 1; }
done
for f in hrm-api/.env erp-api/.env ai/.env frontend/.env.production.local demo.env; do
  [ -s "$ROOT/$f" ] || { echo "Missing $ROOT/$f (README.md, examples/)."; exit 1; }
  grep -q CHANGE_ME "$ROOT/$f" && { echo "$ROOT/$f still has a CHANGE_ME."; exit 1; }
  chmod 600 "$ROOT/$f"
done

# The password is the one in the .env files, so there is only one place to set it.
PASSWORD=$(sed -n "s/^PROD_DATABASE_PASSWORD=['\"]\?\([^'\"]*\)['\"]\?$/\1/p" "$ROOT/hrm-api/.env")
[ -n "$PASSWORD" ] || { echo "No PROD_DATABASE_PASSWORD in $ROOT/hrm-api/.env"; exit 1; }
sql() { (cd / && sudo -u postgres psql -v ON_ERROR_STOP=1 -v password="$PASSWORD" "$@"); }
sql -tAc "SELECT 1 FROM pg_roles WHERE rolname='nexora_staging'" | grep -q 1 \
  || sql -c "CREATE ROLE nexora_staging LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE CONNECTION LIMIT 30"
echo "ALTER ROLE nexora_staging PASSWORD :'password'" | sql
for db in TCL-HRM-STAGING TCL-ERP-STAGING NEXORA-AI-STAGING; do
  sql -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 || sql -c "CREATE DATABASE \"$db\" OWNER nexora_staging"
done
# PUBLIC may connect to any database by default, production's included.
echo "Databases nexora_staging can connect to, other than its own (production's should not be here; README.md):"
sql -tAc "SELECT datname FROM pg_database WHERE datallowconn AND datname NOT LIKE '%-STAGING'
          AND has_database_privilege('nexora_staging', datname, 'CONNECT')"

for app in hrm-api erp-api ai; do
  [ -x "$ROOT/$app/venv/bin/python" ] || python3.11 -m venv "$ROOT/$app/venv"
  "$ROOT/$app/venv/bin/pip" install --quiet -r "$ROOT/$app/requirements.txt" gunicorn
  mkdir -p "$ROOT/$app/static" "$ROOT/$app/staticfiles" "$ROOT/$app/Media_Files" "$ROOT/$app/logs"
  # One migration at a time: all three share the host with production.
  (cd "$ROOT/$app" && venv/bin/python manage.py check && venv/bin/python manage.py migrate --noinput)
done
mkdir -p "$ROOT/erp-api/nexora_erp/static" "$ROOT/erp-api/nexora_erp/logs"

install -m 644 "$HERE"/units/nexora-staging* /etc/systemd/system/
systemctl daemon-reload
for unit in "$HERE"/units/*.service; do
  name=$(basename "$unit" .service)
  # The web app has nothing to serve until its first deploy builds it.
  [ "$name" = nexora-staging-web ] && { systemctl enable "$name"; continue; }
  systemctl enable --now "$name"
done
systemctl --no-pager list-units 'nexora-staging-*'
