from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from . models import *

@admin.register(DocumentCategory)
class DocumentCategoryAdmin(admin.ModelAdmin):
    list_display=[
        'id','document_category_name','created_at','updated_at'
    ]

@admin.register(DocumentType)
class DocumentTypeAdmin(admin.ModelAdmin):
    list_display=[
        'id','document_category','document_type_name','document_type_description'
    ]

@admin.register(DocumentRequest)
class DocumentRequestAdmin(admin.ModelAdmin):
    list_display=[
        'id','requester','assigned_to','priority','submission_deadline'
    ]

@admin.register(DocumentRecieved)
class DocumentRecievedAdmin(admin.ModelAdmin):
    list_display=[
        'id','document_request','uploaded_by','status','document_upload_date',
        'approved_at','approved_by'
    ]

@admin.register(DocumentFile)
class DocumentFileAdmin(admin.ModelAdmin):
    list_display=[
        'id','uploaded_by','upload_date'
    ]

@admin.register(DocumentTag)
class DocumentTagAdmin(admin.ModelAdmin):
    list_display=[
        'id','tagged_by','created_at'
    ]
    
class NoticeTemplateAdmin(NoticeTemplate):
    list_display = [
        'id','company__name','template_name','template_purpose'
    ]
    list_filter = ('company','template_purpose')
    search_fields = ('template_name','template_purpose')

class NoticeAttachmentInline(admin.TabularInline):
    """Inline admin for notice attachments"""
    model = NoticeAttachment
    extra = 0
    readonly_fields = ('uploaded_at', 'file_size', 'original_filename')
    
    def get_readonly_fields(self, request, obj=None):
        if obj and obj.status == 'PUBLISHED':
            return self.readonly_fields + ('file',)
        return self.readonly_fields

class NoticeRecipientInline(admin.TabularInline):
    """Inline admin for notice recipients"""
    model = NoticeRecipient
    extra = 0
    readonly_fields = ('created_at', 'updated_at', 'created_by', 'updated_by')
    fields = (
        'recipient_type', 'created_by', 'created_at', 'updated_by', 'updated_at'
    )
    
    def get_readonly_fields(self, request, obj=None):
        if obj and obj.status == 'PUBLISHED':
            return self.readonly_fields + ('recipient_type',)
        return self.readonly_fields
    
    def save_model(self, request, obj, form, change):
        if not change:  # Creating new
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

class NoticeReadStatusInline(admin.TabularInline):
    """Inline admin for notice read statuses"""
    model = NoticeReadStatus
    extra = 0
    readonly_fields = ('user', 'is_read', 'read_at', 'created_at')
    
    def has_add_permission(self, request, obj=None):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(Notice)
class NoticeAdmin(admin.ModelAdmin):
    """Admin configuration for Notice model"""
    list_display = [
        'id','reference_number', 'title_short', 'company', 'department', 'status',
        'created_by', 'created_at', 'published_at', 'recipient_count',
        'read_count', 'attachment_count'
    ]
    
    list_filter = [
        'status', 'company', 'department', 'created_at', 'published_at'
    ]
    
    search_fields = [
        'reference_number', 'title', 'content', 'company__name',
        'department__name', 'created_by__username'
    ]
    
    readonly_fields = [
        'id', 'reference_number', 'serial_number', 'created_at', 'updated_at',
        'published_at', 'recipient_count', 'read_count', 'attachment_count'
    ]
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'department', 'title', 'content')
        }),
        ('Status & Reference', {
            'fields': ('status', 'reference_number', 'serial_number')
        }),
        ('Metadata', {
            'fields': (
                'id', 'created_by', 'created_at', 'updated_at',
                'published_by', 'published_at'
            ),
            'classes': ('collapse',)
        }),
        ('Statistics', {
            'fields': ('recipient_count', 'read_count', 'attachment_count'),
            'classes': ('collapse',)
        }),
    )
    
    inlines = [NoticeRecipientInline, NoticeAttachmentInline, NoticeReadStatusInline]
    
    ordering = ['-created_at']
    list_per_page = 25
    
    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        queryset = queryset.select_related(
            'company', 'department', 'created_by', 'published_by'
        ).prefetch_related(
            'attachments', 'recipients', 'read_statuses'
        )
        return queryset
    
    def get_readonly_fields(self, request, obj=None):
        readonly = list(self.readonly_fields)
        
        if obj and obj.status == 'PUBLISHED':
            readonly.extend(['company', 'department', 'title', 'content'])
        
        if obj:
            readonly.extend(['created_by'])
        
        return readonly
    
    def save_model(self, request, obj, form, change):
        if not change:  # Creating new notice
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
    
    def title_short(self, obj):
        """Truncated title for list display"""
        if len(obj.title) > 50:
            return obj.title[:50] + '...'
        return obj.title
    title_short.short_description = 'Title'
    
    def recipient_count(self, obj):
        """Get number of recipients"""
        return obj.recipients.count()
    recipient_count.short_description = 'Recipients'
    
    def read_count(self, obj):
        total = obj.read_statuses.count()
        read  = obj.read_statuses.filter(is_read=True).count()
        pct   = (read / total * 100) if total else 0

        # pick your color
        if   pct > 50:   color = 'green'
        elif pct > 25:   color = 'orange'
        else:            color = 'red'

        # format *before* passing into format_html
        pct_str = f'{pct:.1f}%'

        return format_html(
            '<span style="color: {};">{}/{} ({})</span>',
            color,
            read,
            total,
            pct_str
        )
    read_count.short_description = 'Read Status'
    
    def attachment_count(self, obj):
        """Get number of attachments"""
        count = obj.attachments.count()
        if count > 0:
            return format_html(
                '<span style="color: blue;">📎 {}</span>',
                count
            )
        return '-'
    attachment_count.short_description = 'Attachments'
    
    def actions(self, obj):
        """Custom action buttons"""
        actions = []
        
        if obj.status == 'DRAFT':
            actions.append(
                format_html(
                    '<a class="button" href="{}">Publish</a>',
                    reverse('admin:notice_notice_publish', args=[obj.pk])
                )
            )
        
        actions.append(
            format_html(
                '<a class="button" href="{}">Download PDF</a>',
                reverse('admin:notice_notice_download', args=[obj.pk])
            )
        )
        
        actions.append(
            format_html(
                '<a class="button" href="{}">View Recipients</a>',
                reverse('admin:notice_noticerecipient_changelist') + f'?notice__id__exact={obj.pk}'
            )
        )
        
        return format_html(' '.join(actions))
    actions.short_description = 'Actions'
    
    #TODO: Uncomment if custom URLs for publishing and downloading are implemented
    # def get_urls(self):
    #     from django.urls import path
    #     urls = super().get_urls()
    #     custom_urls = [
    #         path(
    #             '<uuid:notice_id>/publish/',
    #             self.admin_site.admin_view(self.publish_notice),
    #             name='notice_notice_publish'
    #         ),
    #         path(
    #             '<uuid:notice_id>/download/',
    #             self.admin_site.admin_view(self.download_notice),
    #             name='notice_notice_download'
    #         ),
    #     ]
    #     return custom_urls + urls
    
    def publish_notice(self, request, notice_id):
        """Custom action to publish notice"""
        from django.shortcuts import redirect
        from django.contrib import messages
        
        try:
            notice = Notice.objects.get(id=notice_id)
            if notice.status == 'DRAFT':
                notice._just_published = True
                notice.publish(request.user)
                
                # Create read statuses
                users = notice.get_all_recipient_users()
                read_statuses = []
                for user in users:
                    read_status, created = NoticeReadStatus.objects.get_or_create(
                        notice=notice, user=user
                    )
                    if created:
                        read_statuses.append(read_status)
                
                messages.success(
                    request, 
                    f'Notice "{notice.title}" published successfully. '
                    f'Notified {len(read_statuses)} users.'
                )
            else:
                messages.warning(request, 'Notice is already published.')
        except Notice.DoesNotExist:
            messages.error(request, 'Notice not found.')
        
        return redirect('admin:notice_notice_change', notice_id)
    
    #TODO: Uncomment if PDF download functionality is implemented
    
    # def download_notice(self, request, notice_id):
    #     """Custom action to download notice as PDF"""
    #     from .pdf_utils import NoticeDocumentGenerator
        
    #     try:
    #         notice = Notice.objects.get(id=notice_id)
    #         generator = NoticeDocumentGenerator()
    #         return generator.generate_pdf(notice, 'pdf', 'auto')
    #     except Notice.DoesNotExist:
    #         from django.http import Http404
    #         raise Http404("Notice not found")

@admin.register(NoticeRecipient)
class NoticeRecipientAdmin(admin.ModelAdmin):
    """Admin configuration for NoticeRecipient model"""
    list_display = [
        'notice','recipient_type', 'get_recipient_summary',
        'recipient_count', 'created_by', 'created_at'
    ]
    
    list_filter = [
        'recipient_type', 'created_at', 'notice__company', 'notice__department'
    ]
    
    search_fields = [
        'notice__reference_number', 'notice__title', 'created_by__username'
    ]
    
    readonly_fields = ['created_at', 'updated_at', 'recipient_count']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('notice', 'recipient_type')
        }),
        ('Recipients', {
            'fields': ('recipient_company', 'recipient_department', 
                      'recipient_company_location', 'employee')
        }),
        ('Metadata', {
            'fields': ('created_by', 'created_at', 'updated_by', 'updated_at'),
            'classes': ('collapse',)
        }),
        ('Statistics', {
            'fields': ('recipient_count',),
            'classes': ('collapse',)
        }),
    )
    
    filter_horizontal = ['recipient_company', 'recipient_department', 
                        'recipient_company_location', 'employee']
    
    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        queryset = queryset.select_related(
            'notice', 'created_by', 'updated_by'
        ).prefetch_related(
            'recipient_company', 'recipient_department',
            'recipient_company_location', 'employee'
        )
        return queryset
    
    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)
    
    # def notice_title(self, obj):
    #     """Get notice title with link"""
    #     return format_html(
    #         '<a href="{}">{}</a>',
    #         reverse('admin:notice_notice_change', args=[obj.notice.pk]),
    #         obj.notice.title[:50] + '...' if len(obj.notice.title) > 50 else obj.notice.title
    #     )
    # notice_title.short_description = 'Notice'
    
    def get_recipient_summary(self, obj):
        """Get recipient summary"""
        summary_parts = []
        
        if obj.recipient_type == 'COMPANY':
            companies = obj.recipient_company.all()
            if companies:
                summary_parts.append(f"{companies.count()} Companies")
        
        elif obj.recipient_type == 'DEPARTMENT':
            departments = obj.recipient_department.all()
            if departments:
                summary_parts.append(f"{departments.count()} Departments")
        
        elif obj.recipient_type == 'LOCATION':
            locations = obj.recipient_company_location.all()
            if locations:
                summary_parts.append(f"{locations.count()} Locations")
        
        elif obj.recipient_type == 'SELECTIVE':
            employees = obj.employee.all()
            if employees:
                summary_parts.append(f"{employees.count()} Users")
        
        return ", ".join(summary_parts) if summary_parts else "No recipients"
    get_recipient_summary.short_description = 'Recipients'
    
    def recipient_count(self, obj):
        """Get actual recipient count"""
        return obj.get_recipient_count()
    recipient_count.short_description = 'User Count'

@admin.register(NoticeAttachment)
class NoticeAttachmentAdmin(admin.ModelAdmin):
    """Admin configuration for NoticeAttachment model"""
    list_display = [
        'id','notice','original_filename', 'file_size_display',
        'uploaded_by', 'uploaded_at'
    ]
    
    list_filter = [
        'uploaded_at', 'notice__company', 'notice__department'
    ]
    
    search_fields = [
        'notice__reference_number', 'notice__title',
        'original_filename', 'uploaded_by__username'
    ]
    
    readonly_fields = [
        'original_filename', 'file_size', 'uploaded_at'
    ]
    
    # def notice_title(self, obj):
    #     """Get notice title with link"""
    #     return format_html(
    #         '<a href="{}">{}</a>',
    #         reverse('admin:notice_notice_change', args=[obj.notice.pk]),
    #         obj.notice.title[:50] + '...' if len(obj.notice.title) > 50 else obj.notice.title
    #     )
    # notice_title.short_description = 'Notice'
    
    def file_size_display(self, obj):
        """Display file size in human readable format"""
        if obj.file_size:
            size = obj.file_size
            if size < 1024:
                return f"{size} B"
            elif size < 1024 * 1024:
                return f"{size / 1024:.1f} KB"
            else:
                return f"{size / (1024 * 1024):.1f} MB"
        return '-'
    file_size_display.short_description = 'File Size'
    
    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        queryset = queryset.select_related(
            'notice', 'uploaded_by'
        )
        return queryset

@admin.register(NoticeReadStatus)
class NoticeReadStatusAdmin(admin.ModelAdmin):
    """Admin configuration for NoticeReadStatus model"""
    list_display = [
        'user_display', 'is_read', 'read_at', 'created_at'
    ]
    
    list_filter = [
        'is_read', 'read_at', 'created_at',
        'notice__company', 'notice__department'
    ]
    
    search_fields = [
        'notice__reference_number', 'notice__title',
        'user__username', 'user__first_name', 'user__last_name'
    ]
    
    readonly_fields = ['created_at', 'updated_at']
    
    # def notice_title(self, obj):
    #     """Get notice title with link"""
    #     return format_html(
    #         '<a href="{}">{}</a>',
    #         reverse('admin:notice_notice_change', args=[obj.notice.pk]),
    #         obj.notice.title[:50] + '...' if len(obj.notice.title) > 50 else obj.notice.title
    #     )
    # notice_title.short_description = 'Notice'
    
    def user_display(self, obj):
        """Display user information"""
        if obj.user:
            if obj.user.employee_profile is not None:
                return f"{obj.user.employee_profile.employee_full_name()}" if {obj.user.employee_profile.employee_first_name} or {obj.user.employee_profile.employee_last_name} else ({obj.user.username})
            return obj.user.username
        return None
    user_display.short_description = 'User'
    
    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        queryset = queryset.select_related(
            'notice', 'user'
        )
        return queryset
    
    def has_add_permission(self, request):
        return False  # Read statuses are created automatically

@admin.register(NoticeStatistics)
class NoticeStatisticsAdmin(admin.ModelAdmin):
    """Admin configuration for NoticeStatistics model"""
    list_display = [
        'notice_title', 'total_recipients', 'total_read', 'total_unread',
        'read_percentage', 'last_updated'
    ]
    
    list_filter = [
        'last_updated', 'notice__company', 'notice__department'
    ]
    
    search_fields = [
        'notice__reference_number', 'notice__title'
    ]
    
    readonly_fields = [
        'notice', 'total_recipients', 'total_read', 'total_unread',
        'read_percentage', 'company_count', 'department_count',
        'location_count', 'individual_user_count', 'last_updated'
    ]
    
    fieldsets = (
        ('Notice Information', {
            'fields': ('notice',)
        }),
        ('Read Statistics', {
            'fields': ('total_recipients', 'total_read', 'total_unread', 'read_percentage')
        }),
        ('Recipient Statistics', {
            'fields': ('company_count', 'department_count', 'location_count', 'individual_user_count')
        }),
        ('Metadata', {
            'fields': ('last_updated',)
        }),
    )
    
    def notice_title(self, obj):
        """Get notice title with link"""
        return format_html(
            '<a href="{}">{}</a>',
            reverse('admin:notice_notice_change', args=[obj.notice.pk]),
            obj.notice.title[:50] + '...' if len(obj.notice.title) > 50 else obj.notice.title
        )
    notice_title.short_description = 'Notice'
    
    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        queryset = queryset.select_related('notice')
        return queryset
    
    def has_add_permission(self, request):
        return False  # Statistics are created automatically
    
    def has_delete_permission(self, request, obj=None):
        return False  # Don't allow manual deletion

# Custom admin actions
def publish_selected_notices(modeladmin, request, queryset):
    """Bulk action to publish selected notices"""
    published_count = 0
    total_users_notified = 0
    
    for notice in queryset.filter(status='DRAFT'):
        notice._just_published = True
        notice.publish(request.user)
        
        # Create read statuses
        users = notice.get_all_recipient_users()
        read_statuses = []
        for user in users:
            read_status, created = NoticeReadStatus.objects.get_or_create(
                notice=notice, user=user
            )
            if created:
                read_statuses.append(read_status)
        
        published_count += 1
        total_users_notified += len(read_statuses)
    
    if published_count:
        modeladmin.message_user(
            request,
            f'Successfully published {published_count} notice(s). '
            f'Notified {total_users_notified} users.'
        )
    else:
        modeladmin.message_user(
            request,
            'No draft notices found to publish.',
            level='warning'
        )

publish_selected_notices.short_description = "Publish selected notices"

def mark_as_read_bulk(modeladmin, request, queryset):
    """Bulk action to mark read statuses as read"""
    updated_count = queryset.filter(is_read=False).update(
        is_read=True,
        read_at=timezone.now()
    )
    
    modeladmin.message_user(
        request,
        f'Marked {updated_count} notice(s) as read.'
    )

mark_as_read_bulk.short_description = "Mark selected as read"

def update_statistics_bulk(modeladmin, request, queryset):
    """Bulk action to update notice statistics"""
    updated_count = 0
    
    for statistics in queryset:
        statistics.update_statistics()
        updated_count += 1
    
    modeladmin.message_user(
        request,
        f'Updated statistics for {updated_count} notice(s).'
    )

update_statistics_bulk.short_description = "Update statistics"

# Add custom actions to admin classes
NoticeAdmin.actions = [publish_selected_notices]
NoticeReadStatusAdmin.actions = [mark_as_read_bulk]
NoticeStatisticsAdmin.actions = [update_statistics_bulk]

# Register admin site customizations
admin.site.site_header = "Notice Management System"
admin.site.site_title = "Notice Admin"
admin.site.index_title = "Welcome to Notice Management"




@admin.register(EmployeeDocumentType)
class EmployeeDocumentTypeAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "slug", "description", "category", "is_active", "created_at")
    list_filter = ("category", "is_active", "created_at")
    search_fields = ("name", "slug", "category")
    ordering = ("category", "name")
    readonly_fields = ("slug", "created_at", "updated_at")
    
    fieldsets = (
        (None, {
            'fields': ('name', 'slug', 'description', 'category', 'is_active')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(DocumentTemplate)
class DocumentTemplateAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "document_type", "is_default", "is_active", "created_at")
    list_filter = ("document_type", "is_default", "is_active", "created_at")
    search_fields = ("name", "document_type__name")
    ordering = ("-created_at",)
    readonly_fields = ("created_at", "updated_at")
    
    fieldsets = (
        (None, {
            'fields': ('document_type', 'name', 'is_default', 'is_active')
        }),
        ('Template Content', {
            'fields': ('template_content',),
            'classes': ('wide',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(DocumentGeneration)
class DocumentGenerationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "document_number",
        "employee",
        "get_employee_name",
        "template",
        "employee_type",
        "status",
        "generated_by",
        "created_at",
        "generated_at",
    )
    list_filter = ("status", "employee_type", "template__document_type", "created_at", "generated_at")
    search_fields = (
        "document_number",
        "employee__employee_id",
        "employee__employee_first_name",
        "employee__employee_last_name",
        "template__name",
    )
    ordering = ("-created_at",)
    readonly_fields = ("document_number", "generated_at", "created_at")
    
    fieldsets = (
        (None, {
            'fields': ('employee', 'template', 'employee_type', 'status')
        }),
        ('Document Details', {
            'fields': ('document_number', 'notes'),
        }),
        ('Generated Content', {
            'fields': ('generated_content',),
            'classes': ('collapse',)
        }),
        ('Tracking', {
            'fields': ('generated_by', 'created_at', 'generated_at'),
            'classes': ('collapse',)
        }),
    )

    def get_queryset(self, request):
        """Optimize queryset with select_related for performance"""
        qs = super().get_queryset(request)
        return qs.select_related("employee", "template", "template__document_type", "generated_by")
    
    def get_employee_name(self, obj):
        """Display employee full name"""
        return obj.employee.employee_full_name()
    get_employee_name.short_description = 'Employee Name'
    

    
    actions = ['mark_as_draft']
    
    def mark_as_draft(self, request, queryset):
        """Admin action to mark selected documents as draft"""
        updated = queryset.filter(status='generated').update(status='draft')
        self.message_user(request, f'{updated} documents marked as draft.')
    mark_as_draft.short_description = "Mark selected documents as draft"


@admin.register(EmployeeDocumentTag)
class EmployeeDocumentTagAdmin(admin.ModelAdmin):
    list_display=("id","document_generation","generated_for")