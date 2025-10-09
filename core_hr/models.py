import uuid
import json

from django.db import models
from django.db.models import Q
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.core.validators import FileExtensionValidator
from django.db.models.signals import post_save, post_delete, m2m_changed
from django.dispatch import receiver
from employee.models import EmployeeBasicInformation,EmployeeEducationalInformation,EmployeeWorkExperience,EmployeeAdditionalDocuments,EmployeeReportingHierarchy
from authentication.models import HRMUser
from business_company.models import Company, CompanyDepartment, CompanyLocation
from django.conf import settings
from business_company.models import Designation,CompanyDepartment
from service_payroll.models import EmployeeAllowance,AllowanceType
from django.db import models, transaction
from django.db.models import Max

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

from django.db import models
from django.utils.text import slugify
from django.core.exceptions import ValidationError
from django.conf import settings
from datetime import datetime
from employee.models import EmployeeBasicInformation


class EmployeeDocumentType(models.Model):
    """Document types like Appointment Letter, Salary Certificate, etc."""
    
    CATEGORY_CHOICES = [
        ('employment', 'Employment Documents'),
        ('compensation', 'Compensation Documents')
    ]

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=50, choices=CATEGORY_CHOICES, default='employment')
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
    """HTML templates for document generation"""
    
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name='document_templates',
        null=True,
        blank=True,
        help_text="Leave blank for global template, set for company-specific template"
    )
    document_type = models.ForeignKey(
        EmployeeDocumentType,
        on_delete=models.CASCADE, 
        related_name='templates'
    )
    name = models.CharField(max_length=200)
    template_content = models.TextField(
        help_text="HTML template with Django template variables"
    )
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = ['document_type', 'name']
        ordering = ['-created_at']
    
    def clean(self):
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


class DocumentGeneration(models.Model):
    """Simplified model for document generation"""
    
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('generated', 'Generated'),
    ]
    
    EMPLOYEE_TYPE_CHOICES = [
        ('existing', 'Existing Employee'),
        ('new', 'New Employee'),
    ]
    
    # Employee reference (will be created for new employees)
    employee = models.ForeignKey(
        EmployeeBasicInformation,
        on_delete=models.CASCADE, 
        related_name='generated_documents'
    )
    

    # Template for the document
    template = models.ForeignKey(
        DocumentTemplate, 
        on_delete=models.CASCADE, 
        related_name='generated_documents'
    )
    
    # Unique document number
    document_number = models.CharField(max_length=100, unique=True, blank=True)

    #ignore this field values. Just added for migration error
    field_values = models.JSONField(
        default=dict,
        null=True, 
        blank=True,
        help_text="Deprecated - will be removed in next migration"
    )
    # Type of employee
    employee_type = models.CharField(
        max_length=20, 
        choices=EMPLOYEE_TYPE_CHOICES,
        help_text="New employee data will be saved to EmployeeBasicInformation"
    )
    
    # Generated content
    generated_content = models.TextField(blank=True)
    
    # Status tracking
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    
    # User who generated the document
    generated_by = models.ForeignKey(
        HRMUser,
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    generated_at = models.DateTimeField(null=True, blank=True)
    
    # Optional notes
    notes = models.TextField(blank=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['employee', 'status']),
            models.Index(fields=['document_number']),
        ]
        verbose_name = 'Document Generation'
        verbose_name_plural = 'Document Generations'
    
    def save(self, *args, **kwargs):
        if not self.document_number:
            self.document_number = self.generate_document_number()
        super().save(*args, **kwargs)
    
    from datetime import datetime

    def generate_document_number(self, generated_by_user=None):
        """Generate unique document reference number based on the generator's department"""
        
        if generated_by_user is None:
            if self.generated_by:
                generated_by_user = self.generated_by
            else:
                raise ValueError("User who is generating the document is required for document number generation")
        
        if not hasattr(generated_by_user, 'employee_profile') or not generated_by_user.employee_profile:
            raise ValueError("Generator must have an employee profile")
        
        generator_employee = generated_by_user.employee_profile
        
        if not generator_employee.employee_department:
            raise ValueError("Generator's department is required for document number generation")
        
        department = generator_employee.employee_department
        
        company_short_name = department.company.short_name
        if not company_short_name:
            raise ValueError("Company short name is required for document number generation")
        
        full_dept_code = str(department.department_code).strip()
        dept_parts = full_dept_code.split('-')
        if len(dept_parts) < 4:
            raise ValueError(f"Invalid department code format: {full_dept_code}")
        
        department_code_short = f"{dept_parts[0]}-{dept_parts[2]}-{dept_parts[3]}"
        
        department_location = department.location
        if not department_location:
            raise ValueError("Department location not found")
        
        now = datetime.now()
        date_str = now.strftime("%Y%m%d")  # 20250921
        
        count = self.__class__.objects.filter(
            generated_by__employee_profile__employee_department=department, 
            created_at__year=now.year,
            created_at__month=now.month,
            created_at__day=now.day
        ).count() + 1
        
        document_number = f"{company_short_name} / {department_code_short} / {date_str}/{count}"
        
        return document_number

    def get_context_data(self):
        """Get data for template rendering"""

        try:
            reports_to = EmployeeReportingHierarchy.objects.select_related('employee','employee__employee_designation').filter(employee=self.employee).first().manager.employee_designation.title
        except:
            reports_to = None
        try:
            employee_contactinformation= self.employee.employeecontactinformation
        except:
            employee_contactinformation = None
        if employee_contactinformation:
            employee_address = employee_contactinformation.employee_present_address
            employee_phone = employee_contactinformation.employee_personal_contact_no
            employee_email = employee_contactinformation.employee_office_contact_no
        else:
            employee_address = ''
            employee_phone = ''
            employee_email = ''
        
        md_department = CompanyDepartment.objects.filter(name='Top Management').first()
        md = Designation.objects.filter(title='Managing Director (MD)',department=md_department).first()
        hr_department = CompanyDepartment.objects.filter(name='HR & Admin').first()
        hr_designation = Designation.objects.filter(title='General Manager (GM)',department=hr_department).first()
        hr = EmployeeBasicInformation.objects.filter(employee_designation=hr_designation,employee_company=self.employee.employee_company).first()
        current_salary_assignment = self.employee.salary_assignments.filter(is_active=True).first()
        
        overtime = ""
        mobile_bill = ""

        if self.notes:
            try:
                import json
                if "Custom Data:" in self.notes:
                    custom_data_str = self.notes.split("Custom Data:")[1].strip()
                    custom_data = json.loads(custom_data_str.split('\n')[0])
                    overtime = custom_data.get('overtime', '')
                    mobile_bill = custom_data.get('mobile_bill','')
            except:
                pass
        context_data = {
            'employee_full_name': self.employee.employee_full_name(),
            'employee_first_name': self.employee.employee_first_name,
            'employee_last_name': self.employee.employee_last_name,
            'employee_address': employee_address,
            'employee_phone': employee_phone,
            'employee_email': employee_email,
            'department': self.employee.employee_department.name if self.employee.employee_department else '',
            'designation': self.employee.employee_designation.title if self.employee.employee_designation else '',
            'reports_to': reports_to if reports_to else '',
            'mobile_bill':mobile_bill,
            'overtime': overtime,
            'working_location': self.employee.employee_working_location.name if self.employee.employee_working_location else '',
            'appointment_location': self.employee.employee_appointment_location.name if self.employee.employee_appointment_location else '',
            'company_name': self.employee.employee_company.name if self.employee.employee_company else '',
            'joining_date': self.employee.employee_joining_date,
            'hiring_date': self.employee.employee_hiring_date,
            'document_number': self.document_number,
            'generated_date': datetime.now().strftime('%Y-%m-%d'),
            'generated_by': self.generated_by.id if self.generated_by else '',
            'hr_name':hr.employee_full_name(),
            'hr_email':'hr@tcl-bd.com',
            'hr_phone':'09638993333 (extension-1003)',
            'custom_base_salary': current_salary_assignment.custom_base_salary if current_salary_assignment else None,
            'md_name': EmployeeBasicInformation.objects.filter(employee_designation=md,employee_company=self.employee.employee_company).first().employee_full_name() if md else ''
        }
        
        return context_data
    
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
    
    def __str__(self):
        return f"{self.document_number} - {self.employee.employee_full_name()} ({self.status})"
    
class EmployeeDocumentTag(models.Model):
    """Model for document tag"""

    document_generation=models.ForeignKey(DocumentGeneration,on_delete=models.CASCADE,related_name='employee_document_tags')
    generated_for=models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,help_text="User who can download this document")


    class Meta:
        verbose_name='Employee Document Tag'
        verbose_name_plural='Employee Document Tags'
        unique_together = ['document_generation', 'generated_for']