from celery import shared_task
import logging

from utils.services.email.automated_email_service import AutomatedEmailService
logger = logging.getLogger(__name__)

@shared_task(bind=True,max_retries=3,autoretry_for=(Exception,),retry_backoff=True,retry_jitter=True)
def send_email(self,to_emails, subject, template_name, context_data, purpose):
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