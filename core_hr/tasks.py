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
import pytz

logger = logging.getLogger(__name__)


@shared_task
def send_document_reminders():
    """
    Send reminders for document requests due in exactly 2 days.
    """
    
    now = timezone.now()
    
    # Look for documents due in exactly 2 days (48 hours)
    two_days_from_now = now + timedelta(days=2)
    # Use a 2-hour window to catch documents (more reasonable than 10 seconds)
    two_days_end = two_days_from_now + timedelta(hours=2)
    
    # Debug logging
    logger.info(f"Current time: {now}")
    logger.info(f"Looking for documents due between {two_days_from_now} and {two_days_end}")
    
    upcoming_requests = DocumentRequest.objects.filter(
        submission_deadline__range=(two_days_from_now, two_days_end),
        assigned_to__isnull=False
    ).select_related('assigned_to', 'requester', 'document_type')
    
    logger.info(f"Found {upcoming_requests.count()} documents in range")
    
    processed = 0
    failed = 0
    
    for doc_request in upcoming_requests:
        logger.info(f"Processing document {doc_request.id} for {doc_request.assigned_to.employee_id}")
        
        # Check if we already sent a 2-day reminder for this specific document request
        # Look for reminders sent in the last 24 hours to avoid duplicates
        twenty_four_hours_ago = now - timedelta(hours=24)
        recent_reminder = Notification.objects.filter(
            title=f"Reminder: Document Request Due in 2 Days - {doc_request.document_type}",
            created_at__gte=twenty_four_hours_ago
        ).exists()
        
        if recent_reminder:
            logger.info(f"2-day reminder already sent for document {doc_request.id}, skipping")
            continue
        
        try:
            # Convert deadline to Bangladesh time (UTC+6) for display
            bangladesh_tz = pytz.timezone('Asia/Dhaka')
            deadline_bangladesh = doc_request.submission_deadline.astimezone(bangladesh_tz)
            
            # Create in-app notification
            notification = Notification.objects.create(
                title=f"Reminder: Document Request Due in 2 Days - {doc_request.document_type}",
                description=f"Your document request is due in 2 days ({deadline_bangladesh.strftime('%B %d, %Y at %I:%M %p')}). Please prepare and submit your documents soon.",
                notification_type='info'  # Changed from 'warning' to 'info' since it's 2 days ahead
            )
            
            service = NotificationService()
            if doc_request.assigned_to.user_account:
                service.send_to_user(notification, doc_request.assigned_to.user_account)
                logger.info(f"In-app notification sent for request {doc_request.id}")
            
            # Send email notification
            logger.info(f"Looking for contact info for employee_id: {doc_request.assigned_to}")
            try:
                contact_info = EmployeeContactInformation.objects.get(employee_id=doc_request.assigned_to)
                emails_to_send = []
                
                # Add personal email (required field)
                if contact_info.employee_personal_email:
                    emails_to_send.append(contact_info.employee_personal_email)
                
                # Add office email if exists (optional field)
                if contact_info.employee_office_email:
                    emails_to_send.append(contact_info.employee_office_email)
                    
                logger.info(f"Found contact info: personal={contact_info.employee_personal_email}, office={contact_info.employee_office_email}")
                        
            except EmployeeContactInformation.DoesNotExist:
                emails_to_send = []
                logger.warning(f"Contact information not found for employee {doc_request.assigned_to}")
                failed += 1
                continue
                
            if emails_to_send:
                logger.info(f"Sending emails to: {emails_to_send}")
                
                email_context = {
                    'assigned_user_name': doc_request.assigned_to.employee_first_name,
                    'requester_name': doc_request.requester.username,
                    'document_type': doc_request.document_type.document_type_name,
                    'priority': doc_request.priority,
                    'purpose': doc_request.purpose,
                    'request_description': doc_request.request_description or 'No description provided',
                    'submission_deadline': doc_request.submission_deadline,
                    'request_id': doc_request.id,
                    'deadline_date': deadline_bangladesh.strftime('%B %d, %Y at %I:%M %p'),
                    'days_remaining': 2  # Added this for email template
                }
                
                success, message, log_id = AutomatedEmailService.send_email(
                    to_emails=emails_to_send,
                    subject=f"📋 Reminder: Document Request Due in 2 Days - {doc_request.document_type}",
                    purpose='notification',
                    template_name='document_request_reminder_email',
                    context_data=email_context
                )
                
                if success:
                    processed += 1
                    logger.info(f"2-day reminder sent to {doc_request.assigned_to.employee_id} for request {doc_request.id}")
                else:
                    failed += 1
                    logger.error(f"Failed to send 2-day reminder to {doc_request.assigned_to.employee_id}: {message}")
            else:
                failed += 1
                logger.warning(f"No email addresses found for employee {doc_request.assigned_to}")
                
        except Exception as e:
            failed += 1
            logger.error(f"Error sending 2-day reminder for request {doc_request.id}: {e}")
    
    logger.info(f"Document 2-day reminder task completed. Processed {processed} reminders. Failed: {failed}")
    return {'processed_reminders': processed, 'failed_reminders': failed, 'total_found': upcoming_requests.count()}