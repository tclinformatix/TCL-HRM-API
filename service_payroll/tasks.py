from celery import shared_task
from datetime import date
from .models import PayrollSettings
import logging
from utils.services.email.automated_email_service import AutomatedEmailService
logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=3, autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, rate_limit='10/m')
def send_payroll_email(self, to_emails, subject, template_name, context_data, purpose):
    try:
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails=to_emails,
            subject=subject,
            template_name=template_name,
            context_data=context_data,
            purpose=purpose
        )

    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_jitter=True)
def send_payroll_email_chunk(self, email_chunk):
    """
    Send a batch of payroll emails through a single reused SMTP connection.
    email_chunk: list of email payload dicts (to_emails, subject, template_name, context_data, purpose).
    """
    try:
        AutomatedEmailService.send_bulk_emails(email_chunk, delay_between=0.3)
    except Exception as exc:
        raise self.retry(exc=exc)

@shared_task
def auto_update_fiscal_years(company_id=None):
    """
    Automatically update fiscal year dates if current date is past fiscal_end.
    Can run for all companies or one company.
    """
    today = date.today()
    settings = PayrollSettings.objects.all()

    if company_id:
        settings = settings.filter(company__id=company_id)

    updated = 0
    for setting in settings:
        if today > setting.fiscal_end:
            setting.fiscal_start = setting.fiscal_start.replace(year=setting.fiscal_start.year + 1)
            setting.fiscal_end = setting.fiscal_end.replace(year=setting.fiscal_end.year + 1)
            setting.save()
            updated += 1
            logger.info(f"Fiscal year updated for company {setting.company.name} to {setting.fiscal_start} - {setting.fiscal_end}")

    return {'updated_companies': updated}
