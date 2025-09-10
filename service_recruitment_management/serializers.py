import os
from pathlib import Path
from datetime import date, timedelta
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Avg, Min, Max, Q, F, Case, When, IntegerField,Value,CharField,Prefetch
from django.db.models.functions import TruncDate, ExtractYear, Coalesce
from rest_framework import serializers
from .models import *


class JobPostingSerializer(serializers.ModelSerializer):
    
    # Custom fields for better control
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    days_until_start = serializers.SerializerMethodField()
    days_until_end = serializers.SerializerMethodField()
    is_active = serializers.SerializerMethodField()
    application_period_days = serializers.SerializerMethodField()
    
    class Meta:
        model = JobPosting
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'status_display', 
                           'days_until_start', 'days_until_end', 'is_active', 
                           'application_period_days')
        extra_kwargs = {
            'application_start_date': {
                'help_text': 'Date when applications start being accepted',
                'error_messages': {
                    'invalid': 'Enter a valid date for application start.',
                    'required': 'Application start date is required for publishing.'
                }
            },
            'application_end_date': {
                'help_text': 'Date when applications stop being accepted',
                'error_messages': {
                    'invalid': 'Enter a valid date for application end.',
                    'required': 'Application end date is required for publishing.'
                }
            },
            'title': {
                'error_messages': {
                    'required': 'Job title is required.',
                    'blank': 'Job title cannot be empty.'
                }
            },
            'company': {
                'error_messages': {
                    'required': 'Company is required.',
                    'does_not_exist': 'Selected company does not exist.'
                }
            },
            'department': {
                'error_messages': {
                    'required': 'Department is required.',
                    'does_not_exist': 'Selected department does not exist.'
                }
            }
        }
    
    def __init__(self, *args, **kwargs):
        """Initialize serializer with context-aware behavior"""
        super().__init__(*args, **kwargs)
        
        # Get context information
        request = self.context.get('request')
        action = getattr(request, 'action', None) if request else None
        
        # Make certain fields required based on action
        if action in ['create_job_posting', 'publish_job_posting']:
            self._make_publishing_fields_conditional()
    
    def _make_publishing_fields_conditional(self):
        """Make certain fields required when publishing"""
        # These fields are required for publishing but optional for drafts
        publishing_required_fields = ['company', 'department']
        
        for field_name in publishing_required_fields:
            if field_name in self.fields:
                self.fields[field_name].required = True
    
    def get_days_until_start(self, obj):
        """Calculate days until application start date"""
        if obj.application_start_date:
            delta = obj.application_start_date - date.today()
            return delta.days
        return None
    
    def get_days_until_end(self, obj):
        """Calculate days until application end date"""
        if obj.application_end_date:
            delta = obj.application_end_date - date.today()
            return delta.days
        return None
    
    def get_is_active(self, obj):
        """Check if job posting is currently active for applications"""
        if not obj.is_published:
            return False
        
        today = date.today()
        if obj.application_start_date and obj.application_end_date:
            return obj.application_start_date <= today <= obj.application_end_date
        return False
    
    def get_application_period_days(self, obj):
        """Calculate total application period in days"""
        if obj.application_start_date and obj.application_end_date:
            delta = obj.application_end_date - obj.application_start_date
            return delta.days
        return None
    
    def validate_title(self, value):
        """Validate job title"""
        if not value or not value.strip():
            raise serializers.ValidationError("Job title cannot be empty.")
        
        # Check for minimum length
        if len(value.strip()) < 3:
            raise serializers.ValidationError("Job title must be at least 3 characters long.")
        
        # Check for maximum length
        if len(value) > 200:
            raise serializers.ValidationError("Job title cannot exceed 200 characters.")
        
        return value.strip()
    
    def validate_application_start_date(self, value):
        """Validate application start date"""
        if value:
            # Don't allow dates too far in the past
            if value < date.today() - timedelta(days=1):
                raise serializers.ValidationError(
                    "Application start date cannot be more than 1 day in the past."
                )
            
            # Don't allow dates too far in the future
            if value > date.today() + timedelta(days=365):
                raise serializers.ValidationError(
                    "Application start date cannot be more than 1 year in the future."
                )
        
        return value
    
    def validate_application_end_date(self, value):
        """Validate application end date"""
        if value:
            # Don't allow dates in the past
            if value < date.today():
                raise serializers.ValidationError(
                    "Application end date cannot be in the past."
                )
            
            # Don't allow dates too far in the future
            if value > date.today() + timedelta(days=730):  # 2 years
                raise serializers.ValidationError(
                    "Application end date cannot be more than 2 years in the future."
                )
        
        return value
    
    def validate_cover_image(self, value):
        """Validate cover image file"""
        if value:
            # Check file size (5MB limit)
            if value.size > 5 * 1024 * 1024:
                raise serializers.ValidationError(
                    "Cover image file size cannot exceed 5MB."
                )
            
            # Check file type
            allowed_types = ['image/jpeg', 'image/jpg', 'image/png', 'image/gif']
            if value.content_type not in allowed_types:
                raise serializers.ValidationError(
                    "Cover image must be a JPEG, PNG, or GIF file."
                )
        
        return value
    
    def validate(self, attrs):
        """Cross-field validation"""
        attrs = super().validate(attrs)
        
        # Get the instance for update operations
        instance = getattr(self, 'instance', None)
        
        # Validate date range consistency
        self._validate_date_range(attrs, instance)
    
        
        # Validate publishing requirements
        self._validate_publishing_requirements(attrs, instance)
        
        # Validate company and department relationship
        self._validate_company_department_relationship(attrs, instance)
        
        # Validate update restrictions for published jobs
        self._validate_update_restrictions(attrs, instance)
        
        return attrs
    
    def _validate_date_range(self, attrs, instance):
        """Validate application date range"""
        start_date = attrs.get('application_start_date')
        end_date = attrs.get('application_end_date')
        
        # Use existing values if not being updated
        if instance:
            start_date = start_date or instance.application_start_date
            end_date = end_date or instance.application_end_date
        
        # Both dates must be provided together
        if (start_date is None) != (end_date is None):
            raise serializers.ValidationError({
                'application_dates': 'Both application start and end dates must be provided together.'
            })
        
        # Validate date order
        if start_date and end_date:
            if start_date >= end_date:
                raise serializers.ValidationError({
                    'application_end_date': 'Application end date must be after the start date.'
                })
            
            # Validate minimum application period (at least 1 day)
            if (end_date - start_date).days < 1:
                raise serializers.ValidationError({
                    'application_dates': 'Application period must be at least 1 day.'
                })
            
            # Validate maximum application period (not more than 1 year)
            if (end_date - start_date).days > 365:
                raise serializers.ValidationError({
                    'application_dates': 'Application period cannot exceed 1 year.'
                })
    
    def _validate_publishing_requirements(self, attrs, instance):
        """Validate requirements for publishing a job"""
        is_published = attrs.get('is_published')
        
        # If trying to publish, ensure all required fields are present
        if is_published:
            current_is_published = instance.is_published if instance else False
            
            # Check if already published (only if this is an update operation)
            if instance and current_is_published:
                raise serializers.ValidationError({
                    'is_published': 'Job posting is already published. Unpublish first to make changes.'
                })
            
            # Required fields for publishing
            required_for_publishing = {
                'company': attrs.get('company') or (instance.company if instance else None),
                'department': attrs.get('department') or (instance.department if instance else None),
                'title': attrs.get('title') or (instance.title if instance else None),
                'description': attrs.get('description') or (instance.description if instance else None),
                'application_start_date': attrs.get('application_start_date') or (instance.application_start_date if instance else None),
                'application_end_date': attrs.get('application_end_date') or (instance.application_end_date if instance else None),
            }
            
            missing_fields = [field for field, value in required_for_publishing.items() if not value]
            
            if missing_fields:
                raise serializers.ValidationError({
                    'publishing_requirements': f'The following fields are required for publishing: {", ".join(missing_fields)}'
                })
    
    def _validate_company_department_relationship(self, attrs, instance):
        """Validate that department belongs to the specified company"""
        company = attrs.get('company')
        department = attrs.get('department')
        
        # Use existing values if not being updated
        if instance:
            company = company or instance.company
            department = department or instance.department
        
        if company and department:
            if department.company != company:
                raise serializers.ValidationError({
                    'department': 'Selected department does not belong to the specified company.'
                })
    
    def _validate_update_restrictions(self, attrs, instance):
        """Validate update restrictions for published jobs"""
        if not instance:
            return  # This is a create operation
        
        # Check if trying to update a published job
        if instance.is_published and not attrs.get('is_published', True) is False:
            # Allow only specific fields to be updated for published jobs
            allowed_updates = {'is_published'}  # Only allow unpublishing
            
            attempted_updates = set(attrs.keys()) - allowed_updates
            if attempted_updates:
                raise serializers.ValidationError({
                    'update_restriction': 'Published job postings can only be unpublished. '
                                        'To make other changes, unpublish the job first.'
                })
    
    def create(self, validated_data):
        """Custom create method with proper defaults"""
        # Set default status based on is_published
        if 'status' not in validated_data:
            validated_data['status'] = 'published' if validated_data.get('is_published', False) else 'draft'
        
        return super().create(validated_data)
    
    def update(self, instance, validated_data):
        """Enhanced update method with better logic"""
        # Handle status field updates
        if 'is_published' in validated_data:
            if validated_data['is_published']:
                validated_data['status'] = 'published'
            else:
                validated_data['status'] = 'draft'
        
        # Handle cover image replacement
        self._handle_cover_image_replacement(instance, validated_data)
        
        return super().update(instance, validated_data)
    
    def _handle_cover_image_replacement(self, instance, validated_data):
        """Handle cover image file replacement safely"""
        new_cover_image = validated_data.get('cover_image')
        
        if new_cover_image and instance.cover_image:
            try:
                # Get the old file path
                old_image_path = instance.cover_image.path
                
                # Check if the old file exists and is different from the new one
                if os.path.isfile(old_image_path):
                    # Only delete if it's actually a different file
                    if hasattr(new_cover_image, 'name') and new_cover_image.name != os.path.basename(old_image_path):
                        try:
                            os.remove(old_image_path)
                        except OSError as e:
                            # Log the error but don't fail the update
                            print(f"Warning: Could not delete old cover image {old_image_path}: {e}")
            except (ValueError, AttributeError) as e:
                # Handle cases where the old image path is not accessible
                print(f"Warning: Could not access old cover image path: {e}")
    
    def to_representation(self, instance):
        """Customize the output representation"""
        data = super().to_representation(instance)
        
        # Add computed fields
        request = self.context.get('request')
        if request:
            # Add URLs for related actions
            data['actions'] = self._get_available_actions(instance, request)
        
        # Format dates for better readability
        if data.get('application_start_date'):
            data['application_start_date_formatted'] = instance.application_start_date.strftime('%B %d, %Y')
        
        if data.get('application_end_date'):
            data['application_end_date_formatted'] = instance.application_end_date.strftime('%B %d, %Y')
        
        return data
    
    def _get_available_actions(self, instance, request):
        """Get available actions for the current job posting"""
        actions = {}
        
        if instance.is_published:
            actions['unpublish'] = True
            actions['update'] = False
            actions['delete'] = False
        else:
            actions['publish'] = True
            actions['update'] = True
            actions['delete'] = True
        
        # Always allow read operations
        actions['fetch'] = True
        
        return actions


class JobPostingListSerializer(JobPostingSerializer):
    """Simplified serializer for list views with essential fields only"""
    
    class Meta(JobPostingSerializer.Meta):
        fields = [
            'id', 'title', 'company', 'department', 'job_type', 'office_location',
            'is_published', 'status', 'application_start_date', 'application_end_date',
            'created_at', 'updated_at', 'status_display', 'is_active'
        ]


class JobPostingDetailSerializer(JobPostingSerializer):
    """Detailed serializer for single job views with all fields and relationships"""
    
    company_name = serializers.CharField(source='company.name', read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True)
    
    print(JobPostingSerializer.Meta.fields)
    class Meta(JobPostingSerializer.Meta):
        fields = '__all__'


class JobPostingCreateSerializer(JobPostingSerializer):
    """Specialized serializer for job creation with specific validations"""
    
    class Meta(JobPostingSerializer.Meta):
        # Ensure these fields are required for creation
        extra_kwargs = {
            **JobPostingSerializer.Meta.extra_kwargs,
            'title': {'required': True},
            'company': {'required': True},
            'department': {'required': True},
            'description': {'required': True},
        }
    
    def validate(self, attrs):
        """Additional validation for job creation"""
        attrs = super().validate(attrs)
        
        # If creating as published, ensure all required fields are present
        if attrs.get('is_published', False):
            required_fields = ['application_start_date', 'application_end_date']
            missing = [field for field in required_fields if not attrs.get(field)]
            
            if missing:
                raise serializers.ValidationError({
                    'publishing': f'To publish immediately, provide: {", ".join(missing)}'
                })
        
        return attrs


class JobPostingPublishSerializer(serializers.Serializer):
    """Serializer for bulk publish/unpublish operations"""
    
    ids = serializers.ListField(
        child=serializers.IntegerField(),
        min_length=1,
        max_length=50,  # Limit bulk operations
        help_text="List of job posting IDs to publish/unpublish"
    )
    
    def validate_ids(self, value):
        """Validate that all IDs are unique and valid"""
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate job posting IDs found.")
        
        return value

class JobQuestionnaireSectionPublishSerializer(serializers.Serializer):
    '''Serializers for bluk publish/unpublish operations'''
    
    ids=serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1,
        max_length=50,
        help_text="List of job posting IDs to publish/unpublish"
    )
    
    def validate_ids(self,value):
        """Validate that all IDs are unique and valid"""
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate job posting IDs found.")
        
        return value


class JobPostingBulkDeleteSerializer(serializers.Serializer):
    """Serializer for bulk delete operations"""
    
    ids = serializers.ListField(
        child=serializers.IntegerField(),
        min_length=1,
        max_length=20,  # Lower limit for delete operations
        help_text="List of job posting IDs to delete"
    )
    
    force = serializers.BooleanField(
        default=False,
        help_text="Force delete (use with caution)"
    )
    
    def validate_ids(self, value):
        """Validate that all IDs are unique"""
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate job posting IDs found.")
        
        return value

class ApplicantJobDefaultQuestionAnswerSerializer(serializers.ModelSerializer):
    """Serializer for default questions related to job postings"""
    
    class Meta:
        model = JobDefaultQuestionAnswer
        fields = ['id', 'job_posting', 
                  'first_name', 'last_name', 'email',
                  'phone','alternative_phone','highest_achieved_education',
                  'highest_achieved_education_institution',
                  'years_of_experience', 'current_salary',
                  'linkedin_profile', 'github_profile', 'portfolio_website',
                  'current_location', 'expected_salary', 'resume_or_cv',
                  'cover_letter','date_of_birth','gender'
                  ]
        read_only_fields = ['id', 'title']
    
    def validate_default_questions(self, value):
        """Ensure default questions are not empty"""
        if not value:
            raise serializers.ValidationError("Default questions cannot be empty.")
        
        return value

class JobDefaultQuestionAnswerApplicantSerializer(serializers.ModelSerializer):
    """
    Serializer for applicant to submit answers to job default questions.
    Used for CREATE operations only.
    """
    
    class Meta:
        model = JobDefaultQuestionAnswer
        fields = [
            'id', 'job_posting', 'first_name', 'last_name', 'email', 'phone', 
            'alternative_phone', 'highest_achieved_education', 
            'highest_achieved_education_institution', 'years_of_experience', 
            'current_salary', 'linkedin_profile', 'github_profile', 
            'portfolio_website', 'current_location', 'expected_salary', 
            'resume_or_cv', 'cover_letter', 'date_of_birth', 'gender', 
            'is_draft', 'submitted_at','photo'
        ]
        read_only_fields = ['id', 'created_at']
        
    def validate(self, data):
        """Custom validation for applicant submission"""
        # Ensure submitted applications are not drafts
        if not data.get('is_draft', False) and not data.get('submitted_at'):
            from django.utils import timezone
            data['submitted_at'] = timezone.now()
        
        # Check if user already submitted for this job
        if self.instance is None:  # Creating new instance
            existing = JobDefaultQuestionAnswer.objects.filter(
                job_posting=data['job_posting'],
                email=data['email']
            ).exists()
            if existing:
                raise serializers.ValidationError(
                    "You have already submitted an application for this job."
                )
        
        return data

class JobDefaultQuestionAnswerApplicantReadSerializer(serializers.ModelSerializer):
    """
    Read-only serializer for applicant to view their own submission.
    """
    job_posting_title = serializers.CharField(source='job_posting.title', read_only=True)
    application_status_display = serializers.CharField(source='get_application_status_display', read_only=True)
    
    class Meta:
        model = JobDefaultQuestionAnswer
        fields = [
            'id', 'job_posting', 'job_posting_title', 'first_name', 'last_name', 
            'email', 'phone', 'alternative_phone', 'highest_achieved_education', 
            'highest_achieved_education_institution', 'years_of_experience', 
            'current_salary', 'linkedin_profile', 'github_profile', 
            'portfolio_website', 'current_location', 'expected_salary', 
            'resume_or_cv', 'cover_letter', 'date_of_birth', 'gender', 
            'is_draft', 'submitted_at', 'created_at', 'application_status',
            'application_status_display'
        ]
        read_only_fields = '__all__'

class QuestionOptionSerializer(serializers.ModelSerializer):
    '''Serializer for question option'''
    class Meta:
        model=QuestionOption
        fields=['id','option_text','order']
        read_only_fields = ['id']
    def validate_order(self,value):
        if value<0:
            raise serializers.ValidationError("Order must be a positive integer.")
        return value

class QuestionSerializer(serializers.ModelSerializer):
    '''Serializer for individual questions'''
    
    options=QuestionOptionSerializer(many=True,required=False)
    
    class Meta:
        model = Question
        fields = [
            'id', 'questionnaire', 'question_text', 'question_type', 'is_required', 'order',
            'help_text', 'min_length', 'max_length', 'min_value', 'max_value',
            'scale_min', 'scale_max', 'scale_min_label', 'scale_max_label',
            'max_file_size_mb', 'allowed_file_types', 'grid_rows', 'shuffle_options',
            'other_option', 'options', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def create(self,validated_data):
        options_data=validated_data.pop('options',[])
        question=Question.objects.create(**validated_data)
        
        for option_data in options_data:
            QuestionOption.objects.create(question=question, **option_data)
        return question
    def update(self,instance,validated_data):
        options_data=validated_data.pop('options',[])
        
        # Update Question Fields
        for attr,value in validated_data.items():
            setattr(instance,attr,value)
        instance.save()
        
        # Handle options data:
        if options_data:
            # delete existing options and create new ones
            instance.options.all().delete()
            for option_data in options_data:
                QuestionOption.objects.create(question=instance,**option_data)
        return instance

class JobSpecificQuestionnaireSectionsSerializer(serializers.ModelSerializer):
    '''Serializer for questionnaire sections'''
    questions=QuestionSerializer(many=True,read_only=True)
    created_by_name=serializers.CharField(source='created_by.username',read_only=True)
    job_posting_title=serializers.CharField(source='job_posting.title',read_only=True)
    
    class Meta:
        model=JobSpecificQuestionnaireSections
        fields=[
            'id', 'title', 'description', 'job_posting', 'status', 'created_by',
            'created_by_name', 'job_posting_title', 'questions', 'total_questions',
            'total_submissions', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at', 'total_questions', 'total_submissions']

class JobSpecificQuestionnaireSectionsCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating questionnaire sections"""
    class Meta:
        model=JobSpecificQuestionnaireSections
        fields = ['title', 'description', 'job_posting', 'status']

    def validate_job_posting(self,value):
        if not value:
            raise serializers.ValidationError("Job Posting is required")
        return value

class FileUploadAnswersSerializer(serializers.ModelSerializer):
    '''Serializer for file upload answers'''
    
    class Meta:
        model=FileUploadAnswers
        fields = ['id', 'question', 'file']
        read_only_fields = ['id']

class QuestionResponseSerializer(serializers.ModelSerializer):
    '''Serializer for question response'''
    uploaded_files=FileUploadAnswersSerializer(many=True,read_only=True)
    question_text = serializers.CharField(source='question.question_text', read_only=True)
    question_type = serializers.CharField(source='question.question_type', read_only=True)

    class Meta:
        model = QuestionResponse
        fields = [
            'id', 'question', 'question_text', 'question_type', 'text_response',
            'selected_options', 'uploaded_files', 'grid_response', 'scale_value',
            'date_response', 'time_response', 'number_response', 'other_text',
            'answered_at'
        ]
        read_only_fields = ['id', 'answered_at']

class JobSpecificQuestionnaireResponseSerializer(serializers.ModelSerializer):
    """Serializer for questionnaire responses"""
    question_responses = QuestionResponseSerializer(source='questionresponse_set', many=True, read_only=True)
    questionnaire_title = serializers.CharField(source='questionnaire.title', read_only=True)

    class Meta:
        model = JobSpecificQuestionnaireResponse
        fields = [
            'id', 'questionnaire', 'questionnaire_title', 'respondent_email',
            'respondent_ip_address', 'respondent_user_agent', 'submitted_at',
            'last_updated_at', 'question_responses'
        ]
        read_only_fields = ['id', 'submitted_at', 'last_updated_at']

class JobSpecificQuestionnaireResponseCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating questionnaire responses"""
    class Meta:
        model = JobSpecificQuestionnaireResponse
        fields = ['questionnaire', 'respondent_email', 'respondent_ip_address', 'respondent_user_agent']

class JobDefaultQuestionAnswerSerializer(serializers.ModelSerializer):
    """Serializer for default question answers"""
    job_posting_title = serializers.CharField(source='job_posting.title', read_only=True)
    
    class Meta:
        model = JobDefaultQuestionAnswer
        fields = [
            'id', 'job_posting', 'job_posting_title', 'first_name', 'last_name', 'email',
            'phone', 'alternative_phone', 'highest_achieved_education',
            'highest_achieved_education_institution', 'years_of_experience',
            'current_salary', 'linkedin_profile', 'github_profile', 'portfolio_website',
            'current_location', 'expected_salary', 'resume_or_cv', 'cover_letter',
            'date_of_birth', 'gender', 'created_at', 'is_draft', 'submitted_at',
            'hr_notes', 'application_status'
        ]
        read_only_fields = ['id', 'created_at']


class QuestionnaireListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing questionnaires"""
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)
    job_posting_title = serializers.CharField(source='job_posting.title', read_only=True)
    
    class Meta:
        model = JobSpecificQuestionnaireSections
        fields = [
            'id', 'title', 'description', 'status', 'job_posting_title',
            'created_by_name', 'total_questions', 'total_submissions',
            'created_at', 'updated_at'
        ]
class ResponseListSerializer(serializers.ModelSerializer):
    """Simplified serializer for listing responses"""
    questionnaire_title = serializers.CharField(source='questionnaire.title', read_only=True)
    
    class Meta:
        model = JobSpecificQuestionnaireResponse
        fields = [
            'id', 'questionnaire_title', 'respondent_email',
            'submitted_at', 'last_updated_at'
        ]
class ResponseDownloadSerializer(serializers.ModelSerializer):
    """Detailed serializer for downloading responses"""
    questionnaire = JobSpecificQuestionnaireSectionsSerializer(read_only=True)
    question_responses = QuestionResponseSerializer(source='questionresponse_set', many=True, read_only=True)
    
    class Meta:
        model = JobSpecificQuestionnaireResponse
        fields = [
            'id', 'questionnaire', 'respondent_email', 'respondent_ip_address',
            'submitted_at', 'last_updated_at', 'question_responses'
        ]

class JobCardsAnalyticsSerializer(serializers.ModelSerializer):
    # Core volumes
    total_applications = serializers.SerializerMethodField()
    submitted_applications = serializers.SerializerMethodField()
    draft_applications = serializers.SerializerMethodField()

    # Pipeline / funnel
    status_breakdown = serializers.SerializerMethodField()

    # Applicant makeup
    gender_breakdown = serializers.SerializerMethodField()
    education_distribution = serializers.SerializerMethodField()
    experience_buckets = serializers.SerializerMethodField()
    top_institutions = serializers.SerializerMethodField()
    top_locations = serializers.SerializerMethodField()

    # Compensation
    current_salary_stats = serializers.SerializerMethodField()
    expected_salary_stats = serializers.SerializerMethodField()

    # Timing / trend
    submission_timeline_30d = serializers.SerializerMethodField()
    recent_7d_new = serializers.SerializerMethodField()

    # Profile & files
    profile_links_presence = serializers.SerializerMethodField()
    resume_format_distribution = serializers.SerializerMethodField()

    class Meta:
        model = JobPosting
        fields = [
            "id", "title",

            # volumes
            "total_applications", "submitted_applications", "draft_applications",

            # pipeline
            "status_breakdown",

            # applicant makeup
            "gender_breakdown", "education_distribution", "experience_buckets",
            "top_institutions", "top_locations",

            # compensation
            "current_salary_stats", "expected_salary_stats",

            # timing / trend
            "submission_timeline_30d", "recent_7d_new",

            # profile & files
            "profile_links_presence", "resume_format_distribution",
        ]

    # ---------- Query Helpers ----------
    def _qs(self, obj):
        return JobDefaultQuestionAnswer.objects.filter(job_posting=obj)

    # ---------- Core volumes ----------
    def get_total_applications(self, obj):
        return self._qs(obj).count()

    def get_submitted_applications(self, obj):
        return self._qs(obj).filter(is_draft=False).count()

    def get_draft_applications(self, obj):
        return self._qs(obj).filter(is_draft=True).count()

    # ---------- Pipeline / funnel ----------
    def get_status_breakdown(self, obj):
        """
        Count per application_status for submitted apps only (ignore drafts).
        """
        qs = (self._qs(obj)
              .filter(is_draft=False)
              .values("application_status")
              .annotate(count=Count("id")))
        # Return as {STATUS: count, ...}
        return {row["application_status"]: row["count"] for row in qs}

    # ---------- Applicant makeup ----------
    def get_gender_breakdown(self, obj):
        qs = (self._qs(obj)
              .values("gender")
              .annotate(count=Count("id")))
        return {row["gender"]: row["count"] for row in qs}

    def get_education_distribution(self, obj):
        qs = (self._qs(obj)
              .values("highest_achieved_education")
              .annotate(count=Count("id")))
        return {row["highest_achieved_education"]: row["count"] for row in qs}

    def get_experience_buckets(self, obj):
        """
        Buckets: 0, 1–2, 3–5, 6–10, 11-15, 15+ (years_of_experience is PositiveIntegerField)
        """
        qs = self._qs(obj).aggregate(
            y0=Count("id", filter=Q(years_of_experience=0)),
            y1_2=Count("id", filter=Q(years_of_experience__gte=1, years_of_experience__lte=2)),
            y3_5=Count("id", filter=Q(years_of_experience__gte=3, years_of_experience__lte=5)),
            y6_10=Count("id", filter=Q(years_of_experience__gte=6, years_of_experience__lte=10)),
            y11_15=Count("id", filter=Q(years_of_experience__gte=11,years_of_experience__lte=15)),
            y15p=Count("id", filter=Q(years_of_experience__gte=15)),
        )
        return {
            "0": qs["y0"],
            "1-2": qs["y1_2"],
            "3-5": qs["y3_5"],
            "6-10": qs["y6_10"],
            "11-15": qs["y11_15"],
            "15+":qs["y15p"]
        }

    def get_top_institutions(self, obj):
        """
        Top 5 institutions (NULL/blank -> 'Unknown')
        """
        qs = (
            self._qs(obj)
            .annotate(
                inst=Case(
                    When(
                        Q(highest_achieved_education_institution__isnull=True) |
                        Q(highest_achieved_education_institution=""),
                        then=Value("Unknown"),
                    ),
                    default=F("highest_achieved_education_institution"),
                    output_field=CharField(),
                )
            )
            .values("inst")
            .annotate(count=Count("id"))
            .order_by("-count", "inst")[:5]
        )
        return [{"institution": r["inst"], "count": r["count"]} for r in qs]

    def get_top_locations(self, obj):
        """
        Top 10 current_location (NULL/blank -> 'Unknown')
        """
        qs = (
            self._qs(obj)
            .annotate(
                loc=Case(
                    When(Q(current_location__isnull=True) | Q(current_location=""),
                        then=Value("Unknown")),
                    default=F("current_location"),
                    output_field=CharField(),
                )
            )
            .values("loc")
            .annotate(count=Count("id"))
            .order_by("-count", "loc")[:10]
        )
        return [{"location": r["loc"], "count": r["count"]} for r in qs]

    # ---------- Compensation ----------
    def get_current_salary_stats(self, obj):
        qs = self._qs(obj).exclude(current_salary__isnull=True)
        agg = qs.aggregate(
            min=Min("current_salary"),
            avg=Avg("current_salary"),
            max=Max("current_salary"),
            n=Count("id"),
        )
        return agg  # {"min": ..., "avg": ..., "max": ..., "n": ...}

    def get_expected_salary_stats(self, obj):
        qs = self._qs(obj).exclude(expected_salary__isnull=True)
        agg = qs.aggregate(
            min=Min("expected_salary"),
            avg=Avg("expected_salary"),
            max=Max("expected_salary"),
            n=Count("id"),
        )
        return agg

    # ---------- Timing / trend ----------
    def get_submission_timeline_30d(self, obj):
        """
        Submitted (is_draft=False) per day counts for last 30 days based on submitted_at.
        """
        qs = (self._qs(obj)
              .filter(is_draft=False, submitted_at__isnull=False)
              .filter(submitted_at__date__gte=F("submitted_at__date") - 30)  # will be ignored; use explicit range below
              )

        # Better: compute explicit range with TruncDate grouping, no Python dates here
        grouped = (self._qs(obj)
                   .filter(is_draft=False, submitted_at__isnull=False)
                   .annotate(d=TruncDate("submitted_at"))
                   .values("d")
                   .annotate(count=Count("id"))
                   .order_by("d"))
        return [{ "date": r["d"], "count": r["count"] } for r in grouped]

    def get_recent_7d_new(self, obj):
        """
        New (created_at) in the last 7 days.
        """
        from django.utils import timezone
        now = timezone.now()
        start = now - timezone.timedelta(days=7)
        return self._qs(obj).filter(created_at__gte=start).count()

    # ---------- Profile & files ----------
    def get_profile_links_presence(self, obj):
        qs = self._qs(obj)
        return {
            "has_linkedin": qs.filter(~Q(linkedin_profile=""), linkedin_profile__isnull=False).count(),
            "has_github": qs.filter(~Q(github_profile=""), github_profile__isnull=False).count(),
            "has_portfolio": qs.filter(~Q(portfolio_website=""), portfolio_website__isnull=False).count(),
        }

    def get_resume_format_distribution(self, obj):
        """
        Counts by file extension of resume_or_cv: pdf/doc/docx.
        """
        qs = (
            self._qs(obj)
            .exclude(Q(resume_or_cv__isnull=True) | Q(resume_or_cv=""))
            .annotate(
                ext=Case(
                    When(resume_or_cv__iendswith=".pdf", then=Value("pdf")),
                    When(resume_or_cv__iendswith=".docx", then=Value("docx")),
                    When(resume_or_cv__iendswith=".doc", then=Value("doc")),
                    default=Value("other"),
                    output_field=CharField(),
                )
            )
            .values("ext")
            .annotate(count=Count("id"))
            .order_by("-count", "ext")
        )
        return {r["ext"]: r["count"] for r in qs}


class SubmittedOnlyListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        if hasattr(data, "filter"):
            data = data.filter(is_draft=False)
        return super().to_representation(data)
    
class JobResponseCardsSerializer(serializers.ModelSerializer):
    full_name=serializers.SerializerMethodField()
    gender_label = serializers.CharField(source="get_gender_display", read_only=True)
    education_label = serializers.CharField(source="get_highest_achieved_education_display", read_only=True)
    status_label = serializers.CharField(source="get_application_status_display", read_only=True)
    age_years = serializers.SerializerMethodField()
    email_domain = serializers.SerializerMethodField()
    
    # ---- Lightweight analytics for the card ----
    experience_bucket = serializers.SerializerMethodField()            # "0", "1-2", "3-5", "6-10", "11+"
    salary_summary = serializers.SerializerMethodField()               # {current, expected, delta, delta_pct}
    profile_links = serializers.SerializerMethodField()                # {has_linkedin, has_github, has_portfolio}
    resume_meta = serializers.SerializerMethodField()                  # {name, ext, url}
    cover_letter_meta = serializers.SerializerMethodField()            # {name, ext, url} or None
    submitted_days_ago = serializers.SerializerMethodField()
    
    class Meta:
        model = JobDefaultQuestionAnswer
        list_serializer_class = SubmittedOnlyListSerializer
        
        fields=[
            "id", "job_posting", "created_at", "submitted_at",
            
            # applicant identity/contact
            "first_name", "last_name", "full_name",
            "email", "email_domain",
            "phone", "alternative_phone",
            "current_location",
            "date_of_birth", "age_years",
            "gender", "gender_label",
            
            # education/experience
            "highest_achieved_education", "education_label",
            "highest_achieved_education_institution",
            "years_of_experience", "experience_bucket",
            
            # compensation
            "current_salary", "expected_salary", "salary_summary",
            # links/files
            "linkedin_profile", "github_profile", "portfolio_website", "profile_links",
            "resume_or_cv", "resume_meta",
            "cover_letter", "cover_letter_meta",

            # status/notes (submitted only via list serializer)
            "application_status", "status_label", "hr_notes",
            "submitted_days_ago",
        ]
        read_only_fields = fields  # cards are read-only views

    def get_full_name(self, obj):
        return f"{(obj.first_name or '').strip()} {(obj.last_name or '').strip()}".strip()

    def get_age_years(self, obj):
        if not obj.date_of_birth:
            return None
        today = date.today()
        return today.year - obj.date_of_birth.year - (
            (today.month, today.day) < (obj.date_of_birth.month, obj.date_of_birth.day)
        )
    
    def get_email_domain(self, obj):
        try:
            return obj.email.split("@", 1)[1].lower()
        except Exception:
            return None
    
    def get_experience_bucket(self, obj):
        y = obj.years_of_experience or 0
        if y == 0:
            return "0"
        if 1 <= y <= 2:
            return "1-2"
        if 3 <= y <= 5:
            return "3-5"
        if 6 <= y <= 10:
            return "6-10"
        if 11<= y <= 15:
            return "11-15"
        return "15+"
    
    def get_salary_summary(self, obj):
        cur = obj.current_salary
        exp = obj.expected_salary
        if cur is None and exp is None:
            return None
        delta = (exp - cur) if (cur is not None and exp is not None) else None
        delta_pct = (float(delta) / float(cur) * 100.0) if (delta is not None and cur and float(cur) != 0.0) else None
        return {
            "current": cur,
            "expected": exp,
            "delta": delta,
            "delta_pct": round(delta_pct, 2) if delta_pct is not None else None,
        }
        
    def get_profile_links(self, obj):
        return {
            "has_linkedin": bool(obj.linkedin_profile),
            "has_github": bool(obj.github_profile),
            "has_portfolio": bool(obj.portfolio_website),
        }
    
    def _file_meta(self, filefield):
        if not filefield:
            return None
        try:
            name = Path(filefield.name).name
            ext = Path(filefield.name).suffix.lower().lstrip(".") or None
            url = None
            request = self.context.get("request")
            if hasattr(filefield, "url"):
                url = filefield.url
                if request is not None:
                    url = request.build_absolute_uri(url)
            return {"name": name, "ext": ext, "url": url}
        except Exception:
            return None
    
    def get_resume_meta(self, obj):
        return self._file_meta(obj.resume_or_cv)

    def get_cover_letter_meta(self, obj):
        return self._file_meta(obj.cover_letter)
    
    def get_profile_completeness(self, obj):
        """
        Simple % based on presence of optional-but-useful fields on a card.
        Adjust the fields as your UI needs.
        """
        checks = {
            "current_location": bool(obj.current_location),
            "highest_achieved_education_institution": bool(obj.highest_achieved_education_institution),
            "linkedin_profile": bool(obj.linkedin_profile),
            "github_profile": bool(obj.github_profile),
            "portfolio_website": bool(obj.portfolio_website),
            "alternative_phone": bool(obj.alternative_phone),
            "resume_or_cv": bool(obj.resume_or_cv),
            # cover_letter optional; include if you want it to affect completeness:
            "cover_letter": bool(obj.cover_letter),
        }
        total = len(checks)
        have = sum(1 for v in checks.values() if v)
        percent = int(round((have / total) * 100)) if total else 0
        missing = [k for k, v in checks.items() if not v]
        return {"percent": percent, "missing": missing}

    def get_submitted_days_ago(self, obj):
        if not obj.submitted_at:
            return None
        return (timezone.now().date() - obj.submitted_at.date()).days

class JobApplicationDetailWithQuestionnairesSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    gender_label = serializers.CharField(source="get_gender_display", read_only=True)
    education_label = serializers.CharField(source="get_highest_achieved_education_display", read_only=True)
    
    questionnaires = serializers.SerializerMethodField()
    class Meta:
        model = JobDefaultQuestionAnswer
        list_serializer_class = SubmittedOnlyListSerializer
        read_only_fields = (
            "id", "job_posting", "created_at", "submitted_at",
            "first_name", "last_name", "full_name",
            "email", "phone", "alternative_phone", "current_location",
            "date_of_birth", "gender", "gender_label",
            "highest_achieved_education", "education_label",
            "highest_achieved_education_institution",
            "years_of_experience",
            "current_salary", "expected_salary",
            "linkedin_profile", "github_profile", "portfolio_website",
            "resume_or_cv", "cover_letter",
            "application_status", "hr_notes",
        )
        fields = read_only_fields + ("questionnaires",)
    
    def get_full_name(self, obj):
        return f"{(obj.first_name or '').strip()} {(obj.last_name or '').strip()}".strip()

    def _abs_url(self, request, filefield):
        try:
            url = filefield.url
            return request.build_absolute_uri(url) if request is not None else url
        except Exception:
            return None

    def _file_meta(self, request, ff):
        if not ff:
            return None
        name = Path(ff.name).name
        return {"name": name, "ext": Path(name).suffix.lower().lstrip(".") or None, "url": self._abs_url(request, ff)}
    
    def _normalize_answer(self, request, resp: QuestionResponse):
        q = resp.question
        qt = q.question_type

        # TEXT-like
        if qt in {"SHORT_TEXT", "LONG_TEXT", "EMAIL", "URL", "PHONE"}:
            return resp.text_response or resp.other_text or None

        # NUMBER
        if qt == "NUMBER":
            return resp.number_response

        # SCALE
        if qt == "LINEAR_SCALE":
            return resp.scale_value

        # DATE/TIME
        if qt == "DATE":
            return resp.date_response
        if qt == "TIME":
            return resp.time_response

        # CHOICES
        if qt in {"MULTIPLE_CHOICE", "DROPDOWN"}:
            # single choice + optional other
            opts = list(resp.selected_options.all().values("id", "option_text", "order"))
            if resp.other_text:
                return {"selected": opts[:1] if opts else [], "other": resp.other_text}
            return opts[:1] if opts else []

        if qt == "CHECKBOXES":
            opts = list(resp.selected_options.all().values("id", "option_text", "order"))
            if resp.other_text:
                return {"selected": opts, "other": resp.other_text}
            return opts

        # GRIDS
        if qt in {"MULTIPLE_CHOICE_GRID", "CHECKBOX_GRID"}:
            return resp.grid_response  # already structured

        # FILE UPLOAD
        if qt == "FILE_UPLOAD":
            files = []
            for f in resp.uploaded_files.all():
                files.append(self._file_meta(request, f.file))
            return files

        # fallback
        return None

    def get_questionnaires(self, obj):
        """
        For this application (email + job), list each questionnaire with the
        latest submission by this applicant and all question responses.
        """
        request = self.context.get("request")

        # All questionnaires for this job (order by created_at asc to be natural)
        questionnaires = (
            JobSpecificQuestionnaireSections.objects
            .filter(job_posting=obj.job_posting)
            .order_by("created_at")
            .prefetch_related(
                Prefetch(
                    "questions",
                    queryset=Question.objects.all().order_by("order").prefetch_related("options"),
                )
            )
        )

        # All submissions by this applicant for these questionnaires
        subs = (
            JobSpecificQuestionnaireResponse.objects
            .filter(questionnaire__in=questionnaires, respondent_email=obj.email)
            .select_related("questionnaire")
            .prefetch_related(
                Prefetch(
                    "questionresponse_set",
                    queryset=(
                        QuestionResponse.objects
                        .select_related("question")
                        .prefetch_related("selected_options", "uploaded_files")
                        .order_by("question__order", "answered_at")
                    ),
                )
            )
            .order_by("-submitted_at", "-last_updated_at")
        )

        # Keep the latest submission per questionnaire
        latest_by_qnr = {}
        for s in subs:
            qid = s.questionnaire_id
            if qid not in latest_by_qnr:
                latest_by_qnr[qid] = s  # first hit is latest due to ordering

        out = []
        for qnr in questionnaires:
            sub = latest_by_qnr.get(qnr.id)
            if not sub:
                # Skip questionnaires with no submission by this applicant
                continue

            # Build responses list
            resp_items = []
            for r in sub.questionresponse_set.all():
                q = r.question
                item = {
                    "question": {
                        "id": str(q.id),
                        "order": q.order,
                        "text": q.question_text,
                        "type": q.question_type,
                        "is_required": q.is_required,
                        "help_text": q.help_text,
                        "scale": {"min": q.scale_min, "max": q.scale_max,
                                "min_label": q.scale_min_label, "max_label": q.scale_max_label}
                        if q.question_type == "LINEAR_SCALE" else None,
                        "options": list(q.options.all().values("id", "option_text", "order"))
                        if q.question_type in {"MULTIPLE_CHOICE", "CHECKBOXES", "DROPDOWN",
                                            "MULTIPLE_CHOICE_GRID", "CHECKBOX_GRID"} else None,
                        "allowed_file_types": q.allowed_file_types if q.question_type == "FILE_UPLOAD" else None,
                        "max_file_size_mb": q.max_file_size_mb if q.question_type == "FILE_UPLOAD" else None,
                        "grid_rows": q.grid_rows if q.question_type in {"MULTIPLE_CHOICE_GRID", "CHECKBOX_GRID"} else None,
                    },
                    "answer": self._normalize_answer(request, r),
                    "answered_at": r.answered_at,
                }
                # include raw fields sparsely (useful for auditing)
                raw = {}
                if r.text_response: raw["text_response"] = r.text_response
                if r.number_response is not None: raw["number_response"] = r.number_response
                if r.scale_value is not None: raw["scale_value"] = r.scale_value
                if r.date_response is not None: raw["date_response"] = r.date_response
                if r.time_response is not None: raw["time_response"] = r.time_response
                if r.other_text: raw["other_text"] = r.other_text
                if raw:
                    item["raw"] = raw

                resp_items.append(item)

            out.append({
                "questionnaire": {
                    "id": str(qnr.id),
                    "title": qnr.title,
                    "description": qnr.description,
                    "status": qnr.status,
                    "total_questions": qnr.total_questions,
                },
                "submission": {
                    "id": str(sub.id),
                    "respondent_email": sub.respondent_email,
                    "submitted_at": sub.submitted_at,
                    "last_updated_at": sub.last_updated_at,
                },
                "responses": resp_items,
            })

        return out