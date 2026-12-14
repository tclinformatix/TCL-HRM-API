#!/bin/bash
# Installs nexora-deploy, its steps and its mailer. Run as root, from root's own clone:
#
#   git -C /root/nexora-staging-setup pull && bash /root/nexora-staging-setup/deploy/vps/install.sh
#
# Run it again after changing anything in deploy/vps/. It never overwrites mail.env.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)

install -d -m 755 /usr/local/lib/nexora-deploy /usr/local/lib/nexora-deploy/steps
install -m 644 "$HERE"/steps/*.sh /usr/local/lib/nexora-deploy/steps/
install -m 644 "$HERE/notify.py" /usr/local/lib/nexora-deploy/notify.py
install -m 755 "$HERE/nexora-deploy" /usr/local/sbin/nexora-deploy
install -d -m 750 /var/log/nexora-deploy

# Mail settings: readable by root and by staging's deploys, nobody else.
install -d -m 750 -g nexora-staging /etc/nexora-deploy
if [ ! -e /etc/nexora-deploy/mail.env ]; then
  install -m 640 -g nexora-staging /dev/null /etc/nexora-deploy/mail.env
  cat >/etc/nexora-deploy/mail.env <<'EOF'
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=CHANGE_ME@gmail.com
SMTP_PASSWORD=CHANGE_ME
MAIL_TO=CHANGE_ME@gmail.com
EOF
  echo "Fill in /etc/nexora-deploy/mail.env (Gmail address, app password, recipients)."
fi
install -d -m 755 -o nexora-staging -g nexora-staging /srv/nexora-staging/deploy-logs

bash -n /usr/local/sbin/nexora-deploy
for f in /usr/local/lib/nexora-deploy/steps/*.sh; do bash -n "$f"; done
python3 -m py_compile /usr/local/lib/nexora-deploy/notify.py
echo "nexora-deploy installed."
