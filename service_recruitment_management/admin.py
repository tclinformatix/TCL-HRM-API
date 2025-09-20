from django.contrib import admin
from .models import (
    JobPosting,
    JobDefaultQuestionAnswer,
    JobSpecificQuestionnaireSections, 
    Question, 
    QuestionOption, 
    JobSpecificQuestionnaireResponse,
    FileUploadAnswers,
    QuestionResponse
)


class QuestionOptionInline(admin.TabularInline):
    model = QuestionOption
    extra = 3
    fields = ('option_text', 'order')
    ordering = ('order',)


@admin.register(JobPosting)
class JobPostingAdmin(admin.ModelAdmin):
    list_display = ('title', 'company', 'department', 'job_type', 'job_site','is_published','status','application_start_date', 'application_end_date')
    list_filter = ('job_type', 'job_site', 'company', 'department','is_published','status' ,'application_start_date')
    search_fields = ('title', 'description', 'company__name', 'department__name')
    date_hierarchy = 'application_start_date'
    readonly_fields=('id','created_by','created_at','last_updated_by','updated_at')
    ordering = ('-id',)
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('title', 'description','cover_image')
        }),
        ('Company Details', {
            'fields': ('company', 'department', 'office_location')
        }),
        ('Job Settings', {
            'fields': ('job_type', 'job_site')
        }),
        ('Job Status',{
           'fields':('is_published','status') 
        }),
        ('Application Period', {
            'fields': ('application_start_date', 'application_end_date')
        }),
        ('Job Operations',{
            'fields':('created_by','created_at','last_updated_by','updated_at')
        })
    )

@admin.register(JobDefaultQuestionAnswer)
class JobDefaultQuestionAnswerAdmin(admin.ModelAdmin):
    list_display=('id','job_posting', 'email','application_status','is_draft','submitted_at')
    list_filter = ('job_posting__company', 'application_status', 'is_draft', 'submitted_at')
    search_fields = ('job_posting__title', 'email', 'id')
    ordering = ('-submitted_at',)
    readonly_fields = ('submitted_at','created_at')
    
class QuestionInline(admin.StackedInline):
    model = Question
    extra = 1
    fields = (
        'question_text', 'question_type', 'order', 'is_required', 'help_text',
        'min_length', 'max_length', 'min_value', 'max_value',
        'scale_min', 'scale_max', 'scale_min_label', 'scale_max_label',
        'max_file_size_mb', 'allowed_file_types', 'grid_rows',
        'shuffle_options', 'other_option'
    )
    ordering = ('order',)


@admin.register(JobSpecificQuestionnaireSections)
class JobSpecificQuestionnaireSectionsAdmin(admin.ModelAdmin):
    list_display = ('title', 'job_posting', 'status', 'total_questions', 'total_submissions', 'created_by', 'created_at')
    list_filter = ('status', 'job_posting__company', 'job_posting__job_type', 'created_at')
    search_fields = ('title', 'description', 'job_posting__title', 'job_posting__company__name')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('title', 'description', 'job_posting')
        }),
        ('Settings', {
            'fields': ('status', 'allow_multiple_submissions', 'show_progress_bar')
        }),
        ('Creator Information', {
            'fields': ('created_by',),
            'classes': ('collapse',)
        }),
    )
    
    inlines = [QuestionInline]
    
    def save_model(self, request, obj, form, change):
        if not change:  # If creating new object
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ('question_text_short', 'questionnaire', 'question_type', 'order', 'is_required', 'created_at')
    list_filter = ('question_type', 'is_required', 'questionnaire__job_posting__company', 'created_at')
    search_fields = ('question_text', 'questionnaire__title', 'questionnaire__job_posting__title')
    ordering = ('questionnaire', 'order')
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('questionnaire', 'question_text', 'question_type', 'order', 'is_required', 'help_text')
        }),
        ('Text Validation', {
            'fields': ('min_length', 'max_length'),
            'classes': ('collapse',)
        }),
        ('Number Validation', {
            'fields': ('min_value', 'max_value'),
            'classes': ('collapse',)
        }),
        ('Scale Settings', {
            'fields': ('scale_min', 'scale_max', 'scale_min_label', 'scale_max_label'),
            'classes': ('collapse',)
        }),
        ('File Upload Settings', {
            'fields': ('max_file_size_mb', 'allowed_file_types'),
            'classes': ('collapse',)
        }),
        ('Grid Settings', {
            'fields': ('grid_rows',),
            'classes': ('collapse',)
        }),
        ('Other Settings', {
            'fields': ('shuffle_options', 'other_option'),
            'classes': ('collapse',)
        }),
    )
    
    inlines = [QuestionOptionInline]
    
    def question_text_short(self, obj):
        return obj.question_text[:75] + "..." if len(obj.question_text) > 75 else obj.question_text
    question_text_short.short_description = 'Question Text'


@admin.register(QuestionOption)
class QuestionOptionAdmin(admin.ModelAdmin):
    list_display = ('option_text', 'question_short', 'order')
    list_filter = ('question__question_type', 'question__questionnaire__job_posting__company')
    search_fields = ('option_text', 'question__question_text', 'question__questionnaire__title')
    ordering = ('question', 'order')
    
    def question_short(self, obj):
        return obj.question.question_text[:50] + "..." if len(obj.question.question_text) > 50 else obj.question.question_text
    question_short.short_description = 'Question'


class QuestionResponseInline(admin.TabularInline):
    model = QuestionResponse
    extra = 0
    readonly_fields = ('question', 'answered_at')
    fields = ('question', 'text_response', 'scale_value', 'number_response', 'date_response', 'time_response', 'other_text', 'answered_at')


@admin.register(JobSpecificQuestionnaireResponse)
class JobSpecificQuestionnaireResponseAdmin(admin.ModelAdmin):
    list_display = ('response_id_short', 'questionnaire', 'respondent_email', 'submitted_at')
    list_filter = ('questionnaire__job_posting__company', 'questionnaire__title', 'submitted_at')
    search_fields = ('respondent_email', 'questionnaire__title', 'questionnaire__job_posting__title')
    date_hierarchy = 'submitted_at'
    ordering = ('-submitted_at',)
    
    fieldsets = (
        ('Response Information', {
            'fields': ('questionnaire', 'respondent_email')
        }),
        ('Metadata', {
            'fields': ('respondent_ip_address', 'respondent_user_agent', 'submitted_at', 'last_updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    readonly_fields = ('submitted_at', 'last_updated_at')
    inlines = [QuestionResponseInline]
    
    def response_id_short(self, obj):
        return str(obj.id)[:8] + "..."
    response_id_short.short_description = 'Response ID'


@admin.register(FileUploadAnswers)
class FileUploadAnswersAdmin(admin.ModelAdmin):
    list_display = ('question_short', 'file_name', 'file_size')
    list_filter = ('question__question_type', 'question__questionnaire__job_posting__company')
    search_fields = ('question__question_text', 'file')
    
    def question_short(self, obj):
        return obj.question.question_text[:50] + "..." if len(obj.question.question_text) > 50 else obj.question.question_text
    question_short.short_description = 'Question'
    
    def file_name(self, obj):
        return obj.file.name.split('/')[-1] if obj.file else 'No file'
    file_name.short_description = 'File Name'
    
    def file_size(self, obj):
        if obj.file:
            try:
                size = obj.file.size
                if size < 1024:
                    return f"{size} bytes"
                elif size < 1024*1024:
                    return f"{size/1024:.1f} KB"
                else:
                    return f"{size/(1024*1024):.1f} MB"
            except:
                return "Unknown"
        return "No file"
    file_size.short_description = 'File Size'


@admin.register(QuestionResponse)
class QuestionResponseAdmin(admin.ModelAdmin):
    list_display = ('question_short', 'response_type', 'response_value_short', 'respondent_email', 'answered_at')
    list_filter = ('question__question_type', 'question__questionnaire__job_posting__company', 'answered_at')
    search_fields = ('question__question_text', 'questionnaire_response__respondent_email', 'text_response')
    date_hierarchy = 'answered_at'
    ordering = ('-answered_at',)
    
    fieldsets = (
        ('Response Information', {
            'fields': ('questionnaire_response', 'question')
        }),
        ('Text Responses', {
            'fields': ('text_response', 'other_text'),
            'classes': ('collapse',)
        }),
        ('Numeric Responses', {
            'fields': ('scale_value', 'number_response'),
            'classes': ('collapse',)
        }),
        ('Date/Time Responses', {
            'fields': ('date_response', 'time_response'),
            'classes': ('collapse',)
        }),
        ('Complex Responses', {
            'fields': ('grid_response',),
            'classes': ('collapse',)
        }),
    )
    
    readonly_fields = ('answered_at',)
    filter_horizontal = ('selected_options', 'uploaded_files')
    
    def question_short(self, obj):
        return obj.question.question_text[:50] + "..." if len(obj.question.question_text) > 50 else obj.question.question_text
    question_short.short_description = 'Question'
    
    def response_type(self, obj):
        return obj.question.get_question_type_display()
    response_type.short_description = 'Type'
    
    def response_value_short(self, obj):
        value = obj.get_display_value()
        if value is None:
            return "No response"
        elif isinstance(value, str):
            return value[:50] + "..." if len(str(value)) > 50 else value
        elif isinstance(value, list):
            return f"{len(value)} items selected"
        elif isinstance(value, dict):
            return f"Grid response ({len(value)} rows)"
        else:
            return str(value)
    response_value_short.short_description = 'Response Value'
    
    def respondent_email(self, obj):
        return obj.questionnaire_response.respondent_email
    respondent_email.short_description = 'Respondent Email'