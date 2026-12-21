#!/bin/bash
# Set up staging on the server. Run once, as root, after reading README.md:
#
#   bash setup.sh --user     # the user and its folder, which the rest goes in
#   bash setup.sh            # everything but nginx and certificates
#   bash setup.sh --nginx    # those, once DNS points here
#
# Only adds: a Postgres role that can reach nothing but staging's databases, those three
# databases, the user nexora-staging in /srv/nexora-staging, units named nexora-staging-*,
# /usr/local/sbin/nexora-staging-ctl with its sudoers file, and one nginx file.
# Run it from a copy only root can change (README.md), never from /srv/nexora-staging.
# Safe to run again. Production's files, databases and services are not touched.
set -euo pipefail

ROOT=/srv/nexora-staging
HERE=$(cd "$(dirname "$0")" && pwd)
DOMAIN=tclinformatix.com
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
case $HERE/ in $ROOT/*) echo "Run it from root's own copy (README.md)."; exit 1 ;; esac
# Everything in $ROOT is done as its owner: root follows none of its links, runs none of its code.
staging() { (cd "$ROOT" && sudo -H -u nexora-staging "$@"); }

if [ "${1:-}" = --user ]; then
  id nexora-staging >/dev/null 2>&1 \
    || useradd --system --user-group --create-home --home-dir "$ROOT" --shell /bin/bash nexora-staging
  chmod 755 "$ROOT"
  exit
fi
id nexora-staging >/dev/null 2>&1 || { echo "Run setup.sh --user first."; exit 1; }

if [ "${1:-}" = --nginx ]; then
  mkdir -p /var/www/html
  install -m 644 "$HERE/nginx.conf" /etc/nginx/sites-available/nexora-staging
  ln -sf ../sites-available/nexora-staging /etc/nginx/sites-enabled/nexora-staging
  # A file nginx rejects would stop production's next reload too: take it out again.
  nginx -t || { rm /etc/nginx/sites-enabled/nexora-staging; echo "nginx rejected it; removed."; exit 1; }
  systemctl reload nginx
  certbot --nginx --non-interactive --redirect -d staging-hrm-api.$DOMAIN -d staging-erp-api.$DOMAIN -d staging-hrm.$DOMAIN -d staging-ai.$DOMAIN
  exit
fi

for f in hrm-api erp-api ai frontend; do
  [ -d "$ROOT/$f/.git" ] || { echo "Clone the staging branch into $ROOT/$f first (README.md)."; exit 1; }
done
for f in hrm-api/.env erp-api/.env ai/.env frontend/.env.production.local demo.env; do
  [ -s "$ROOT/$f" ] || { echo "Missing $ROOT/$f (README.md, examples/)."; exit 1; }
  grep -q CHANGE_ME "$ROOT/$f" && { echo "$ROOT/$f still has a CHANGE_ME."; exit 1; }
  staging chmod 600 "$f"
done

# The password is the one in the .env files, so there is only one place to set it.
PASSWORD=$(sed -n "s/^PROD_DATABASE_PASSWORD=['\"]\?\([^'\"]*\)['\"]\?$/\1/p" "$ROOT/hrm-api/.env")
[ -n "$PASSWORD" ] || { echo "No PROD_DATABASE_PASSWORD in $ROOT/hrm-api/.env"; exit 1; }
REDIS_PASSWORD=$(sed -n "s/^REDIS_SERVER_PASSWORD=['\"]\?\([^'\"]*\)['\"]\?$/\1/p" "$ROOT/hrm-api/.env")
[[ $REDIS_PASSWORD =~ ^[A-Za-z0-9_-]{20,}$ ]] || { echo "REDIS_SERVER_PASSWORD: 20 or more letters and digits."; exit 1; }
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

install -m 755 "$HERE/nexora-staging-ctl" /usr/local/sbin/nexora-staging-ctl
echo 'nexora-staging ALL=(root) NOPASSWD: /usr/local/sbin/nexora-staging-ctl' > /etc/sudoers.d/nexora-staging.new
chmod 440 /etc/sudoers.d/nexora-staging.new
visudo -cqf /etc/sudoers.d/nexora-staging.new
mv /etc/sudoers.d/nexora-staging.new /etc/sudoers.d/nexora-staging

install -m 644 "$HERE"/units/nexora-staging* /etc/systemd/system/
systemctl daemon-reload
# Before the migrations: some use the cache.
staging bash -c 'umask 077; mkdir -p redis; cat > redis/redis.conf' <<CONF
bind 127.0.0.1
port 6390
dir $ROOT/redis
requirepass $REDIS_PASSWORD
maxmemory 200mb
maxmemory-policy noeviction
CONF
systemctl enable --now nexora-staging-redis
systemctl restart nexora-staging-redis

for app in hrm-api erp-api ai; do
  staging bash -ec "cd $app
    [ -x venv/bin/python ] || python3 -m venv venv   # 3.12, as production
    venv/bin/pip install --quiet -r requirements.txt gunicorn
    mkdir -p static staticfiles Media_Files logs
    if [ $app = erp-api ]; then mkdir -p nexora_erp/static nexora_erp/logs; fi
    venv/bin/python manage.py check
    venv/bin/python manage.py migrate --noinput"   # one at a time: production shares the host
done

for unit in "$HERE"/units/*.service; do
  name=$(basename "$unit" .service)
  # The web app has nothing to serve until its first deploy builds it.
  [ "$name" = nexora-staging-web ] && { systemctl enable "$name"; continue; }
  systemctl enable --now "$name"
done
systemctl --no-pager list-units 'nexora-staging-*'
