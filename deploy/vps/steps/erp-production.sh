# erp → production. Moved verbatim from TCL ERP API/.github/workflows/deploy.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -e

cd /root/app/nexora/backend/erp-api.tclinformatix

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
# Migrations come from the repository. Generating them on the
# server wrote files nobody reviewed and that diverge from git.
python3 manage.py migrate
sudo systemctl restart erp-api.tclinformatix.socket erp-api.tclinformatix.service nginx
supervisorctl restart erp-celery-worker erp-celery-beat
echo "Deployment complete!"
