# core_hr/tasks.py

from celery import shared_task
from datetime import date, timedelta
from .models import DocumentRequest
from employee.models import EmployeeContactInformation
from notification.service import NotificationService
from notification.models import Notification
from utils.services.email.automated_email_service import AutomatedEmailService
import logging
from datetime import datetime, timedelta
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task
def send_document_reminders():
    """
    Send reminders for document requests due in exactly 2 minutes.
    """
    
    now = timezone.now()
    email_service = AutomatedEmailService()
    
    # Look for documents due exactly 2 minutes from now
    two_minutes_from_now = now + timedelta(minutes=2)
    two_minutes_end = two_minutes_from_now + timedelta(minutes=1)
    
    upcoming_requests = DocumentRequest.objects.filter(
        submission_deadline__range=(two_minutes_from_now, two_minutes_end),
    ).select_related('assigned_to', 'requester', 'document_type')
    
    processed = 0
    failed = 0
    
    for doc_request in upcoming_requests:
        if not doc_request.assigned_to:
            continue
            
        try:
            # Create in-app notification
            notification = Notification.objects.create(
                title=f"Reminder: Document Request Due in 2 Minutes - {doc_request.document_type}",
                description=f"Your document request is due in 2 minutes ({doc_request.submission_deadline.strftime('%B %d, %Y at %I:%M %p')})",
                notification_type='warning'
            )
            
            service = NotificationService()
            if doc_request.assigned_to.user_account:
                service.send_to_user(notification, doc_request.assigned_to.user_account)
            
            # Send email notification
            contact_info = EmployeeContactInformation.objects.filter(employee_id=doc_request.assigned_to).first()
            if contact_info:
                emails_to_send = []
                if contact_info.employee_personal_email:
                    emails_to_send.append(contact_info.employee_personal_email)
                if contact_info.employee_office_email:
                    emails_to_send.append(contact_info.employee_office_email)
                
                if emails_to_send:
                    email_context = {
                        'assigned_user_name': doc_request.assigned_to.employee_first_name,
                        'requester_name': doc_request.requester.username,
                        'document_type': doc_request.document_type.document_type_name,
                        'priority': doc_request.priority,
                        'purpose': doc_request.purpose,
                        'request_description': doc_request.request_description or 'No description provided',
                        'submission_deadline': doc_request.submission_deadline,
                        'request_id': doc_request.id,
                        'deadline_date': doc_request.submission_deadline.strftime('%B %d, %Y at %I:%M %p')
                    }
                    
                    success, message, log_id = email_service.send_email(
                        to_emails=emails_to_send,
                        subject=f"⚠️ URGENT: Document Request Due in 2 Minutes - {doc_request.document_type}",
                        purpose='notification',
                        template_name='document_request_reminder_email',
                        context_data=email_context
                    )
                    
                    if success:
                        processed += 1
                        logger.info(f"2-minute reminder sent to {doc_request.assigned_to.employee_id} for request {doc_request.id}")
                    else:
                        failed += 1
                        logger.error(f"Failed to send 2-minute reminder to {doc_request.assigned_to.employee_id}: {message}")
                else:
                    failed += 1
            else:
                failed += 1
                
        except Exception as e:
            failed += 1
            logger.error(f"Error sending 2-minute reminder for request {doc_request.id}: {e}")
    
    logger.info(f"Document 2-minute reminder task completed. Processed {processed} reminders. Failed: {failed}")
    return {'processed_reminders': processed, 'failed_reminders': failed, 'total_found': upcoming_requests.count()}