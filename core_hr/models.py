import uuid
import json

from django.db import models
from django.db.models import Q
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.core.validators import FileExtensionValidator
from django.db.models.signals import post_save, post_delete, m2m_changed
from django.dispatch import receiver
from employee.models import EmployeeBasicInformation,EmployeeEducationalInformation,EmployeeWorkExperience,EmployeeAdditionalDocuments
from authentication.models import HRMUser
from business_company.models import Company, CompanyDepartment, CompanyLocation
from django.conf import settings

User=get_user_model()

class DocumentCategory(models.Model):
    """Models for storing document category like
       Personal Documents,Tax documents, Tax Return, others
    """
    document_category_name=models.CharField(max_length=255)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateField(auto_now=True)

    class Meta:
        verbose_name="Document Category"
        verbose_name_plural="Document Categories"

    def __str__(self):
        return self.document_category_name
    
class DocumentType(models.Model):
    """Models for storing document type like
        eTIN, challan, NID, passport, Educational Certificates
    """
    document_category=models.ForeignKey(DocumentCategory,on_delete=models.CASCADE,related_name='document_type_categories')
    document_type_name=models.CharField(max_length=255)
    document_type_description=models.CharField(max_length=255,null=True,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateField(auto_now=True)

    class Meta:
        verbose_name="Document Type"
        verbose_name_plural="Document Types"

    def __str__(self):
        return f"{self.document_category}---{self.document_type_name}"
    
class DocumentRequest(models.Model):
    """Model for storing document requests from users"""
    
    PRIORITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('urgent', 'Urgent'),
    ]
    

    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name='document_requests')
    document_type = models.ForeignKey(DocumentType, on_delete=models.CASCADE,related_name='request_document_type')
    document_category = models.ForeignKey(DocumentCategory, on_delete=models.CASCADE,related_name='request_document_type')
    assigned_to = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_requests')
    request_description = models.TextField(blank=True, null=True)
    purpose = models.CharField(max_length=255, help_text="Purpose of the document request")
    priority = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default='medium')
    submission_deadline = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    reminder_sent = models.BooleanField(default=False)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        verbose_name = "Document Request"
        verbose_name_plural = "Document Requests"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.document_type.document_type_name} - ({self.priority.upper()})"
        
class DocumentRecieved(models.Model):
    """Model for storing document recieved"""


    STATUS_CHOICES=[
        ('pending','PENDING'),
        ('approved','APPROVED'),
        ('rejected','REJECTED')
    ]
    document_request=models.ForeignKey(DocumentRequest,on_delete=models.CASCADE,related_name='document_request_received')
    uploaded_by=models.ForeignKey(User,on_delete=models.CASCADE,related_name='uploaded_documents_received')
    status=models.CharField(max_length=50,choices=STATUS_CHOICES)
    document_upload_date = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by=models.ForeignKey(User,on_delete=models.CASCADE, related_name='approved_documents_received',null=True,blank=True)

    class Meta:
        verbose_name="Document Recieved"
        verbose_name_plural="Document Recieved"

    def __str__(self):
        return f"{self.document_request} uploaded by {self.uploaded_by}"

def document_upload_path(instance, filename):
    """Generate upload path for document files"""
    return f'document_file/documents/{instance.uploaded_by.id}/{filename}'

class DocumentFile(models.Model):
    """Model for storing document files uploaded by employees"""
    
    ALLOWED_EXTENSIONS = [
        'pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png', 'gif', 'bmp'
    ]

    document_recieved=models.ForeignKey(DocumentRecieved,on_delete=models.CASCADE)
    document_file = models.FileField(
        upload_to=document_upload_path,
        help_text=f"Allowed file types: {', '.join(ALLOWED_EXTENSIONS)}"
    )
    uploaded_by = models.ForeignKey(
        User, 
        on_delete=models.CASCADE, 
        related_name='uploaded_documents'
    )
    upload_date = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Document File"
        verbose_name_plural = "Document Files"
        ordering = ['-upload_date']
    

class DocumentTag(models.Model):
    """Model for tagging documents to employee information models"""
    
    document_recieved=models.ForeignKey(DocumentRecieved,on_delete=models.CASCADE,null=True,blank=True)
    document_file=models.ForeignKey(DocumentFile,on_delete=models.CASCADE,null=True,blank=True)
    employee_id=models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,null=True,blank=True)
    employee_work_info = models.ForeignKey(EmployeeWorkExperience, on_delete=models.CASCADE, null=True, blank=True)
    employee_educational_info = models.ForeignKey(EmployeeEducationalInformation, on_delete=models.CASCADE, null=True, blank=True)
    employee_other_documents=models.ForeignKey(EmployeeAdditionalDocuments,on_delete=models.CASCADE,null=True,blank=True)
    tagged_by = models.ForeignKey(User, on_delete=models.CASCADE)
    notes = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Document Tag"
        verbose_name_plural = "Document Tags"
    
    def __str__(self):
        if self.employee_work_info:
            return f"{self.document_file} tagged to Work Info"
        elif self.employee_educational_info:
            return f"{self.document_file} tagged to Educational Info"
        return f"{self.document_file} - No tag"

class NoticeTemplate(models.Model):
    """Model for storing notice templates"""
    
    PURPOSE_CHOICE=(
        ('administrative','Administrative'),
        ('disciplinary','Disciplinary'),
        ('performance','Performance'),
        ('employee','Employee'),
        ('other','Other')
    )
    company=models.ForeignKey(Company,null=False,blank=False,on_delete=models.CASCADE)
    template_name=models.CharField(null=False,blank=False,max_length=100)
    template_purpose=models.CharField(max_length=100,choices=PURPOSE_CHOICE,default='other')
    template_html_body=models.TextField(null=False,blank=False)
    
    class Meta:
        verbose_name = "Notice Template"
        verbose_name_plural = "Notice Templates"
    def __str__(self):
        return f"{self.template_name}->{self.template_purpose}"

class Notice(models.Model):
    """
    Main Notice model for company announcements and notifications
    """
    STATUS_CHOICES = [
        ('DRAFT', 'Draft'),
        ('PUBLISHED', 'Published'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='notices')
    department = models.ForeignKey(CompanyDepartment, on_delete=models.CASCADE, related_name='notices')

    # Notice Title
    title=models.CharField(max_length=500,help_text="Notice Title")
    title_original_encoding = models.CharField(max_length=20, default='english')
    title_original_text = models.TextField(null=True, blank=True)
    title_conversion_applied = models.BooleanField(default=False)
    
    # Notice Content
    content=models.TextField(help_text="Notice Content")
    content_original_encoding = models.CharField(max_length=20, default='english')
    content_original_text = models.TextField(null=True, blank=True)
    content_conversion_applied = models.BooleanField(default=False)
    
    # Enhanced metadata fields for detailed analysis
    title_encoding_analysis = models.JSONField(null=True, blank=True)
    title_conversion_details = models.JSONField(null=True, blank=True)

    
    # Reference number fields
    reference_number = models.CharField(max_length=100, unique=True, editable=False)
    serial_number = models.IntegerField(editable=False, help_text="Department-wise serial number")

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='created_notices')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='published_notices')
    
    BENGALI_TEXT_FIELDS=[
        'title','content'
    ]
    
    class Meta:
        verbose_name = "Notice"
        verbose_name_plural = "Notices"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'department']),
            models.Index(fields=['status']),
            models.Index(fields=['reference_number']),
            models.Index(fields=['created_at']),
        ]
    
    def save(self, *args, **kwargs):
        if not self.reference_number:
            self.generate_reference_number()
        super().save(*args, **kwargs)
    
    def generate_reference_number(self):
        """Generate unique reference number in format: Ref: {company_short_name}-{dept_short_name}-{date}-{company.pk}{serial_no}"""
        # Get the latest serial number for this department
        today = timezone.now().date()
        date_str = today.strftime('%Y%m%d')
        
        # Find the highest serial number for this department
        latest_notice = Notice.objects.filter(
            department=self.department,
        ).order_by('-serial_number').first()
        
        if latest_notice:
            self.serial_number = latest_notice.serial_number + 1
        else:
            self.serial_number = 1
        
        # Create reference number
        self.reference_number = f"Ref: {self.company.short_name}-{self.department.name}-{date_str}-{self.department.pk}{self.serial_number:03d}"
    
    def publish(self, user):
        """Publish the notice"""
        if self.status == 'PUBLISHED':
            raise ValueError("Notice is already published")
        
        self.status = 'PUBLISHED'
        self.published_at = timezone.now()
        self.published_by = user
        self.save()
    
    def can_be_edited(self):
        """Check if notice can be edited"""
        return self.status == 'DRAFT'
    
    def can_be_deleted(self):
        """Check if notice can be deleted"""
        return True
    
    def get_all_recipient_users(self):
        """
        Get all users who should receive this notice based on recipients.
        """
        users = set()
        
        for recipient in self.recipients.all():
            if recipient.recipient_type == 'COMPANY':
                # All users from recipient companies
                for company in recipient.recipient_company.all():
                    users.update(
                        HRMUser.objects.filter(
                            employee_profile__employee_company=company,
                            employee_profile__employee_status='Active'
                        )
                    )

            elif recipient.recipient_type == 'DEPARTMENT':
                # Users from specific departments
                for department in recipient.recipient_department.all():
                    users.update(
                        HRMUser.objects.filter(
                            employee_profile__employee_department=department,
                            employee_profile__employee_status='Active'
                        )
                    )
            
            elif recipient.recipient_type == 'LOCATION':
                # Users from specific locations
                for location in recipient.recipient_company_location.all():
                    users.update(
                        HRMUser.objects.filter(
                            employee_profile__employee_working_location=location,
                            employee_profile__employee_status='Active'
                        )
                    )
            
            elif recipient.recipient_type == 'SELECTIVE':
                users.update(
                    recipient.employee.filter(employee_profile__employee_status='Active')
                )
        
        return list(users)
    
    def get_recipient_summary(self):
        """Get a summary of recipients for display purposes"""
        summary_parts = []
        
        for recipient in self.recipients.all():
            if recipient.recipient_type == 'COMPANY':
                companies = recipient.recipient_company.all()
                for company in recipient.recipient_company.all():
                        recipient_count=HRMUser.objects.filter(
                            employee_profile__employee_company=company,
                            employee_profile__employee_status='Active'
                        ).count()
                if companies.count() == 1:
                    summary_parts.append(f"Company: {companies.first().name} - {recipient_count} Recipients")
                else:
                    summary_parts.append(f"{companies.count()} Companies - {recipient_count} Recipients")
            
            elif recipient.recipient_type == 'DEPARTMENT':
                departments = recipient.recipient_department.all()
                for department in recipient.recipient_department.all():
                        recipient_count=HRMUser.objects.filter(
                            employee_profile__employee_department=department,
                            employee_profile__employee_status='Active'
                        ).count()
                        
                if departments.count() == 1:
                    summary_parts.append(f"Department: {departments.first().name} - {recipient_count} Recipients")
                else:
                    summary_parts.append(f"{departments.count()} Departments - {recipient_count} Recipients")
            
            elif recipient.recipient_type == 'LOCATION':
                locations = recipient.recipient_company_location.all()
                for location in recipient.recipient_company_location.all():
                    recipient_count=HRMUser.objects.filter(
                        employee_profile__employee_working_location=location,
                        employee_profile__employee_status='Active'
                    ).count()
                    
                if locations.count() == 1:
                    summary_parts.append(f"Location: {locations.first().name} - {recipient_count} Recipients")
                else:
                    summary_parts.append(f"{locations.count()} Locations - {recipient_count} Recipients")
            
            elif recipient.recipient_type == 'SELECTIVE':
                employees = recipient.employee.all()
                if employees.count() == 1:
                    summary_parts.append(f"User: {employees.first().username}")
                else:
                    summary_parts.append(f"{employees.count()} Selected Users")
                    
        return ", ".join(summary_parts) if summary_parts else "No recipients"
    
    def get_encoding_summary(self):
        """Get a summary of encoding information for this notice."""
        summary = {}
        
        for field in self.BENGALI_TEXT_FIELDS:
            analysis_field = f'{field}_encoding_analysis'
            if hasattr(self, analysis_field):
                analysis_data = getattr(self, analysis_field)
                if analysis_data:
                    if isinstance(analysis_data, str):
                        analysis_data = json.loads(analysis_data)
                    
                    summary[field] = {
                        'primary_encoding': analysis_data.get('primary_encoding', 'unknown'),
                        'has_bijoy': analysis_data.get('has_bijoy', False),
                        'has_unicode_bengali': analysis_data.get('has_unicode_bengali', False),
                        'has_english': analysis_data.get('has_english', False),
                        'segment_count': analysis_data.get('segment_count', 0),
                        'confidence': analysis_data.get('confidence', 0.0)
                    }
        
        return summary
    
    @property
    def recipient_count(self):
        return self.recipients.count()
    @property
    def read_count(self):
        total = self.read_statuses.count()
        read  = self.read_statuses.filter(is_read=True).count()
        pct   = (read / total * 100) if total else 0
        return f"{read}/{total} ({pct:.1f}%)"

    @property
    def attachment_count(self):
        return self.attachments.count()
    
    def __str__(self):
        return f"{self.reference_number} - {self.title} - {self.status}"

class NoticeRecipient(models.Model):
    """
    Model to manage recipients of notices
    """
    RECIPIENT_TYPE_CHOICES = [
        ('COMPANY', 'Entire Company'),
        ('DEPARTMENT', 'Specific Departments'),
        ('LOCATION', 'Specific Company Locations'),
        ('SELECTIVE', 'Selective Employees'),
    ]
    
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name='recipients')
    recipient_type = models.CharField(max_length=20, choices=RECIPIENT_TYPE_CHOICES)
    
    # M2M fields for different recipient types
    recipient_company = models.ManyToManyField(Company, blank=True, related_name='notice_recipients')
    recipient_company_location = models.ManyToManyField(CompanyLocation, blank=True, related_name='notice_recipients')
    recipient_department = models.ManyToManyField(CompanyDepartment, blank=True, related_name='notice_recipients')
    
    employee = models.ManyToManyField(HRMUser, blank=True, related_name='notice_recipients')
    
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notice_recipients_created')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notice_recipients_updated', null=True, blank=True)

    class Meta:
        verbose_name = "Notice Recipient"
        verbose_name_plural = "Notice Recipients"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['notice']),
            models.Index(fields=['recipient_type']),
            models.Index(fields=['created_at']),
        ]
    
    def get_recipient_count(self):
        """Get the count of actual recipients based on type"""
        return self.employee.count()
    
    def __str__(self):
        return f"{self.notice.title} - {self.recipient_type}"

def notice_attachment_path(instance, filename):
    """Generate file path for notice attachments"""
    return f'notice/{instance.notice.company.pk}/notice_attachments/{instance.notice.company.short_name}/{instance.notice.pk}/{filename}'
class NoticeAttachment(models.Model):
    """
    Model to store notice attachments
    """
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name='attachments')
    file = models.FileField(
        upload_to=notice_attachment_path,
        validators=[FileExtensionValidator(allowed_extensions=['pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png', 'xlsx', 'xls'])]
    )
    original_filename = models.CharField(max_length=255)
    file_size = models.PositiveBigIntegerField()  # Size in bytes
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Notice Attachment"
        verbose_name_plural = "Notice Attachments"
        ordering = ['uploaded_at']
    
    def save(self, *args, **kwargs):
        if self.file:
            self.original_filename = self.file.name
            self.file_size = self.file.size
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.notice.reference_number} - {self.original_filename}"

class NoticeReadStatus(models.Model):
    """
    Model to track individual user read status for notices
    """
    notice = models.ForeignKey(Notice, on_delete=models.CASCADE, related_name='read_statuses')
    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE)
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Notice Read Status"
        verbose_name_plural = "Notice Read Statuses"
        unique_together = ['notice', 'user']
        indexes = [
            models.Index(fields=['notice', 'user']),
            models.Index(fields=['is_read']),
            models.Index(fields=['user']),
        ]
    
    def mark_as_read(self):
        """Mark notice as read"""
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save()
    
    def __str__(self):
        return f"{self.notice.reference_number} - {self.user.username} - {'Read' if self.is_read else 'Unread'}"

class NoticeStatistics(models.Model):
    """
    Denormalized statistics model for better performance on large datasets
    """
    notice = models.OneToOneField(Notice, on_delete=models.CASCADE, related_name='statistics')
    
    total_recipients = models.PositiveIntegerField(default=0)
    total_read = models.PositiveIntegerField(default=0)
    total_unread = models.PositiveIntegerField(default=0)
    read_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    
    # Recipient breakdown
    company_count = models.PositiveIntegerField(default=0)
    department_count = models.PositiveIntegerField(default=0)
    location_count = models.PositiveIntegerField(default=0)
    individual_user_count = models.PositiveIntegerField(default=0)
    
    last_updated = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Notice Statistics"
        verbose_name_plural = "Notice Statistics"
    
    def update_statistics(self):
        """Update statistics for this notice"""
        read_statuses = self.notice.read_statuses.all()
        
        self.total_recipients = read_statuses.count()
        self.total_read = read_statuses.filter(is_read=True).count()
        self.total_unread = self.total_recipients - self.total_read
        self.read_percentage = (self.total_read / self.total_recipients * 100) if self.total_recipients > 0 else 0
        
        # Count different recipient types
        self.company_count = 0
        self.department_count = 0
        self.location_count = 0
        self.individual_user_count = 0
        
        for recipient in self.notice.recipients.all():
            if recipient.recipient_type == 'COMPANY':
                self.company_count += recipient.recipient_company.count()
            elif recipient.recipient_type == 'DEPARTMENT':
                self.department_count += recipient.recipient_department.count()
            elif recipient.recipient_type == 'LOCATION':
                self.location_count += recipient.recipient_company_location.count()
            elif recipient.recipient_type == 'SELECTIVE':
                self.individual_user_count += recipient.employee.count()
        
        self.save()
    
    def __str__(self):
        return f"{self.notice.reference_number} - Stats"


class NoticeManager(models.Manager):
    """Custom manager for Notice model with optimized queries"""
    
    def with_recipients(self):
        """Get notices with all recipient data prefetched"""
        return self.prefetch_related(
            'recipients__recipient_company',
            'recipients__recipient_department', 
            'recipients__recipient_company_location',
            'recipients__employee',
            'attachments',
            'read_statuses'
        )
    
    def published(self):
        """Get only published notices"""
        return self.filter(status='PUBLISHED')
    
    def draft(self):
        """Get only draft notices"""
        return self.filter(status='DRAFT')
    
    def for_user(self, user):
        """Get notices that should be visible to a specific user"""
        return self.filter(
            Q(recipients__recipient_company=user.employee_profile.employee_company) |
            Q(recipients__recipient_department=user.employee_profile.employee_department) |
            Q(recipients__recipient_company_location=user.employee_profile.employee_working_location) |
            Q(recipients__employee=user)
        ).distinct()
    
    def for_company(self, company):
        """Get notices for a specific company"""
        return self.filter(company=company)
    
    def for_department(self, department):
        """Get notices created by or sent to a specific department"""
        return self.filter(
            Q(department=department) |
            Q(recipients__recipient_department=department)
        ).distinct()

# Add custom manager to Notice model
Notice.add_to_class('manager', NoticeManager())


@receiver(post_save, sender=Notice)
def create_notice_statistics(sender, instance, created, **kwargs):
    """Create statistics record when notice is created"""
    if created:
        NoticeStatistics.objects.create(notice=instance)

@receiver(post_save, sender=Notice)
def handle_notice_publication(sender, instance, **kwargs):
    """Handle notice publication - create read statuses for all recipients"""
    if instance.status == 'PUBLISHED' and hasattr(instance, '_just_published'):
        # Create read statuses for all recipient users
        users = instance.get_all_recipient_users()
        
        # Bulk create read statuses
        read_statuses = []
        for user in users:
            read_status, created = NoticeReadStatus.objects.get_or_create(
                notice=instance,
                user=user
            )
            if created:
                read_statuses.append(read_status)
        
        # Update statistics
        if hasattr(instance, 'statistics'):
            instance.statistics.update_statistics()

@receiver(m2m_changed, sender=NoticeRecipient.recipient_company.through)
@receiver(m2m_changed, sender=NoticeRecipient.recipient_department.through)
@receiver(m2m_changed, sender=NoticeRecipient.recipient_company_location.through)
@receiver(m2m_changed, sender=NoticeRecipient.employee.through)
def handle_recipient_change(sender, instance, action, **kwargs):
    """Handle changes to notice recipients"""
    if action in ['post_add', 'post_remove', 'post_clear']:
        # Update read statuses if notice is published
        if instance.notice.status == 'PUBLISHED':
            # Get current recipient users
            current_users = set(instance.notice.get_all_recipient_users())
            
            # Get existing read statuses
            existing_users = set(
                instance.notice.read_statuses.values_list('user', flat=True)
            )
            
            # Create read statuses for new users
            new_users = current_users - existing_users
            print(f"New users: {new_users}")
            read_statuses = []
            for user in new_users:
                read_statuses.append(NoticeReadStatus(notice=instance.notice, user=user))
            
            if read_statuses:
                NoticeReadStatus.objects.bulk_create(read_statuses)
            
            # Remove read statuses for users no longer recipients
            removed_users = existing_users - current_users
            if removed_users:
                instance.notice.read_statuses.filter(user__in=removed_users).delete()
            
            # Update statistics
            if hasattr(instance.notice, 'statistics'):
                instance.notice.statistics.update_statistics()

@receiver(post_save, sender=NoticeReadStatus)
def update_notice_statistics_on_read(sender, instance, **kwargs):
    """Update notice statistics when read status changes"""
    if hasattr(instance.notice, 'statistics'):
        instance.notice.statistics.update_statistics()

@receiver(post_delete, sender=Notice)
def notice_post_delete(sender, instance, **kwargs):
    """Handle notice deletion"""
    # Clean up related files
    for attachment in instance.attachments.all():
        if attachment.file:
            try:
                attachment.file.delete()
            except:
                pass


# Add these models to your existing models.py

from django.db import models
from django.contrib.auth.models import User
from datetime import datetime
from django.utils.text import slugify
from django.core.exceptions import ValidationError
import json

from django.db import models
from django.contrib.auth import get_user_model
from django.conf import settings
from datetime import datetime
from django.utils.text import slugify
from django.core.exceptions import ValidationError

# Import your employee model
from employee.models import EmployeeBasicInformation

User = get_user_model()


class EmployeeDocumentType(models.Model):
    """
    Document types like Appointment Letter, Salary Certificate, etc.
    """
    CATEGORY_CHOICES = [
        ('employment', 'Employment Documents'),
        ('compensation', 'Compensation Documents')
    ]

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=50, choices=CATEGORY_CHOICES, default='employment')
    
    # Template requirements
    auto_generate_pdf = models.BooleanField(default=True, help_text="Automatically generate PDF file")
    
    # Required fields schema for this document type
    required_fields_schema = models.JSONField(
        default=dict,
        blank=True,
        help_text="Schema defining required fields for new employees"
    )
    
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['category', 'name']
        verbose_name = 'Employee Document Type'
        verbose_name_plural = 'Employee Document Types'
    
    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)
    
    def __str__(self):
        return self.name


class DocumentTemplate(models.Model):
    """
    HTML templates for document generation
    """
    document_type = models.ForeignKey(
        EmployeeDocumentType,
        on_delete=models.CASCADE, 
        related_name='templates'
    )
    name = models.CharField(max_length=200)
    template_content = models.TextField(
        help_text="HTML template with Django template variables like {{ employee_name }}"
    )
    
    # Field schema for validation and form generation
    fields_schema = models.JSONField(
        default=dict, 
        blank=True,
        help_text="JSON schema defining required fields and their validation rules"
    )
    
    # Template settings
    is_default = models.BooleanField(default=False, help_text="Default template for this document type")
    is_active = models.BooleanField(default=True)
    version = models.CharField(max_length=10, default='1.0')
    
    # Audit fields
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='created_templates')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = ['document_type', 'name']
        ordering = ['-created_at']
        verbose_name = 'Document Template'
        verbose_name_plural = 'Document Templates'
    
    def clean(self):
        # Ensure only one default template per document type
        if self.is_default:
            existing_default = DocumentTemplate.objects.filter(
                document_type=self.document_type,
                is_default=True
            ).exclude(pk=self.pk)
            if existing_default.exists():
                raise ValidationError("Only one default template allowed per document type")
    
    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.document_type.name} - {self.name}"


def getGeneratedDocumentPath(instance, filename):
    """File upload path for generated documents"""
    return f'generated_documents/{instance.employee.employee_id}/{instance.document_number}/{filename}'


class DocumentGeneration(models.Model):
    """
    Main model for tracking document generation
    """
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('generated', 'Generated'),
    ]
    
    EMPLOYEE_TYPE_CHOICES = [
        ('existing', 'Existing Employee'),
        ('new', 'New Employee'),
    ]
    
    # Core relationships
    employee = models.ForeignKey(
        EmployeeBasicInformation,
        on_delete=models.CASCADE, 
        related_name='generated_documents'
    )
    template = models.ForeignKey(
        DocumentTemplate, 
        on_delete=models.CASCADE, 
        related_name='generations'
    )
    
    # Document identification
    document_number = models.CharField(max_length=100, unique=True, blank=True)
    
    # Employee type detection (automatically set)
    employee_type = models.CharField(
        max_length=20, 
        choices=EMPLOYEE_TYPE_CHOICES,
        null=True,
        blank=True,
        help_text="Automatically detected based on employee data"
    )
    
    # Generated content and data
    field_values = models.JSONField(
        default=dict,
        help_text="Values used to generate the document (salary, dates, etc.)"
    )
    generated_content = models.TextField(
        blank=True,
        help_text="Final generated HTML content"
    )
    generated_file = models.FileField(
        upload_to=getGeneratedDocumentPath, 
        null=True, 
        blank=True,
        help_text="Generated PDF or other file format"
    )
    
    # Status tracking
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    
    # User tracking
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL, 
        null=True,
        blank=True,
        related_name='created_documents',
        help_text="User who created the document request"
    )
    generated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='generated_documents',
        help_text="User who generated the document"
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    generated_at = models.DateTimeField(null=True, blank=True)
    
    # Additional fields
    notes = models.TextField(blank=True, help_text="Internal notes about this document")
    
    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Document Generation'
        verbose_name_plural = 'Document Generations'
        indexes = [
            models.Index(fields=['employee', 'status']),
            models.Index(fields=['document_number']),
            models.Index(fields=['created_at']),
            models.Index(fields=['employee_type']),
            models.Index(fields=['template', 'status']),
        ]
    
    def save(self, *args, **kwargs):
        # Generate document number if not exists
        if not self.document_number:
            self.document_number = self.generate_document_number()
        
        # Auto-detect employee type if not set
        if not self.employee_type:
            self.employee_type = self.detect_employee_type()
        
        super().save(*args, **kwargs)
    
    def generate_document_number(self):
        """Generate unique document reference number"""
        prefix = self.template.document_type.slug.upper()[:3]
        year = datetime.now().year
        month = datetime.now().month
        
        # Count existing documents for this type in current month
        count = DocumentGeneration.objects.filter(
            template__document_type=self.template.document_type,
            created_at__year=year,
            created_at__month=month
        ).count() + 1
        
        return f"{prefix}-{year}{month:02d}-{count:04d}"
    
    def detect_employee_type(self):
        """Automatically detect if employee is existing or new"""
        if not self.employee:
            return 'new'
        
        # Check if employee has essential relationships set up
        has_relationships = all([
            self.employee.employee_department,
            self.employee.employee_designation,
            self.employee.employee_company
        ])
        
        return 'existing' if has_relationships else 'new'
    
    def get_effective_data(self):
        """
        Get the effective data for document generation
        Combines employee DB data with field_values based on employee type
        """
        effective_data = {}
        
        if self.employee_type == 'existing':
            # For existing employees, prioritize DB relationships
            effective_data.update({
                'employee_name': self.employee.employee_full_name(),
                'department': self.employee.employee_department.name if self.employee.employee_department else 'N/A',
                'designation': self.employee.employee_designation.title if self.employee.employee_designation else 'N/A',
                'working_location': self.employee.employee_working_location.name if self.employee.employee_working_location else 'N/A',
                'company_name': self.employee.employee_company.name if self.employee.employee_company else 'N/A',
                'employee_joining_date': self.employee.employee_joining_date,
            })
        else:
            # For new employees, use field_values
            effective_data.update({
                'employee_name': self.field_values.get('employee_name', self.employee.employee_full_name()),
                'department': self.field_values.get('department', 'N/A'),
                'designation': self.field_values.get('designation', 'N/A'),
                'working_location': self.field_values.get('working_location', 'N/A'),
                'company_name': self.field_values.get('company_name', 
                    self.employee.employee_company.name if self.employee.employee_company else 'N/A'),
            })
        
        # Always include field_values (salary, dates, etc.)
        effective_data.update(self.field_values)
        
        return effective_data
    
    def can_be_generated(self):
        """Check if document can be generated"""
        return self.status == 'draft'
    
    def mark_as_generated(self, user=None):
        """Mark document as generated"""
        if not self.can_be_generated():
            raise ValidationError("Document cannot be generated in current status")
        
        self.status = 'generated'
        self.generated_at = datetime.now()
        if user:
            self.generated_by = user
        self.save()
    
    def regenerate(self):
        """Reset document to draft status for regeneration"""
        self.status = 'draft'
        self.generated_content = ''
        self.generated_at = None
        self.generated_by = None
        if self.generated_file:
            self.generated_file.delete(save=False)
            self.generated_file = None
        self.save()
    
    def __str__(self):
        return f"{self.document_number} - {self.employee.employee_full_name()} ({self.status})"