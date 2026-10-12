FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Dependencies first, so code changes reuse this layer.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# BASE_DIR is /app: Media_Files there is a PersistentVolume in Kubernetes.
RUN useradd --uid 1000 --create-home appuser \
    && mkdir -p Media_Files staticfiles logs \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# daphne, not gunicorn: asgi.py serves Channels WebSockets (notification, attendance).
# DJANGO_SETTINGS_MODULE must be set at runtime (asgi.py defaults to a package, not a settings module).
CMD ["daphne", "-b", "0.0.0.0", "-p", "8000", "tcl_hrm_api.asgi:application"]
