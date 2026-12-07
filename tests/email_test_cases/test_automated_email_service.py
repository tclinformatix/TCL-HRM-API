import unittest
from unittest import mock
from django.test import TestCase
from django.utils import timezone
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
from django.template import Template, Context

from utils.models import EmailAccounts, EmailTemplate
from utils.services.email.automated_email_service import AutomatedEmailService, EmailLog
from system_manager.exceptions.exception_manager import ExceptionManager


class MockSMTP:
    """Mock SMTP server for testing"""
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.connected = True
        self.authenticated = False
        self.debug_level = 0
        self.sent_messages = []
    
    def set_debuglevel(self, level):
        self.debug_level = level
    
    def login(self, username, password):
        if username == "invalid_user" or password == "invalid_password":
            raise smtplib.SMTPAuthenticationError(535, "Authentication failed")
        self.authenticated = True
    
    def sendmail(self, from_addr, to_addrs, msg):
        if not self.connected:
            raise smtplib.SMTPServerDisconnected("Server disconnected")
        self.sent_messages.append((from_addr, to_addrs, msg))
    
    def quit(self):
        self.connected = False
        return True
    
    def starttls(self):
        return True


class MockSMTPSSL(MockSMTP):
    """Mock SMTP_SSL server for testing"""
    pass


class TestEmailLog(TestCase):
    """Test the EmailLog model"""
    
    def test_email_log_creation(self):
        """Test that an EmailLog can be created with proper defaults"""
        log = EmailLog.objects.create(
            to_emails="test@example.com",
            subject="Test Subject"
        )
        
        self.assertEqual(log.status, "PENDING")
        self.assertEqual(log.retry_count, 0)
        self.assertIsNone(log.sent_at)
        self.assertEqual(log.to_emails, "test@example.com")


class TestAutomatedEmailService(TestCase):
    """Test the AutomatedEmailService class"""
    
    def setUp(self):
        """Set up test data"""
        # Create test email account
        self.email_account = EmailAccounts.objects.create(
            purpose="default",
            email_address="test@example.com",
            username="test_user",
            password="test_password",
            smtp_server="smtp.example.com",
            smtp_port=587,
            use_tls=True,
            use_ssl=False,
            is_active=True
        )
        
        # Create special purpose email account
        self.special_account = EmailAccounts.objects.create(
            purpose="notifications",
            email_address="notify@example.com",
            username="notify_user",
            password="notify_password",
            smtp_server="smtp.example.com",
            smtp_port=587,
            use_tls=True,
            use_ssl=False,
            is_active=True
        )
        
        # Create inactive email account
        self.inactive_account = EmailAccounts.objects.create(
            purpose="inactive",
            email_address="inactive@example.com",
            username="inactive_user",
            password="inactive_password",
            smtp_server="smtp.example.com",
            smtp_port=587,
            use_tls=True,
            use_ssl=False,
            is_active=False
        )
        
        # Create test email template
        self.email_template = EmailTemplate.objects.create(
            name="test_template",
            purpose="default",
            subject="Hello, {{ name }}!",
            body_text="Dear {{ name }},\n\nThis is a test email.",
            body_html="<p>Dear {{ name }},</p><p>This is a test email.</p>"
        )
    
    @mock.patch('smtplib.SMTP')
    def test_basic_email_sending(self, mock_smtp):
        """Test basic email sending functionality"""
        # Set up mock
        mock_smtp.return_value = MockSMTP()
        
        # Send email
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="Test Email",
            text_content="This is a test email"
        )
        
        # Check results
        self.assertTrue(success)
        self.assertIn("Email sent successfully", message)
        
        # Check that email log was created
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "SENT")
        self.assertIsNotNone(log.sent_at)
    
    @mock.patch('smtplib.SMTP')
    def test_multiple_recipients(self, mock_smtp):
        """Test sending to multiple recipients"""
        # Set up mock
        mock_smtp.return_value = MockSMTP()
        
        # Send email to multiple recipients
        recipients = ["recipient1@example.com", "recipient2@example.com", "recipient3@example.com"]
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails=recipients,
            subject="Multiple Recipients",
            text_content="This is a test email to multiple recipients"
        )
        
        # Check results
        self.assertTrue(success)
        
        # Check that email log was created with all recipients
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.to_emails, ",".join(recipients))
    
    @mock.patch('smtplib.SMTP')
    def test_html_email(self, mock_smtp):
        """Test sending email with HTML content"""
        # Set up mock
        mock_instance = MockSMTP()
        mock_smtp.return_value = mock_instance
        
        # Send email with HTML content
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="HTML Email",
            text_content="This is a test email",
            html_content="<p>This is a <strong>test</strong> email</p>"
        )
        
        # Check results
        self.assertTrue(success)
        self.assertEqual(len(mock_instance.sent_messages), 1)
        
        # Verify that both text and HTML parts were included
        email_content = mock_instance.sent_messages[0][2]
        self.assertIn("Content-Type: text/plain", email_content)
        self.assertIn("Content-Type: text/html", email_content)
    
    @mock.patch('smtplib.SMTP')
    def test_using_template(self, mock_smtp):
        """Test sending email using a template"""
        # Set up mock
        mock_smtp.return_value = MockSMTP()
        
        # Send email using template
        context_data = {"name": "John Doe"}
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="Placeholder Subject",  # Should be overridden by template
            text_content="Placeholder Content",  # Should be overridden by template
            template_name="test_template",
            context_data=context_data
        )
        
        # Check results
        self.assertTrue(success)
        
        # Check that email log was created with correct subject
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.subject, "Placeholder Subject")
    
    @mock.patch('smtplib.SMTP')
    def test_custom_from_and_reply_to(self, mock_smtp):
        """Test sending email with custom From and Reply-To headers"""
        # Set up mock
        mock_instance = MockSMTP()
        mock_smtp.return_value = mock_instance
        
        # Send email with custom headers
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="Custom Headers",
            text_content="This is a test email",
            from_email="custom@example.com",
            reply_to="replyto@example.com"
        )
        
        # Check results
        self.assertTrue(success)
        email_content = mock_instance.sent_messages[0][2]
        self.assertIn("From: custom@example.com", email_content)
        self.assertIn("Reply-To: replyto@example.com", email_content)
    
    
    @mock.patch('smtplib.SMTP')
    def test_fallback_to_default_account(self, mock_smtp):
        """Test fallback to default account when purpose doesn't exist"""
        # Set up mock
        mock_instance = MockSMTP()
        mock_smtp.return_value = mock_instance
        
        # Send email with non-existent purpose
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="Fallback Test",
            text_content="This is a test email",
            purpose="non_existent_purpose"
        )
        
        # Check results
        self.assertTrue(success)
        
        # Check that the default account was used
        email_content = mock_instance.sent_messages[0][2]
        self.assertIn("From: test@example.com", email_content)
    
    @mock.patch('smtplib.SMTP')
    def test_no_active_account(self, mock_smtp):
        """Test handling when no active account is available"""
        # Deactivate all accounts
        EmailAccounts.objects.update(is_active=False)
        
        # Set up mock
        mock_smtp.return_value = MockSMTP()
        
        # Try to send email
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="No Active Account",
            text_content="This is a test email"
        )
        
        # Check results
        self.assertFalse(success)
        self.assertIn("No suitable email account found", message)
        
        # Check that email log was created with failure status
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "FAILED")
        self.assertEqual(log.error_message, "No suitable email account found")
    
    @mock.patch('smtplib.SMTP')
    def test_authentication_error(self, mock_smtp):
        """Test handling of SMTP authentication errors"""
        # Set up mock to raise authentication error
        mock_instance = MockSMTP()
        mock_smtp.return_value = mock_instance
        
        # Modify the account to have invalid credentials
        self.email_account.username = "invalid_user"
        self.email_account.save()
        
        # Try to send email
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="Auth Error",
            text_content="This is a test email"
        )
        
        # Check results
        self.assertFalse(success)
        self.assertIn("SMTP Authentication Error", message)
        
        # Check that email log was created with failure status
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "FAILED")
        self.assertIn("Authentication failed", log.error_message)
    
    @mock.patch('smtplib.SMTP')
    def test_server_disconnected(self, mock_smtp):
        """Test handling of server disconnection errors"""
        # Set up mock to raise server disconnected error
        mock_instance = MockSMTP()
        mock_instance.connected = False  # Simulate disconnected server
        mock_smtp.return_value = mock_instance
        
        # Try to send email
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="Disconnection Error",
            text_content="This is a test email",
            retry_failed=True
        )
        
        # Check results
        self.assertFalse(success)
        self.assertIn("SMTP Server Disconnected", message)
        
        # Check that email log was marked for retry
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "RETRY")
        self.assertEqual(log.retry_count, 1)
    
    @mock.patch('smtplib.SMTP_SSL')
    def test_ssl_connection(self, mock_smtp_ssl):
        """Test using SSL connection"""
        # Modify account to use SSL
        self.email_account.use_ssl = True
        self.email_account.use_tls = False
        self.email_account.save()
        
        # Set up mock
        mock_instance = MockSMTPSSL()
        mock_smtp_ssl.return_value = mock_instance
        
        # Send email
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="SSL Test",
            text_content="This is a test email"
        )
        
        # Check results
        self.assertTrue(success)
        self.assertEqual(len(mock_instance.sent_messages), 1)
    
    def test_verify_smtp_connection(self):
        """Test SMTP connection verification"""
        # Test with valid account
        with mock.patch('smtplib.SMTP') as mock_smtp:
            mock_smtp.return_value = MockSMTP()
            success, message = AutomatedEmailService.verify_smtp_connection(self.email_account.id)
            self.assertTrue(success)
            self.assertIn("SMTP connection verified successfully", message)
        
        # Test with authentication error
        with mock.patch('smtplib.SMTP') as mock_smtp:
            mock_instance = MockSMTP()
            mock_smtp.return_value = mock_instance
            
            # Modify the account to have invalid credentials
            self.email_account.username = "invalid_user"
            self.email_account.save()
            
            success, message = AutomatedEmailService.verify_smtp_connection(self.email_account.id)
            self.assertFalse(success)
            self.assertIn("SMTP authentication failed", message)
    
    @mock.patch('smtplib.SMTP')
    def test_disabling_tracking(self, mock_smtp):
        """Test sending email without tracking"""
        # Set up mock
        mock_smtp.return_value = MockSMTP()
        
        # Get initial count of email logs
        initial_count = EmailLog.objects.count()
        
        # Send email without tracking
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="recipient@example.com",
            subject="No Tracking",
            text_content="This is a test email",
            track=False
        )
        
        # Check results
        self.assertTrue(success)
        self.assertIsNone(log_id)
        
        # Verify no new log was created
        self.assertEqual(EmailLog.objects.count(), initial_count)
    
    def test_retry_failed_emails(self):
        """Test retrying failed emails"""
        # Create some failed emails
        EmailLog.objects.create(
            to_emails="retry1@example.com",
            subject="Retry Test 1",
            status="RETRY",
            retry_count=1
        )
        
        EmailLog.objects.create(
            to_emails="retry2@example.com",
            subject="Retry Test 2",
            status="RETRY",
            retry_count=1
        )
        
        # Create an email that's exceeded max retries
        EmailLog.objects.create(
            to_emails="maxretry@example.com",
            subject="Max Retry Test",
            status="RETRY",
            retry_count=AutomatedEmailService.MAX_RETRY_ATTEMPTS
        )
        
        # Mock the send_email method to simulate success for the first email and failure for the second
        original_send_email = AutomatedEmailService.send_email
        
        def mock_send_email(*args, **kwargs):
            if "retry1@example.com" in kwargs.get('to_emails', ''):
                return True, "Success", 999  # Arbitrary log_id
            return False, "Failed", 998  # Arbitrary log_id
        
        try:
            AutomatedEmailService.send_email = mock_send_email
            
            # Run retry
            stats = AutomatedEmailService.retry_failed_emails()
            
            # Check results
            self.assertEqual(stats['total'], 2)  # Should only process emails below max retries
            self.assertEqual(stats['success'], 1)
            self.assertEqual(stats['failed'], 1)
            
            # Check that statuses were updated correctly
            self.assertEqual(
                EmailLog.objects.get(to_emails="retry1@example.com").status,
                "SENT"
            )
            self.assertEqual(
                EmailLog.objects.get(to_emails="retry2@example.com").status,
                "RETRY"
            )
            self.assertEqual(
                EmailLog.objects.get(to_emails="retry2@example.com").retry_count,
                2
            )
            
        finally:
            # Restore original method
            AutomatedEmailService.send_email = original_send_email
    
    def test_check_email_status(self):
        """Test the check_email_status function"""
        from utils.services.email.automated_email_service import AutomatedEmailService
        
        # Create a test email log
        sent_time = timezone.now()
        log = EmailLog.objects.create(
            to_emails="status@example.com",
            subject="Status Test",
            status="SENT",
            sent_at=sent_time,
            error_message=""
        )
        
        # Check status
        status_info = AutomatedEmailService.check_email_status(log.id)
        
        # Verify information
        self.assertEqual(status_info['status'], "SENT")
        self.assertEqual(status_info['subject'], "Status Test")
        self.assertEqual(status_info['to'], "status@example.com")
        self.assertEqual(status_info['sent_at'], sent_time)
        
        # Test with non-existent ID
        status_info = AutomatedEmailService.check_email_status(999999)
        self.assertIn('error', status_info)
        self.assertEqual(status_info['error'], "Email log not found")


class TestInlineEmailImages(TestCase):
    """Stored images are embedded (cid:), never linked: in production media is in a
    private bucket whose presigned URLs expire long before the email is read."""

    def setUp(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import InMemoryStorage

        self.storage = InMemoryStorage()
        self.logo_name = self.storage.save('company/logos/Acme/logo.png', ContentFile(b'\x89PNG-bytes'))
        patcher = mock.patch('utils.services.email.inline_images.default_storage', self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)

        EmailAccounts.objects.create(
            purpose="default", email_address="test@example.com", username="u",
            password="p", smtp_server="smtp.example.com", smtp_port=587,
            use_tls=True, use_ssl=False, is_active=True,
        )
        EmailTemplate.objects.create(
            name="logo_template", purpose="default", subject="Hi",
            body_text="Hi",
            body_html='{% if company_logo %}<img src="{{ company_logo }}">{% else %}NO-LOGO{% endif %}',
        )

    def _context(self, name):
        from types import SimpleNamespace
        from utils.services.email.inline_images import add_inline_stored_image
        return add_inline_stored_image({}, 'company_logo', SimpleNamespace(name=name))

    def _parse(self, raw):
        import email
        return email.message_from_string(raw)

    @mock.patch('smtplib.SMTP')
    def test_stored_logo_is_attached_inline(self, mock_smtp):
        smtp = MockSMTP()
        mock_smtp.return_value = smtp
        success, _, _ = AutomatedEmailService.send_email(
            to_emails="r@example.com", subject="s", template_name="logo_template",
            context_data=self._context(self.logo_name),
        )
        self.assertTrue(success)
        message = self._parse(smtp.sent_messages[0][2])
        html = next(p for p in message.walk() if p.get_content_type() == 'text/html')
        self.assertIn('src="cid:company_logo"', html.get_payload(decode=True).decode())
        image = next(p for p in message.walk() if p.get_content_maintype() == 'image')
        self.assertEqual(image['Content-ID'], '<company_logo>')
        self.assertEqual(image.get_content_type(), 'image/png')
        self.assertEqual(image.get_payload(decode=True), b'\x89PNG-bytes')
        self.assertTrue(any(p.get_content_type() == 'multipart/related' for p in message.walk()))

    @mock.patch('smtplib.SMTP')
    def test_unreadable_logo_falls_back_to_no_logo(self, mock_smtp):
        smtp = MockSMTP()
        mock_smtp.return_value = smtp
        AutomatedEmailService.send_email(
            to_emails="r@example.com", subject="s", template_name="logo_template",
            context_data=self._context('company/logos/missing.png'),
        )
        message = self._parse(smtp.sent_messages[0][2])
        html = next(p for p in message.walk() if p.get_content_type() == 'text/html')
        self.assertIn('NO-LOGO', html.get_payload(decode=True).decode())
        self.assertFalse(any(p.get_content_maintype() == 'image' for p in message.walk()))

    def test_empty_field_sets_blank_and_declares_nothing(self):
        from utils.services.email.inline_images import INLINE_IMAGES_KEY, add_inline_stored_image
        context = add_inline_stored_image({}, 'company_logo', None)
        self.assertEqual(context, {'company_logo': ''})
        self.assertNotIn(INLINE_IMAGES_KEY, context)

    @mock.patch('smtplib.SMTP')
    def test_bulk_send_embeds_logo_and_reads_it_once(self, mock_smtp):
        smtp = MockSMTP()
        smtp.noop = lambda: None
        mock_smtp.return_value = smtp
        payloads = [
            {'to_emails': [f'r{i}@example.com'], 'subject': 's', 'template_name': 'logo_template',
             'context_data': self._context(self.logo_name), 'purpose': 'default'}
            for i in range(3)
        ]
        with mock.patch.object(self.storage, 'open', wraps=self.storage.open) as opened:
            results = AutomatedEmailService.send_bulk_emails(payloads, delay_between=0)
        self.assertTrue(all(ok for ok, _, _ in results))
        self.assertEqual(opened.call_count, 1)
        for _, _, raw in smtp.sent_messages:
            message = self._parse(raw)
            self.assertTrue(any(p['Content-ID'] == '<company_logo>' for p in message.walk()))


if __name__ == '__main__':
    unittest.main()