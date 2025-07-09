import uuid

from django.contrib.auth import get_user_model
from django.db import models
from business_company.models import Company,CompanyDepartment
# Create your models here.

User=get_user_model()
class JobPosting(models.Model):
    
    JOB_TYPE_CHOICES = (
        ('full_time', 'Full Time'),
        ('part_time', 'Part Time'),
    )
    JOB_SITE_CHOICES = (
        ('on_site', 'On-site'),
        ('remote', 'Remote'),
        ('hybrid', 'Hybrid'),
    )
    
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True)
    department = models.ForeignKey(CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True)
    office_location = models.CharField(max_length=255, null=True, blank=True)
    
    title = models.CharField(max_length=255,null=False, blank=False)
    description = models.TextField(null=False, blank=False)
    
    job_type = models.CharField(max_length=20, choices=JOB_TYPE_CHOICES, default='full_time')
    job_site = models.CharField(max_length=20, choices=JOB_SITE_CHOICES, default='on_site')
    
    application_start_date = models.DateField(null=True, blank=True)
    application_end_date = models.DateField(null=True, blank=True)
    
    class Meta:
        verbose_name = 'Job Posting'
        verbose_name_plural = 'Job Postings'
        ordering = ['-id']
    
    def __str__(self):
        return f"{self.title} at {self.company.name if self.company else 'No Company'}"

class JobSpecificQuestionnaireSections(models.Model):
    """Main Questionnaire model for job-specific questions. This is basically the Sections within a form (Like Google Forms)."""
    
    STATUS_CHOICES = (
        ('DRAFT', 'Draft'),
        ('PUBLISHED', 'Published'),
        ('ARCHIVED', 'Archived'),
        ('CLOSED', 'Closed'),
    )
    id=models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title=models.CharField(max_length=255, null=True, blank=True)
    description=models.TextField(null=True, blank=True)
    job_posting = models.ForeignKey(JobPosting, on_delete=models.CASCADE, related_name='questionnaires')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')
    
    # settings
    allow_multiple_submissions = models.BooleanField(default=False)
    show_progress_bar = models.BooleanField(default=True)
    
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_questionnaires')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    
    class Meta:
        verbose_name = 'Job Specific Questionnaire'
        verbose_name_plural = 'Job Specific Questionnaires'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['job_posting']),
            models.Index(fields=['created_by']),
            models.Index(fields=['status']),
            models.Index(fields=['created_at']),
        ]
    def __str__(self):
        return f"{self.title} for {self.job_posting.title} at {self.job_posting.company.name if self.job_posting.company else 'No Company'}"
    
    @property
    def total_questions(self):
        """Returns the total number of questions in this questionnaire."""
        return self.questions.count()
    @property
    def total_submissions(self):
        """Returns the total number of submissions for this questionnaire."""
        return self.submissions.count()

class Question(models.Model):
    """Individual question within a questionnaire section."""
    
    QUESTION_TYPES = [
        # Text types
        ('SHORT_TEXT', 'Short answer'),
        ('LONG_TEXT', 'Paragraph'),
        
        # Choice types
        ('MULTIPLE_CHOICE', 'Multiple choice'),
        ('CHECKBOXES', 'Checkboxes'),
        ('DROPDOWN', 'Dropdown'),
        
        # Upload
        ('FILE_UPLOAD', 'File upload'),
        
        # Scale
        ('LINEAR_SCALE', 'Linear scale'),
        
        # Grid types
        ('MULTIPLE_CHOICE_GRID', 'Multiple choice grid'),
        ('CHECKBOX_GRID', 'Checkbox grid'),
        
        # Date and time
        ('DATE', 'Date'),
        ('TIME', 'Time'),
        
        # Special
        ('EMAIL', 'Email'),
        ('URL', 'URL'),
        ('NUMBER', 'Number'),
        ('PHONE', 'Phone number'),
    ]
    
    ALLOWED_FILE_TYPES = (
        ('jpg', '.jpg'),
        ('jpeg', '.jpeg'),
        ('png', '.png'),
        ('pdf', '.pdf'),
    )
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    questionnaire= models.ForeignKey(JobSpecificQuestionnaireSections, on_delete=models.CASCADE, related_name='questions')
    question_text = models.TextField(verbose_name="Question Text")
    question_type = models.CharField(max_length=25, choices=QUESTION_TYPES)

    # Question settings
    is_required = models.BooleanField(default=True, verbose_name="Required Question")
    order = models.PositiveIntegerField(verbose_name="Question Order")
    help_text = models.TextField(blank=True, null=True, verbose_name="Help Text which will be shown to the user as hints")
    
    # Text Validation
    min_length = models.PositiveIntegerField(null=True, blank=True, verbose_name="Minimum Length for Text Questions")
    max_length = models.PositiveIntegerField(null=True, blank=True, verbose_name="Maximum Length for Text Questions")
    
    # Number validation  
    min_value = models.FloatField(null=True, blank=True)
    max_value = models.FloatField(null=True, blank=True)
    
    # Linear scale settings
    scale_min = models.IntegerField(null=True, blank=True, default=1)
    scale_max = models.IntegerField(null=True, blank=True, default=5)
    scale_min_label = models.CharField(max_length=100, blank=True, null=True)
    scale_max_label = models.CharField(max_length=100, blank=True, null=True)
    
    # File upload settings
    max_file_size_mb = models.PositiveIntegerField(null=True, blank=True, default=10)
    allowed_file_types = models.JSONField(null=True, blank=True, help_text="List of allowed file extensions")

    # Grid settings
    grid_rows = models.JSONField(null=True, blank=True, help_text="List of row labels for grid questions")
    
    # Other settings
    shuffle_options = models.BooleanField(default=False, help_text="Randomize option order")
    other_option = models.BooleanField(default=False, help_text="Include 'Other' option")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['questionnaire', 'order']
        verbose_name = 'Question'
        verbose_name_plural = 'Questions'
        unique_together = ('questionnaire', 'order')
        
        indexes = [
            models.Index(fields=['questionnaire']),
            models.Index(fields=['order']),
            models.Index(fields=['created_at']),
        ]
    def __str__(self):
        return f"Question {self.order} in {self.questionnaire.title} - {self.question_text[:50]}..." if len(self.question_text) > 50 else f"Question {self.order} in {self.questionnaire.title} - {self.question_text}"

class QuestionOption(models.Model):
    """Options for multiple choice, checkboxes, dropdowns, etc."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='options')
    option_text = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)
    class Meta:
        ordering = ['question', 'order']
        verbose_name = 'Question Option'
        verbose_name_plural = 'Question Options'
        unique_together = ('question', 'order')
        
        indexes = [
            models.Index(fields=['question']),
            models.Index(fields=['order']),
        ]
    
    def __str__(self):
        return f"Option {self.order} for {self.question.question_text[:50]}..." if len(self.question.question_text) > 50 else f"Option {self.order} for {self.question.question_text}"
    
    
    



