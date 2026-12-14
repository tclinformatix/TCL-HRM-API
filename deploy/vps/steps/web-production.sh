# web → production. Moved verbatim from Nexora Frontend/.github/workflows/deploy.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -e

# Non-interactive SSH doesn't load .bashrc, so load nvm manually
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"

cd /root/app/nexora/frontend/hrm.tclinformatix

# Retry only the network step (git pull), not the build
MAX_RETRIES=3
RETRY_DELAY=600
ATTEMPT=0

until git pull origin production; do
  ATTEMPT=$((ATTEMPT + 1))
  if [ "$ATTEMPT" -ge "$MAX_RETRIES" ]; then
    echo "git pull failed $MAX_RETRIES times. Deployment aborted."
    exit 1
  fi
  echo "git pull attempt $ATTEMPT failed. Retrying in 10 minutes..."
  sleep $RETRY_DELAY
done

# Build while the old version keeps serving traffic
# Lowest CPU and disk priority (added 2026-12-13): live traffic always comes first.
nice -n 10 ionice -c2 -n7 npm ci
nice -n 10 ionice -c2 -n7 npm run build

# Only swap to the new build once it succeeded
pm2 restart hrm.tclinformatix --update-env

echo "Client deployment complete!"
