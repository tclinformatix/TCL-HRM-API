from typing import Iterable
import uuid

from datetime import date

from django.utils.text import slugify
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import (
    MinValueValidator,
    RegexValidator,
    FileExtensionValidator,
)
from django_resized import ResizedImageField
from business_company.models import Company,CompanyDepartment
# Create your models here.

User=get_user_model()

# ---- Upload path helpers (safe & predictable) ----

def _safe_job_dir(instance) -> str:
    """
    stable filesystem-safe directory segment for a job posting.
    Preferring the DB id; fallback to a slug of the title if needed.
    """
    try:
        # ID is best — avoids issues when titles change
        job_id = instance.job_posting_id or instance.job_posting.id
        return f"job_{job_id}"
    except Exception:
        # Fallback to title slug (still stable enough)
        title = getattr(instance.job_posting, "title", "unknown")
        return slugify(title) or "unknown"

def get_job_cover_upload_path(instance, filename):
    return f"job_posting/{_safe_job_dir(instance)}/job_cover/{filename}"

class JobPosting(models.Model):
    """
    Central record for a job opening. Drafts can be partially filled.
    Publishing requires a valid application window and org linkage.
    """

    JOB_TYPE_CHOICES = (
        ("full_time", "Full Time"),
        ("part_time", "Part Time"),
        ("internship", "Internship"),
        ("contract", "Contract"),
        ("temporary", "Temporary"),
        ("freelance", "Freelance"),
        ("apprenticeship", "Apprenticeship"),
        ("volunteer", "Volunteer"),
        ("commission_based", "Commission Based"),
    )

    JOB_SITE_CHOICES = (
        ("on_site", "On-site"),
        ("remote", "Remote"),
        ("hybrid", "Hybrid"),
    )
    
    JOB_POSTING_STATUS_CHOICES = (
        ("draft", "Draft"),
        ("published", "Published"),
        ("archived", "Archived"),
        ("closed", "Closed"),
    )

    company = models.ForeignKey(
        Company, on_delete=models.SET_NULL, null=True, blank=True,
        help_text="Company that owns this job posting."
    )
    department = models.ForeignKey(
        CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True,
        help_text="Department under the company."
    )
    office_location = models.CharField(
        max_length=255, null=True, blank=True,
        help_text="Free text location (e.g., 'Dhaka Head Office')."
    )

    title = models.CharField(max_length=255)
    description = models.TextField(help_text="Use rich text in the UI; stored as plain text/HTML here.")
    
    cover_image = ResizedImageField(
        upload_to=get_job_cover_upload_path,
        null=True, blank=True,
        quality=85, # Reasonable quality
        help_text="Optional cover image for the job posting."
    )

    job_type = models.CharField(max_length=20, choices=JOB_TYPE_CHOICES, default="full_time")
    job_site = models.CharField(max_length=20, choices=JOB_SITE_CHOICES, default="on_site")

    application_start_date = models.DateField(null=True, blank=True)
    application_end_date = models.DateField(null=True, blank=True)

    is_published = models.BooleanField(
        default=False,
        help_text="Visible to applicants when True. Requires a valid application window."
    )
    status = models.CharField(
        max_length=20, choices=JOB_POSTING_STATUS_CHOICES, default="draft",
        help_text="Current status of the job posting."
    )
    last_updated_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="last_updated_job_postings"
    )
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_job_postings"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Job Posting"
        verbose_name_plural = "Job Postings"
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["is_published", "application_start_date", "application_end_date"]),
            models.Index(fields=["company", "department"]),
        ]

    def __str__(self):
        return f"{self.title} at {self.company.name if self.company else 'No Company'}"

    # ---- Business logic & validations ----

    def clean(self):
        """
        Validates publishing window and required relationships.
        Called from save(); also runs in admin/forms if you call full_clean().
        """
        # Date logic
        if self.application_start_date and self.application_end_date:
            if self.application_end_date < self.application_start_date:
                raise ValidationError("Application end date cannot be earlier than start date.")

        # Publishing constraints
        if self.is_published:
            # Must have dates
            if not self.application_start_date or not self.application_end_date:
                raise ValidationError("Published jobs must have both application start and end dates.")
            # Must be linked to org context
            if not self.company or not self.department:
                raise ValidationError("Published jobs must be linked to a company and department.")

    def save(self, *args, **kwargs):
        # Always validate on save so invalid states don't hit the DB
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def is_open(self) -> bool:
        """
        True iff the job is published AND today's date is within the application window (inclusive).
        """
        if not self.is_published or not self.application_start_date or not self.application_end_date:
            return False
        today = date.today()
        return self.application_start_date <= today <= self.application_end_date


def get_cv_upload_path(instance, filename):
    return f"job_posting/questionnaire_responses/{_safe_job_dir(instance)}/cv/{filename}"

def get_cover_letter_upload_path(instance, filename):
    return f"job_posting/questionnaire_responses/{_safe_job_dir(instance)}/cover_letters/{filename}"

def get_applicant_photo_path(instance,filename):
    return f"job_posting/questionnaire_responses/{_safe_job_dir(instance)}/applicant_photo/{filename}"

phone_validator = RegexValidator(
    regex=r"^[0-9+\-() ]{6,25}$",
    message="Enter a valid phone number (digits, spaces, +, -, parentheses).",
)

class JobDefaultQuestionAnswer(models.Model):
    """
    Captures a single applicant's default answers for a given JobPosting this is default.
    """

    HIGHEST_EDUCATION_CHOICES = (
        ("HIGH_SCHOOL", "High School"),
        ("DIPLOMA", "Diploma"),
        ("ASSOCIATE_DEGREE", "Associate Degree"),
        ("BACHELORS_DEGREE", "Bachelor's Degree"),
        ("MASTERS_DEGREE", "Master's Degree"),
        ("PHD", "PhD"),
    )

    APPLICATION_STATUS_CHOICES = (
        ('IN_PROGRESS', 'In Progress'),
        ('SHORTLISTED', 'Shortlisted'),
        ('REJECTED', 'Rejected'),
        ('INTERVIEWED', 'Interviewed'),
        ('FINAL_SELECTED', 'Final Selected'),
        ('HIRED', 'Hired'),
    )
    
    GENDER_OPTIONS = (
        ("MALE", "Male"),
        ("FEMALE", "Female"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job_posting = models.ForeignKey(
        JobPosting, on_delete=models.CASCADE, related_name="default_question_answers"
    )

    # Applicant identity
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    email = models.EmailField(null=False,blank=False)
    
    photo=ResizedImageField(
        upload_to=get_applicant_photo_path,
        null=True, blank=True,              #This must be handled in frontend.
                                            #It should stay required in frontend.
        quality=85,
        help_text="Applicant image."
    )

    phone = models.CharField(max_length=25, validators=[phone_validator])
    alternative_phone = models.CharField(
        max_length=25, null=True, blank=True, validators=[phone_validator],
        help_text="Optional alternative phone number."
    )

    highest_achieved_education = models.CharField(
        max_length=50, choices=HIGHEST_EDUCATION_CHOICES
    )
    highest_achieved_education_institution = models.CharField(
        max_length=200, null=True, blank=True
        )
    years_of_experience = models.PositiveIntegerField(
        default=0, validators=[MinValueValidator(0)]
    )
    current_salary = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
        help_text="Current salary in local currency."
    )
    linkedin_profile = models.URLField(null=True, blank=True)
    github_profile = models.URLField(null=True, blank=True)
    portfolio_website = models.URLField(null=True, blank=True)

    current_location = models.CharField(max_length=255, null=True, blank=True)

    expected_salary = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0)],
        help_text="Expected salary in local currency."
    )

    # Files
    resume_or_cv = models.FileField(
        upload_to=get_cv_upload_path,
        validators=[FileExtensionValidator(allowed_extensions=["pdf", "doc", "docx"])],
        help_text="Accepted formats: PDF, DOC, DOCX."
    )
    cover_letter = models.FileField(
        upload_to=get_cover_letter_upload_path, null=True, blank=True,
        validators=[FileExtensionValidator(allowed_extensions=["pdf", "doc", "docx"])],
        help_text="Accepted formats: PDF, DOC, DOCX. Optional."
    )

    # Personal information
    date_of_birth = models.DateField(null=False, blank=False)
    gender = models.CharField(max_length=20, choices=GENDER_OPTIONS,null=False,blank=False)

    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    
    # define if the response is draft or submitted
    is_draft = models.BooleanField(default=False, help_text="True if this is a draft response.")
    
    submitted_at = models.DateTimeField(null=True, blank=True, help_text="Set when the response is submitted.")
    
    # HR Purpose
    hr_notes = models.TextField(null=True, blank=True, help_text="Optional notes for HR review.")
    application_status = models.CharField(
        max_length=20, choices=APPLICATION_STATUS_CHOICES, default='in_progress',
        help_text="Current status of the application."
    )
    
    class Meta:
        verbose_name = "Default Question Answer"
        verbose_name_plural = "Default Question Answers"
        indexes = [
            models.Index(fields=["job_posting", "email"]),
            models.Index(fields=["created_at"]),
        ]
        constraints = [
            # Enforce single submission per email per job
            models.UniqueConstraint(
                fields=["job_posting", "email"], name="uq_job_email_once_per_job"
            )
        ]

    def __str__(self):
        return f"{self.email} → {self.job_posting.title}"

    # ---- Validations ----

    def clean(self):
        # DOB cannot be in the future
        if self.date_of_birth and self.date_of_birth > date.today():
            raise ValidationError({"date_of_birth": "Date of birth cannot be in the future."})

        # minimum age 18.
        if self.date_of_birth and (date.today().year - self.date_of_birth.year) < 18:
            raise ValidationError({"date_of_birth": "Minimum applicant age is 18 years."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


def _safe_job_dir_from_question(question) -> str:
    """
    Build a filesystem-safe base dir using stable IDs:
    job_{job_id}/qnr_{questionnaire_id}/q_{question_id}
    Falls back to slugs if an ID is missing (rare on unsaved instances).
    """
    job_id = getattr(question.questionnaire.job_posting, "id", None)
    qnr_id = getattr(question.questionnaire, "id", None)
    q_id = getattr(question, "id", None)

    job_part = f"job_{job_id}" if job_id else f"job_{slugify(question.questionnaire.job_posting.title or 'unknown')}"
    qnr_part = f"qnr_{qnr_id}" if qnr_id else "qnr_unknown"
    q_part = f"q_{q_id}" if q_id else "q_unknown"
    return f"{job_part}/{qnr_part}/{q_part}"


def get_questionnaire_file_responses_path(instance, filename):
    """
    Final path: job_posting/questionnaire_responses/{job...}/{qnr...}/{q...}/{filename}
    Uses stable IDs rather than raw titles.
    """
    safe_path = _safe_job_dir_from_question(instance.question)
    return f"job_posting/questionnaire_responses/{safe_path}/{filename}"


class JobSpecificQuestionnaireSections(models.Model):
    """Main Questionnaire model for job-specific questions."""

    STATUS_CHOICES = (
        ("DRAFT", "Draft"),
        ("PUBLISHED", "Published"),
        ("ARCHIVED", "Archived"),
        ("CLOSED", "Closed"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255, null=True, blank=True)
    description = models.TextField(null=True, blank=True)

    job_posting = models.ForeignKey(
        JobPosting, on_delete=models.CASCADE, related_name="questionnaires"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="DRAFT")

    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_questionnaires"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Job Specific Questionnaire"
        verbose_name_plural = "Job Specific Questionnaires"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["job_posting"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["status"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        company_name = self.job_posting.company.name if self.job_posting and self.job_posting.company else "No Company"
        title = self.title or "(Untitled)"
        return f"{title} for {self.job_posting.title} at {company_name}"

    @property
    def total_questions(self) -> int:
        return self.questions.count()

    @property
    def total_submissions(self) -> int:
        return self.submissions.count()

class Question(models.Model):
    """Individual question within a questionnaire section."""

    QUESTION_TYPES = [
        # Text types
        ("SHORT_TEXT", "Short answer"),
        ("LONG_TEXT", "Paragraph"),
        # Choice types
        ("MULTIPLE_CHOICE", "Multiple choice"),
        ("CHECKBOXES", "Checkboxes"),
        ("DROPDOWN", "Dropdown"),
        # Upload
        ("FILE_UPLOAD", "File upload"),
        # Scale
        ("LINEAR_SCALE", "Linear scale"),
        # Grid types
        ("MULTIPLE_CHOICE_GRID", "Multiple choice grid"),
        ("CHECKBOX_GRID", "Checkbox grid"),
        # Date and time
        ("DATE", "Date"),
        ("TIME", "Time"),
        # Special
        ("EMAIL", "Email"),
        ("URL", "URL"),
        ("NUMBER", "Number"),
        ("PHONE", "Phone number"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    questionnaire = models.ForeignKey(
        JobSpecificQuestionnaireSections, on_delete=models.CASCADE, related_name="questions"
    )
    question_text = models.TextField(verbose_name="Question Text")
    question_type = models.CharField(max_length=25, choices=QUESTION_TYPES)

    # Question settings
    is_required = models.BooleanField(default=True, verbose_name="Required Question")
    order = models.PositiveIntegerField(verbose_name="Question Order",default=1)
    help_text = models.TextField(blank=True, null=True, verbose_name="Help text shown to the user as a hint")

    # Text validation
    min_length = models.PositiveIntegerField(null=True, blank=True, verbose_name="Minimum length for text questions")
    max_length = models.PositiveIntegerField(null=True, blank=True, verbose_name="Maximum length for text questions")

    # Number validation
    min_value = models.FloatField(null=True, blank=True)
    max_value = models.FloatField(null=True, blank=True)

    # Linear scale settings
    scale_min = models.IntegerField(null=True, blank=True, default=1)
    scale_max = models.IntegerField(null=True, blank=True, default=5)
    scale_min_label = models.CharField(max_length=100, blank=True, null=True)
    scale_max_label = models.CharField(max_length=100, blank=True, null=True)

    # File upload settings (per-question)
    max_file_size_mb = models.PositiveIntegerField(null=True, blank=True, default=10)
    allowed_file_types = models.JSONField(
        null=True, blank=True,
        help_text='List of allowed file extensions in lowercase, e.g. ["pdf","jpg","png","docx"]'
    )

    # Grid settings
    grid_rows = models.JSONField(null=True, blank=True, help_text="List of row labels for grid questions")

    # Other settings
    shuffle_options = models.BooleanField(default=False, help_text="Randomize option order")
    other_option = models.BooleanField(default=False, help_text="Include 'Other' option")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["questionnaire", "order","created_at"]
        verbose_name = "Question"
        verbose_name_plural = "Questions"
        unique_together = ("questionnaire", "order")
        indexes = [
            models.Index(fields=["questionnaire"]),
            models.Index(fields=["order"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        qt = (self.question_text or "").strip()
        prefix = f"Question {self.order} in {self.questionnaire.title or '(Untitled)'} - "
        return prefix + (qt[:50] + "..." if len(qt) > 50 else qt)

    # --- Validations bound to question_type ---

    def clean(self):
        # Linear scale bounds
        if self.question_type == "LINEAR_SCALE":
            if self.scale_min is None or self.scale_max is None:
                raise ValidationError("Linear scale questions require scale_min and scale_max.")
            if self.scale_min >= self.scale_max:
                raise ValidationError("scale_min must be less than scale_max for linear scale questions.")

        # Text length bounds
        if self.question_type in {"SHORT_TEXT", "LONG_TEXT"}:
            if self.min_length and self.max_length and self.min_length > self.max_length:
                raise ValidationError("min_length cannot be greater than max_length for text questions.")

        # Number bounds
        if self.question_type == "NUMBER":
            if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
                raise ValidationError("min_value cannot be greater than max_value for number questions.")

        # Grid config
        if self.question_type in {"MULTIPLE_CHOICE_GRID", "CHECKBOX_GRID"}:
            if not self.grid_rows or not isinstance(self.grid_rows, (list, tuple)) or len(self.grid_rows) == 0:
                raise ValidationError("Grid questions must define non-empty grid_rows.")

        # File config
        if self.question_type == "FILE_UPLOAD":
            if not self.allowed_file_types or not isinstance(self.allowed_file_types, (list, tuple)):
                raise ValidationError("FILE_UPLOAD questions must define allowed_file_types, e.g. ['pdf','jpg'].")
            if self.max_file_size_mb is None or self.max_file_size_mb <= 0:
                raise ValidationError("FILE_UPLOAD questions must define a positive max_file_size_mb.")

class QuestionOption(models.Model):
    """Options for multiple choice, checkboxes, dropdowns, etc."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="options")
    option_text = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["question", "order"]
        verbose_name = "Question Option"
        verbose_name_plural = "Question Options"
        unique_together = ("question", "order")
        indexes = [
            models.Index(fields=["question"]),
            models.Index(fields=["order"]),
        ]

    def __str__(self):
        qt = (self.question.question_text or "").strip()
        return f"Option {self.order} for {qt[:50]}..." if len(qt) > 50 else f"Option {self.order} for {qt}"

class JobSpecificQuestionnaireResponse(models.Model):
    """Complete response header to a questionnaire."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    questionnaire = models.ForeignKey(
        JobSpecificQuestionnaireSections, null=False, blank=False,
        on_delete=models.CASCADE, related_name="submissions"
    )

    # Respondent information
    respondent_email = models.EmailField() # Will get this from the JobDefaultQuestionAnswer Value and link it here
    respondent_ip_address = models.GenericIPAddressField(null=True, blank=True)
    respondent_user_agent = models.TextField(blank=True, null=True)

    submitted_at = models.DateTimeField(auto_now_add=True,null=True, blank=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at", "-last_updated_at"]
        indexes = [
            models.Index(fields=["questionnaire", "respondent_email"]),
            models.Index(fields=["submitted_at"]),
        ]

    def __str__(self):
        return f"Response {self.id} → {self.questionnaire.title or '(Untitled)'} ({self.respondent_email})"

    def save(self, *args, **kwargs):
        # Set submitted_at only once if not provided
        if self.submitted_at is None:
            self.submitted_at = timezone.now()
        super().save(*args, **kwargs)


def get_questionnaire_file_responses_path(instance, filename):
    questionnaire_id = instance.question.questionnaire.id
    question_id = instance.question.id
    job_posting_title=instance.question.questionnaire.job_posting.title
    return f"job_posting/questionnaire_responses/{job_posting_title}/{questionnaire_id}/{question_id}/{filename}"

class FileUploadAnswers(models.Model):
    """File upload for answers which requires uploading files for FILE_UPLOAD questions."""

    question = models.ForeignKey(Question, null=False, blank=False, on_delete=models.CASCADE)
    file = models.FileField(
        upload_to=get_questionnaire_file_responses_path
    )

    class Meta:
        verbose_name = "File Upload Answer"
        verbose_name_plural = "File Upload Answers"
        indexes = [
            models.Index(fields=["question"]),
        ]

    def __str__(self):
        return f"Question: {self.question.id} - File: {self.file.name}"

    def clean(self):
        """
        Enforce per-question file settings:
        - extension must be in question.allowed_file_types
        - size must be <= question.max_file_size_mb
        """
        q = self.question
        # Validate extension against question.allowed_file_types
        if q.allowed_file_types:
            ext = (self.file.name.rsplit(".", 1)[-1] or "").lower()
            if ext not in {e.lower() for e in q.allowed_file_types}:
                raise ValidationError(
                    {"file": f"File type '.{ext}' not allowed. Allowed: {', '.join(q.allowed_file_types)}"}
                )

        # Size check
        if q.max_file_size_mb:
            max_bytes = int(q.max_file_size_mb) * 1024 * 1024
            if hasattr(self.file, "size") and self.file.size and self.file.size > max_bytes:
                raise ValidationError({"file": f"File exceeds {q.max_file_size_mb} MB limit."})


class QuestionResponse(models.Model):
    """Individual answer to a single question."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    questionnaire_response = models.ForeignKey(
        JobSpecificQuestionnaireResponse, null=False, blank=False, on_delete=models.CASCADE
    )
    question = models.ForeignKey(Question, null=False, blank=False, on_delete=models.CASCADE)

    # Response data for different question types
    text_response = models.TextField(null=True, blank=True)

    # For multiple choice, checkboxes, dropdown
    selected_options = models.ManyToManyField(QuestionOption, blank=True, help_text="Choice-based selections")

    # File answer handling
    uploaded_files = models.ManyToManyField(FileUploadAnswers, blank=True)

    # Grid responses:
    # - For CHECKBOX_GRID: {row_label: [option_ids]}
    # - For MULTIPLE_CHOICE_GRID: {row_label: option_id}
    grid_response = models.JSONField(null=True, blank=True)

    # Scale response
    scale_value = models.IntegerField(null=True, blank=True)

    # Date/time responses
    date_response = models.DateField(null=True, blank=True)
    time_response = models.TimeField(null=True, blank=True)

    # Number response
    number_response = models.FloatField(null=True, blank=True)

    # Other option text
    other_text = models.TextField(null=True, blank=True)

    answered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ["questionnaire_response", "question"]
        indexes = [
            models.Index(fields=["questionnaire_response", "question"]),
        ]

    def __str__(self):
        qt = (self.question.question_text or "").strip()
        return f"Response to: {qt[:50]}"

    # ---------------- Validation per question type ---------------- #

    def _ensure_no_value(self, *field_names: Iterable[str]):
        """Utility to assert that non-relevant fields are empty (optional; use if you want strictness)."""
        for name in field_names:
            val = getattr(self, name)
            if val not in (None, "", [], {}):
                raise ValidationError({name: "Unexpected value for this question type."})

    def clean(self):
        q = self.question
        qtype = q.question_type

        # Requiredness: ensure at least "some" value exists depending on type.
        def ensure_required(present: bool, field_map=None):
            if q.is_required and not present:
                raise ValidationError(field_map or {"__all__": "This question is required."})

        # TEXT and special text-like
        if qtype in {"SHORT_TEXT", "LONG_TEXT", "EMAIL", "URL", "PHONE"}:
            ensure_required(bool(self.text_response), {"text_response": "Required."})
            if self.text_response:
                if q.min_length and len(self.text_response) < q.min_length:
                    raise ValidationError({"text_response": f"Minimum length is {q.min_length}."})
                if q.max_length and len(self.text_response) > q.max_length:
                    raise ValidationError({"text_response": f"Maximum length is {q.max_length}."})

        # NUMBER
        elif qtype == "NUMBER":
            ensure_required(self.number_response is not None, {"number_response": "Required."})
            if self.number_response is not None:
                if q.min_value is not None and self.number_response < q.min_value:
                    raise ValidationError({"number_response": f"Must be ≥ {q.min_value}."})
                if q.max_value is not None and self.number_response > q.max_value:
                    raise ValidationError({"number_response": f"Must be ≤ {q.max_value}."})

        # LINEAR_SCALE
        elif qtype == "LINEAR_SCALE":
            ensure_required(self.scale_value is not None, {"scale_value": "Required."})
            if self.scale_value is not None:
                if q.scale_min is None or q.scale_max is None:
                    raise ValidationError("Question has invalid scale bounds.")
                if not (q.scale_min <= self.scale_value <= q.scale_max):
                    raise ValidationError({"scale_value": f"Must be between {q.scale_min} and {q.scale_max}."})

        # DATE/TIME
        elif qtype == "DATE":
            ensure_required(self.date_response is not None, {"date_response": "Required."})
        elif qtype == "TIME":
            ensure_required(self.time_response is not None, {"time_response": "Required."})

        # CHOICES
        elif qtype in {"MULTIPLE_CHOICE", "DROPDOWN"}:
            # exactly one selection normally
            count = self.selected_options.count()
            ensure_required(count == 1 or (count == 0 and bool(self.other_text)),
                            {"selected_options": "Select one or provide Other."})
            # Ensure options belong to this question
            if count:
                invalid = self.selected_options.exclude(question=q).exists()
                if invalid:
                    raise ValidationError({"selected_options": "Contains options from a different question."})

        elif qtype == "CHECKBOXES":
            count = self.selected_options.count()
            ensure_required(count > 0 or bool(self.other_text),
                            {"selected_options": "Select at least one or provide Other."})
            if count and self.selected_options.exclude(question=q).exists():
                raise ValidationError({"selected_options": "Contains options from a different question."})

        # GRIDS
        elif qtype in {"MULTIPLE_CHOICE_GRID", "CHECKBOX_GRID"}:
            ensure_required(bool(self.grid_response), {"grid_response": "Required."})
            # Basic structure checks
            if not isinstance(self.grid_response, dict):
                raise ValidationError({"grid_response": "Must be an object keyed by row label."})

        # FILE UPLOAD
        elif qtype == "FILE_UPLOAD":
            ensure_required(self.uploaded_files.exists(), {"uploaded_files": "At least one file required."})
            # All files should belong to this question
            if self.uploaded_files.exclude(question=q).exists():
                raise ValidationError({"uploaded_files": "Files include uploads for a different question."})