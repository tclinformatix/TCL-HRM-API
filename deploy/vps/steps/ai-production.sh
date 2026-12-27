# ai → production. Moved verbatim from Nexora Agentic AI/.github/workflows/deploy.yml (the appleboy ssh-action
# script) on 2026-12-13; nexora-deploy runs it with bash, logs it and mails the result.
set -e

cd /root/app/nexora/backend/nexora.ai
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
python3 manage.py check
python3 manage.py migrate
sudo systemctl restart nexora.ai.service nginx
supervisorctl restart nexora-ai-celery-worker nexora-ai-celery-beat
echo "Deployment complete!"
