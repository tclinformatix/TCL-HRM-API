import smtplib
import logging
import time
import traceback
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from django.template import Template, Context
from django.conf import settings
from django.utils import timezone
from utils.models import EmailAccounts, EmailTemplate,EmailLog
from system_manager.exceptions.exception_manager import ExceptionManager
from utils.services.email.inline_images import resolve_inline_images

class AutomatedEmailService:
    """
    Email service for sending emails with comprehensive error handling and status tracking.
    """
    MAX_RETRY_ATTEMPTS = 3
    
    @staticmethod
    def get_email_account(purpose):
        """Get appropriate email account based on purpose"""
        try:
            account = EmailAccounts.objects.filter(purpose=purpose, is_active=True).first()
            if not account:
                # Fallback to default account if specific purpose not found
                account = EmailAccounts.objects.filter(purpose='default', is_active=True).first()
            return account
        except Exception as e:
            logger = logging.getLogger('email_service')
            logger.error(f"Error retrieving email account: {str(e)}")
            return None
    
    @staticmethod
    def get_email_template(template_name, purpose=None):
        """Get email template by name and optionally purpose"""
        query = {'name': template_name}
        if purpose:
            query['purpose'] = purpose
        
        try:
            return EmailTemplate.objects.filter(**query).first()
        except Exception as e:
            logger = logging.getLogger('email_service')
            logger.error(f"Error retrieving email template: {str(e)}")
            return None
    
    @staticmethod
    def render_template(template_content, context_data):
        """Render a template with provided context data safely"""
        try:
            template = Template(template_content)
            context = Context(context_data)
            return template.render(context)
        except Exception as e:
            logger = logging.getLogger('email_service')
            logger.error(f"Error rendering template: {str(e)}")
            return template_content  # Return original content as fallback

    @staticmethod
    def _html_part(html_content, inline_images):
        """The HTML body, wrapped with its inline images when there are any.

        Without images this is the plain text/html part as before; with them it
        is a multipart/related so ``cid:`` references resolve in mail clients.
        """
        html = MIMEText(html_content, 'html')
        if not inline_images:
            return html
        related = MIMEMultipart('related')
        related.attach(html)
        for cid, content, subtype in inline_images:
            image = MIMEImage(content, _subtype=subtype)
            image.add_header('Content-ID', f'<{cid}>')
            image.add_header('Content-Disposition', 'inline', filename=f'{cid}.{subtype}')
            related.attach(image)
        return related
    
    @classmethod
    def send_email(cls, to_emails, subject, text_content=None, html_content=None, purpose='default', 
                template_name=None, context_data=None, from_email=None, reply_to=None, 
                attachments=None, track=True, retry_failed=False):
        """
        Send email with comprehensive error handling and tracking
        
        Args:
            to_emails: Single email or list of emails
            subject: Email subject
            text_content: Plain text content
            html_content: HTML content (optional)
            purpose: Email purpose (for selecting account)
            template_name: Name of template to use (optional)
            context_data: Context data for template rendering
            from_email: Custom from email (optional)
            reply_to: Reply-to email address (optional)
            attachments: List of attachments (optional)
            track: Whether to track email sending in database
            retry_failed: Whether to retry failed emails
            
        Returns:
            Tuple: (success, message, log_id)
        """
        logger = logging.getLogger('email_service')
        exception_manager = ExceptionManager(
            error_class='utils.services.email.automated_jobs.AutomatedEmailService', 
            error_function='send_email'
        )
        
        if isinstance(to_emails, str):
            to_emails = [to_emails]
        
        # Create email log if tracking is enabled
        email_log = None
        if track:
            email_log = EmailLog.objects.create(
                to_emails=','.join(to_emails),
                subject=subject,
                purpose=purpose,
                template_name=template_name if template_name else '',
                status='PENDING'
            )
        
        # Get the appropriate email account
        email_account = cls.get_email_account(purpose)
        if not email_account:
            error_msg = "No suitable email account found"
            logger.error(error_msg)
            
            if email_log:
                email_log.status = 'FAILED'
                email_log.error_message = error_msg
                email_log.save()
                
            return False, error_msg, email_log.id if email_log else None
        
        # Use template if provided
        inline_images = []
        try:
            context_data, inline_images = resolve_inline_images(context_data)
            if template_name and context_data:
                template = cls.get_email_template(template_name, purpose)
                if template:
                    subject = cls.render_template(template.subject, context_data)
                    text_content = cls.render_template(template.body_text, context_data)
                    if template.body_html:
                        html_content = cls.render_template(template.body_html, context_data)
                else:
                    logger.warning(f"Email template '{template_name}' not found")
        except Exception as e:
            error_msg = f"Error processing email template: {str(e)}"
            logger.error(error_msg)
            exception_manager.create_error_log(
                error_type=str(type(e).__name__),
                error_message=error_msg,
                error_traceback=traceback.format_exc(),
            )
            
            if email_log:
                email_log.status = 'FAILED'
                email_log.error_message = error_msg
                email_log.save()
                
            return False, error_msg, email_log.id if email_log else None
        
        # Create email message
        try:
            msg = MIMEMultipart('alternative')
            msg['Subject'] = subject
            msg['From'] = from_email or email_account.email_address
            msg['To'] = ', '.join(to_emails)
            
            if reply_to:
                msg['Reply-To'] = reply_to
            
            # Attach text and HTML parts
            msg.attach(MIMEText(text_content, 'plain'))
            if html_content:
                msg.attach(cls._html_part(html_content, inline_images))
            
            # Add file attachments if provided
            if attachments:
                for attachment in attachments:
                    if isinstance(attachment, dict) and 'filename' in attachment and 'content' in attachment:
                        part = MIMEApplication(attachment['content'])
                        part.add_header('Content-Disposition', 'attachment', filename=attachment['filename'])
                        msg.attach(part)
        except Exception as e:
            error_msg = f"Error creating email message: {str(e)}"
            logger.error(error_msg)
            exception_manager.create_error_log(
                error_type=str(type(e).__name__),
                error_message=error_msg,
                error_traceback=traceback.format_exc(),
            )
            
            if email_log:
                email_log.status = 'FAILED'
                email_log.error_message = error_msg
                email_log.save()
                
            return False, error_msg, email_log.id if email_log else None
        
        # Send the email
        try:
            logger.info(f"Sending email from {email_account.email_address} to {', '.join(to_emails)}")
            
            # Connect to SMTP server
            if email_account.use_ssl:
                server = smtplib.SMTP_SSL(email_account.smtp_server, email_account.smtp_port)
            else:
                server = smtplib.SMTP(email_account.smtp_server, email_account.smtp_port)
                
            if email_account.use_tls:
                server.starttls()
            
            # Set debug level if in development
            if settings.DEBUG:
                server.set_debuglevel(1)
                
            # Login
            server.login(email_account.username, email_account.password)
            
            # Send the email
            server.sendmail(msg['From'], to_emails, msg.as_string())
            server.quit()
            
            # Update email log
            if email_log:
                email_log.status = 'SENT'
                email_log.sent_at = timezone.now()
                email_log.save()
                
            success_msg = f"Email sent successfully to {', '.join(to_emails)}"
            logger.info(success_msg)
            return True, success_msg, email_log.id if email_log else None
            
        except smtplib.SMTPAuthenticationError as e:
            error_msg = f"SMTP Authentication Error: {str(e)}"
            logger.error(error_msg)
            
            # This is a configuration error, so no point in retrying
            if email_log:
                email_log.status = 'FAILED'
                email_log.error_message = error_msg
                email_log.save()
                
            exception_manager.create_error_log(
                error_type="SMTPAuthenticationError",
                error_message=error_msg,
                error_traceback=traceback.format_exc(),
            )
            
            return False, error_msg, email_log.id if email_log else None
            
        except smtplib.SMTPServerDisconnected as e:
            error_msg = f"SMTP Server Disconnected: {str(e)}"
            logger.error(error_msg)
            
            # Server connection issue, might be temporary
            if email_log:
                if retry_failed and email_log.retry_count < cls.MAX_RETRY_ATTEMPTS:
                    email_log.status = 'RETRY'
                    email_log.retry_count += 1
                else:
                    email_log.status = 'FAILED'
                email_log.error_message = error_msg
                email_log.save()
                
            exception_manager.create_error_log(
                error_type="SMTPServerDisconnected",
                error_message=error_msg,
                error_traceback=traceback.format_exc(),
            )
            
            return False, error_msg, email_log.id if email_log else None
            
        except Exception as e:
            error_msg = f"Failed to send email: {str(e)}"
            logger.error(error_msg)
            
            if email_log:
                if retry_failed and email_log.retry_count < cls.MAX_RETRY_ATTEMPTS:
                    email_log.status = 'RETRY'
                    email_log.retry_count += 1
                else:
                    email_log.status = 'FAILED'
                email_log.error_message = error_msg
                email_log.save()
                
            exception_manager.create_error_log(
                error_type=str(type(e).__name__),
                error_message=error_msg,
                error_traceback=traceback.format_exc(),
            )
            
            return False, error_msg, email_log.id if email_log else None
            
    @classmethod
    def send_bulk_emails(cls, email_list, delay_between=0.3):
        """
        Send a batch of emails through a single reused SMTP connection.

        email_list: list of dicts with keys:
            to_emails (list|str), subject (str), template_name (str),
            context_data (dict), purpose (str), from_email (str, optional)

        Returns list of (success, message, log_id) — one entry per email.
        On per-email failure the connection is probed and reconnected before
        continuing, so one bad address does not abort the whole batch.
        """
        logger = logging.getLogger('email_service')
        if not email_list:
            return []

        purpose = email_list[0].get('purpose', 'default')
        email_account = cls.get_email_account(purpose)
        if not email_account:
            error_msg = "No suitable email account found"
            return [(False, error_msg, None)] * len(email_list)

        def _open_connection():
            if email_account.use_ssl:
                conn = smtplib.SMTP_SSL(email_account.smtp_server, email_account.smtp_port)
            else:
                conn = smtplib.SMTP(email_account.smtp_server, email_account.smtp_port)
            if email_account.use_tls:
                conn.starttls()
            conn.login(email_account.username, email_account.password)
            return conn

        results = []
        server = None
        # Every payslip in a batch carries the same company logo; read it once.
        inline_image_cache = {}
        try:
            server = _open_connection()

            for idx, email_data in enumerate(email_list):
                email_log = None
                try:
                    to_emails = email_data['to_emails']
                    if isinstance(to_emails, str):
                        to_emails = [to_emails]
                    subject = email_data['subject']
                    template_name = email_data.get('template_name')
                    context_data, inline_images = resolve_inline_images(
                        email_data.get('context_data'), cache=inline_image_cache,
                    )
                    from_email = email_data.get('from_email')

                    email_log = EmailLog.objects.create(
                        to_emails=','.join(to_emails),
                        subject=subject,
                        purpose=purpose,
                        template_name=template_name or '',
                        status='PENDING',
                    )

                    text_content = None
                    html_content = None
                    if template_name and context_data:
                        template = cls.get_email_template(template_name, purpose)
                        if template:
                            subject = cls.render_template(template.subject, context_data)
                            text_content = cls.render_template(template.body_text, context_data)
                            if template.body_html:
                                html_content = cls.render_template(template.body_html, context_data)

                    msg = MIMEMultipart('alternative')
                    msg['Subject'] = subject
                    msg['From'] = from_email or email_account.email_address
                    msg['To'] = ', '.join(to_emails)
                    msg.attach(MIMEText(text_content or '', 'plain'))
                    if html_content:
                        msg.attach(cls._html_part(html_content, inline_images))

                    server.sendmail(msg['From'], to_emails, msg.as_string())

                    email_log.status = 'SENT'
                    email_log.sent_at = timezone.now()
                    email_log.save()

                    results.append((True, f"Sent to {', '.join(to_emails)}", email_log.id))
                    logger.info(f"Bulk send [{idx + 1}/{len(email_list)}] → {', '.join(to_emails)}")

                    if idx < len(email_list) - 1:
                        time.sleep(delay_between)

                except Exception as e:
                    error_msg = f"Failed to send to {email_data.get('to_emails')}: {str(e)}"
                    logger.error(error_msg)
                    if email_log:
                        email_log.status = 'FAILED'
                        email_log.error_message = error_msg
                        email_log.save()
                    results.append((False, error_msg, email_log.id if email_log else None))

                    # Reconnect if the connection dropped mid-batch
                    try:
                        server.noop()
                    except Exception:
                        logger.warning("SMTP connection lost — reconnecting")
                        try:
                            server = _open_connection()
                        except Exception as reconnect_err:
                            logger.error(f"SMTP reconnect failed: {reconnect_err}")

        finally:
            if server:
                try:
                    server.quit()
                except Exception:
                    pass

        return results

    @classmethod
    def retry_failed_emails(cls):
        """
        Retry sending emails that previously failed
        
        Returns:
            dict: Statistics about retry attempts
        """
        stats = {
            'total': 0,
            'success': 0,
            'failed': 0
        }
        
        # Get emails marked for retry with retry_count less than maximum
        retry_emails = EmailLog.objects.filter(
            status='RETRY', 
            retry_count__lt=cls.MAX_RETRY_ATTEMPTS
        ).order_by('created_at')
        
        stats['total'] = retry_emails.count()
        
        for email in retry_emails:
            # Retrieve original email details
            to_list = email.to_emails.split(',')
            
            # Try to get the template if it was used
            template = None
            context_data = None
            if email.template_name:
                template = cls.get_email_template(email.template_name, email.purpose)
                # We would need to store context data to properly retry with templates
                # This is a simplified version
            
            # For simplicity, we're using a generic message for retries
            # In a real implementation, you'd want to store the original message content
            success, message, _ = cls.send_email(
                to_emails=to_list,
                subject=f"[RETRY] {email.subject}",
                text_content="This is a retry of a previously failed email.",
                purpose=email.purpose,
                track=True,  # Create a new log entry
                retry_failed=False  # Don't retry this retry
            )
            
            if success:
                # Update the original email log
                email.status = 'SENT'
                email.sent_at = timezone.now()
                email.save()
                stats['success'] += 1
            else:
                # If we've reached max retries, mark as failed
                if email.retry_count >= cls.MAX_RETRY_ATTEMPTS - 1:
                    email.status = 'FAILED'
                email.retry_count += 1
                email.save()
                stats['failed'] += 1
                
        return stats

    @staticmethod
    def verify_smtp_connection(email_account_id=None):
        """
        Verify SMTP connection settings for an email account
        
        Args:
            email_account_id: ID of email account to verify, or None for default
            
        Returns:
            Tuple: (success, message)
        """
        try:
            # Get the email account
            if email_account_id:
                try:
                    account = EmailAccounts.objects.get(id=email_account_id)
                except EmailAccounts.DoesNotExist:
                    return False, "No email account found"
            else:
                account = EmailAccounts.objects.filter(purpose='default', is_active=True).first()
                
            if not account:
                return False, "No email account found"
                    
            # Try connecting to the SMTP server
            if account.use_ssl:
                server = smtplib.SMTP_SSL(account.smtp_server, account.smtp_port)
            else:
                server = smtplib.SMTP(account.smtp_server, account.smtp_port)
                    
            if account.use_tls:
                server.starttls()
                    
            # Try login
            server.login(account.username, account.password)
            
            # Close connection
            server.quit()
            
            return True, "SMTP connection verified successfully"
            
        except smtplib.SMTPAuthenticationError:
            return False, "SMTP authentication failed. Check username and password."
            
        except smtplib.SMTPConnectError:
            return False, "Failed to connect to SMTP server. Check server and port settings."
            
        except Exception as e:
            return False, f"SMTP verification failed: {str(e)}"

    # Helper function for manually checking email status    
    def check_email_status(email_log_id):
        """
        Check the status of a sent email
        
        Args:
            email_log_id: ID of the email log to check
            
        Returns:
            dict: Email status information
        """
        try:
            email_log = EmailLog.objects.get(id=email_log_id)
            return {
                'status': email_log.status,
                'subject': email_log.subject,
                'to': email_log.to_emails,
                'sent_at': email_log.sent_at,
                'error': email_log.error_message,
                'retry_count': email_log.retry_count
            }
        except EmailLog.DoesNotExist:
            return {'error': 'Email log not found'}
        except Exception as e:
            return {'error': f'Error checking email status: {str(e)}'}