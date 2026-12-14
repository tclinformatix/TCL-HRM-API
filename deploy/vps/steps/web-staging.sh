# web → staging. Moved verbatim from Nexora Frontend/.github/workflows/deploy-staging.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -eo pipefail
cd /srv/nexora-staging/frontend
git fetch origin staging
git reset --hard origin/staging
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"
npm ci
# Runs the build with a memory limit: production shares the host.
sudo /usr/local/sbin/nexora-staging-ctl build-web
sudo /usr/local/sbin/nexora-staging-ctl web
