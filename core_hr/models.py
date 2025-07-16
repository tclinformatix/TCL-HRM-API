from django.db import models
from employee.models import EmployeeBasicInformation,EmployeeEducationalInformation,EmployeeWorkExperience,EmployeeAdditionalDocuments
from django.contrib.auth import get_user_model
from authentication.models import HRMUser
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
