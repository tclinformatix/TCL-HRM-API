FROM python:3.11.16-slim-trixie

WORKDIR /src/app/nexora/backend/hrm-api/

COPY . .

RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 8000

CMD ["python3","manage.py","runserver","8000"]
# for production
# CMD ["gunicorn", "tcl_hrm_api.wsgi:application", "--bind", "0.0.0.0:8000"]