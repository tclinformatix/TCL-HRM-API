from celery import shared_task
from django.utils import timezone
from datetime import timedelta
from core_hr.models import DocumentRequest
from employee.models import EmployeeContactInformation
from notification.service import NotificationService
from notification.models import Notification
from utils.services.email.automated_email_service import AutomatedEmailService
import logging

logger = logging.getLogger('document_request')

@shared_task
def test_celery_connection():
    """
    Simple test task to verify Celery is working
    """
    logger.info("Test Celery task executed successfully")
    return "Celery is working correctly!"

@shared_task(bind=True, max_retries=3)
def send_document_reminders(self):
    """
    Send reminders for document requests due tomorrow
    """
    try:
        tomorrow = timezone.now().date() + timedelta(days=1)
        
        upcoming_requests = DocumentRequest.objects.filter(
            submission_deadline__date=tomorrow,
        ).select_related('assigned_to', 'requester', 'document_type')
        
        processed_count = 0
        failed_count = 0
        
        logger.info(f"Found {upcoming_requests.count()} document requests due tomorrow")
        
        for doc_request in upcoming_requests:
            if not doc_request.assigned_to:
                continue
                
            try:
                notification = Notification.objects.create(
                    title=f"Reminder: Document Request Due Tomorrow - {doc_request.document_type}",
                    description=f"Your document request is due tomorrow ({doc_request.submission_deadline.strftime('%B %d, %Y')})",
                    notification_type='warning'
                )
                
                service = NotificationService()
                if doc_request.assigned_to.user_account:
                    service.send_to_user(notification, doc_request.assigned_to.user_account)
                
                try:
                    contact_info = EmployeeContactInformation.objects.get(employee_id=doc_request.assigned_to)
                    emails_to_send = []
                    
                    if contact_info.employee_personal_email:
                        emails_to_send.append(contact_info.employee_personal_email)
                    if contact_info.employee_office_email:
                        emails_to_send.append(contact_info.employee_office_email)
                        
                except EmployeeContactInformation.DoesNotExist:
                    emails_to_send = []
                    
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
                    
                    # text_content = f"""
                    #     Hello {doc_request.assigned_to.employee_first_name},

                    #     ⚠️ REMINDER: Document Request Due Tomorrow ⚠️

                    #     This is a friendly reminder that you have a document request due tomorrow:

                    #     Details:
                    #     - Document Type: {doc_request.document_type.document_type_name}
                    #     - Requested by: {doc_request.requester.username}
                    #     - Priority: {doc_request.priority.upper()}
                    #     - Purpose: {doc_request.purpose}
                    #     - Description: {doc_request.request_description or 'No description provided'}
                    #     - Deadline: {doc_request.submission_deadline.strftime('%B %d, %Y at %I:%M %p')}

                    #     Please ensure you submit the required documents before the deadline.
                    # """
                    
                    success, message, log_id = AutomatedEmailService.send_email(
                        to_emails=emails_to_send,
                        subject=f"⚠️ REMINDER: Document Request Due Tomorrow - {doc_request.document_type}",
                        # text_content=text_content,
                        purpose='reminder',
                        template_name='document_request_reminder_email',
                        context_data=email_context
                    )
                    
                    if success:
                        logger.info(f"Reminder sent to {doc_request.assigned_to.employee_id} for request {doc_request.id}")
                        processed_count += 1
                    else:
                        logger.error(f"Failed to send reminder to {doc_request.assigned_to.employee_id}: {message}")
                        failed_count += 1
                        
            except Exception as e:
                logger.error(f"Error sending reminder for request {doc_request.id}: {e}")
                failed_count += 1
                continue
        
        result = f"Document reminder task completed. Processed {processed_count} reminders. Failed: {failed_count}"
        logger.info(result)
        return result
        
    except Exception as exc:
        logger.error(f"Error in send_document_reminders task: {exc}")
        raise self.retry(exc=exc, countdown=60 * 5)

@shared_task(bind=True, max_retries=3)
def send_reminder_for_specific_request(self, document_request_id):
    """
    Send reminder for a specific document request if it's due tomorrow
    """
    try:
        doc_request = DocumentRequest.objects.select_related(
            'assigned_to', 'requester', 'document_type'
        ).get(id=document_request_id)
        
        if not doc_request.assigned_to:
            logger.warning(f"No assigned user for document request {document_request_id}")
            return "No assigned user"
        
        tomorrow = timezone.now().date() + timedelta(days=1)
        if doc_request.submission_deadline.date() != tomorrow:
            logger.info(f"Document request {document_request_id} not due tomorrow")
            return "Not due tomorrow"
        
        notification = Notification.objects.create(
            title=f"Reminder: Document Request Due Tomorrow - {doc_request.document_type}",
            description=f"Your document request is due tomorrow ({doc_request.submission_deadline.strftime('%B %d, %Y')})",
            notification_type='warning'
        )
        
        service = NotificationService()
        if doc_request.assigned_to.user_account:
            service.send_to_user(notification, doc_request.assigned_to.user_account)
        
        try:
            contact_info = EmployeeContactInformation.objects.get(employee_id=doc_request.assigned_to)
            emails_to_send = []
            
            if contact_info.employee_personal_email:
                emails_to_send.append(contact_info.employee_personal_email)
            if contact_info.employee_office_email:
                emails_to_send.append(contact_info.employee_office_email)
                
        except EmployeeContactInformation.DoesNotExist:
            emails_to_send = []
            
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
            
            # text_content = f"""
            #     Hello {doc_request.assigned_to.employee_first_name},

            #     ⚠️ REMINDER: Document Request Due Tomorrow ⚠️

            #     This is a friendly reminder that you have a document request due tomorrow:

            #     Details:
            #     - Document Type: {doc_request.document_type.document_type_name}
            #     - Requested by: {doc_request.requester.username}
            #     - Priority: {doc_request.priority.upper()}
            #     - Purpose: {doc_request.purpose}
            #     - Description: {doc_request.request_description or 'No description provided'}
            #     - Deadline: {doc_request.submission_deadline.strftime('%B %d, %Y at %I:%M %p')}

            #     Please ensure you submit the required documents before the deadline.
            # """
            
            success, message, log_id = AutomatedEmailService.send_email(
                to_emails=emails_to_send,
                subject=f"⚠️ REMINDER: Document Request Due Tomorrow - {doc_request.document_type}",
                # text_content=text_content,
                purpose='reminder',
                template_name='document_request_reminder_email',
                context_data=email_context
            )
            
            if success:
                logger.info(f"Reminder sent to {doc_request.assigned_to.employee_id} for request {doc_request.id}")
                return f"Reminder sent successfully to {doc_request.assigned_to.employee_id}"
            else:
                logger.error(f"Failed to send reminder to {doc_request.assigned_to.employee_id}: {message}")
                return f"Failed to send reminder: {message}"
        else:
            logger.warning(f"No email addresses found for {doc_request.assigned_to.employee_id}")
            return "No email addresses found"
            
    except DocumentRequest.DoesNotExist:
        logger.error(f"Document request {document_request_id} not found")
        return "Document request not found"
    except Exception as exc:
        logger.error(f"Error in send_reminder_for_specific_request task: {exc}")
        raise self.retry(exc=exc, countdown=60 * 5)