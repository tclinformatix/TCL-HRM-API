from core_hr.models import DocumentCategory,DocumentType,DocumentRecieved,DocumentRequest,DocumentFile,DocumentTag
from rest_framework import serializers
from django.utils.translation import gettext_lazy as _
from django.contrib.auth import get_user_model

from .models import *
from employee.models import EmployeeBasicInformation, EmployeeContactInformation
from authentication.models import HRMUser
from utils.services.email.automated_email_service import AutomatedEmailService
from core_hr.models import EmployeeDocumentType, DocumentTemplate,DocumentGeneration,EmployeeDocumentTag
from django.utils.text import slugify    
from service_payroll.models import AllowanceType,EmployeeAllowance
from decimal import Decimal


User = get_user_model()


class DocumentCategorySerializer(serializers.ModelSerializer):
    """Serializers for document category serializer"""
    
    class Meta:
        model=DocumentCategory
        fields=['id','document_category_name','document_description','created_at','updated_at']
        read_only_fields=['id','created_at','updated_at']

    def validate_document_name(self,value):
        """name cannot be empty and has to be unique"""
        if not value or not value.strip():
            raise serializers.ValidationError("Document name cannot be empty or contain whitespaces")
        
        instance=self.instance
        if DocumentCategory.objects.filter(
            document_category_name__iexact=value.strip()

        ).exclude(pk=instance.pk if instance else None).exists():
            raise serializers.ValidationError("Document name has to be unique")
        return value.strip()

class DocumentTypeSerializer(serializers.ModelSerializer):
    """Serializers for document type serializer"""

    class Meta:
        model=DocumentType
        fields=['id','document_category','document_type_name','document_type_description','created_at','updated_at']
        read_only_fields=['id','created_at','updated_at']

    def validate_document_type_name(self,value):
        
        if not value or not value.strip():
            raise serializers.ValidationError("Document type name cannot be empty or contain whitespaces")
        
        instance=self.instance
        if DocumentType.objects.filter(
            document_type_name__iexact=value.strip()
        ).exclude(pk=instance.pk if instance else None).exists():
            raise serializers.ValidationError("Document Type name has to be unique")
        return value.strip()





class FlexibleAssignedToField(serializers.Field):
    """Custom field that accepts both single employee ID and list of employee IDs"""
    
    def to_internal_value(self, data):
        if data is None:
            return None
        elif isinstance(data, str):
            return data
        elif isinstance(data, list):
            return data
        else:
            raise serializers.ValidationError("assigned_to must be a string or list of employee IDs")
    
    def to_representation(self, value):
        if hasattr(value, 'employee_id'):
            return value.employee_id
        return value

class DocumentRequestSerializer(serializers.ModelSerializer):
    assigned_to = FlexibleAssignedToField(allow_null=True, required=False)
    
    class Meta:
        model = DocumentRequest
        fields = [
            'id', 'requester', 'document_type', 'document_category',
            'assigned_to', 'request_description', 'purpose',
            'priority', 'submission_deadline', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_assigned_to(self, value):
        """Validate assigned_to field for single or multiple employee IDs"""
        if value is None:
            return None
        
        # Convert single string to list for uniform processing
        if isinstance(value, str):
            employee_ids = [value]
        elif isinstance(value, list):
            employee_ids = value
        else:
            raise serializers.ValidationError("assigned_to must be a string or list of employee IDs")
        
        # Validate all employee IDs exist
        if employee_ids:
            # Assuming you have an Employee model - adjust the model name as needed
            existing_employees = EmployeeBasicInformation.objects.filter(
                employee_id__in=employee_ids
            )
            existing_ids = list(existing_employees.values_list('employee_id', flat=True))
            
            # Check for non-existent employee IDs
            invalid_ids = [emp_id for emp_id in employee_ids if emp_id not in existing_ids]
            if invalid_ids:
                raise serializers.ValidationError(
                    f"The following employee IDs do not exist: {', '.join(invalid_ids)}"
                )
            
            # Store the validated employees and IDs for later use
            self._validated_employees = list(existing_employees)
            self._employee_ids = employee_ids
            
            # Return the first employee for the model's assigned_to field
            # (since the model probably expects a single ForeignKey)
            return existing_employees.first()
        
        return None
    
    def create(self, validated_data):
        """Create document request and store multiple assignment info"""
        # Create the document request
        document_request = super().create(validated_data)
        
        # Attach the validated employees and IDs to the instance
        # so the view can access them
        if hasattr(self, '_validated_employees'):
            document_request._assigned_employees = self._validated_employees
            document_request._assigned_employee_ids = self._employee_ids
        else:
            document_request._assigned_employees = []
            document_request._assigned_employee_ids = []
        
        return document_request
    
    def to_representation(self, instance):
        """Customize the output representation"""
        data = super().to_representation(instance)
        
        # If there are multiple assigned employees, show them all
        if hasattr(instance, '_assigned_employee_ids') and len(instance._assigned_employee_ids) > 1:
            data['assigned_to'] = instance._assigned_employee_ids
            data['assigned_users_count'] = len(instance._assigned_employee_ids)
        elif hasattr(instance, '_assigned_employee_ids') and len(instance._assigned_employee_ids) == 1:
            data['assigned_to'] = instance._assigned_employee_ids[0]
            data['assigned_users_count'] = 1
        elif instance.assigned_to:
            data['assigned_to'] = instance.assigned_to.employee_id
            data['assigned_users_count'] = 1
        else:
            data['assigned_to'] = None
            data['assigned_users_count'] = 0
            
        return data

class DocumentRecievedSerializer(serializers.ModelSerializer):

    class Meta:
        model = DocumentRecieved
        fields = ['id', 'document_request', 'uploaded_by', 'status', 
                 'document_upload_date', 'approved_at', 'approved_by']
        read_only_fields = ['id', 'document_upload_date']

class DocumentFileSerializer(serializers.ModelSerializer):

    class Meta:
        model=DocumentFile
        fields=['id','document_recieved','document_file','uploaded_by',
                'upload_date']
        read_only_fields=['id','uploaded_by']

class DocumentTagSerializer(serializers.ModelSerializer):

    class Meta:
        model=DocumentTag
        fields=['id','document_file','employee_work_info','employee_educational_info',
                'employee_other_documents','tagged_by','notes']
        read_only_fields=['id','created_at']  

class NoticeAttachmentSerializer(serializers.ModelSerializer):
    """Serializer for notice attachments"""
    
    class Meta:
        model = NoticeAttachment
        fields = [
            'id', 'file', 'original_filename', 'file_size',
            'uploaded_by', 'uploaded_at'
        ]
        read_only_fields = ['id', 'file_size', 'uploaded_by', 'uploaded_at']
    
    def validate_file(self, value):
        """Validate file size and type"""
        if value.size > 10 * 1024 * 1024:  # 10MB limit
            raise serializers.ValidationError("File size cannot exceed 10MB")
        return value

class NoticeReadStatusSerializer(serializers.ModelSerializer):
    """Serializer for notice read status"""
    
    user_name = serializers.SerializerMethodField()
    username = serializers.CharField(source='user.username', read_only=True)
    
    class Meta:
        model = NoticeReadStatus
        fields = [
            'id', 'user', 'username', 'user_name', 
            'is_read', 'read_at', 'created_at'
        ]
        read_only_fields = ['id', 'created_at']
    
    def get_user_name(self, obj):
        """Get user full name"""
        if obj.user:
            if obj.user.employee_profile is not None:
                return f"{obj.user.employee_profile.employee_full_name()}" if obj.user.employee_profile.employee_first_name or obj.user.employee_profile.employee_last_name else obj.user.username
            return obj.user.username
class NoticeStatisticsSerializer(serializers.ModelSerializer):
    """Serializer for notice statistics"""
    
    class Meta:
        model = NoticeStatistics
        fields = [
            'total_recipients', 'total_read', 'total_unread', 'read_percentage',
            'company_count', 'department_count', 'location_count', 'individual_user_count',
            'last_updated'
        ]

class CompanyBasicSerializer(serializers.ModelSerializer):
    """Basic company serializer for nested data"""
    
    class Meta:
        model = Company
        fields = ['id', 'name', 'short_name']


class DepartmentBasicSerializer(serializers.ModelSerializer):
    """Basic department serializer for nested data"""
    
    class Meta:
        model = CompanyDepartment
        fields = ['id', 'name']


class LocationBasicSerializer(serializers.ModelSerializer):
    """Basic location serializer for nested data"""
    
    class Meta:
        model = CompanyLocation
        fields = ['id', 'name', 'location_type']


class HRMUserBasicSerializer(serializers.ModelSerializer):
    """Basic HRM user serializer for nested data"""
    
    full_name = serializers.SerializerMethodField()
    
    class Meta:
        model = HRMUser
        fields = ['id', 'username', 'full_name', 'email','employee_profile']
    
    def get_full_name(self, obj):
        return obj.employee_profile.employee_full_name() if obj.employee_profile.employee_first_name or obj.employee_profile.employee_last_name else obj.username

class NoticeRecipientSerializer(serializers.ModelSerializer):
    """Serializer for notice recipients"""
    
    # Nested data for display
    recipient_company_data = CompanyBasicSerializer(source='recipient_company', many=True, read_only=True)
    recipient_department_data = DepartmentBasicSerializer(source='recipient_department', many=True, read_only=True)
    recipient_location_data = LocationBasicSerializer(source='recipient_company_location', many=True, read_only=True)
    employee_data = HRMUserBasicSerializer(source='employee', many=True, read_only=True)
    
    recipient_count = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()
    
    class Meta:
        model = NoticeRecipient
        fields = [
            'id', 'recipient_type', 'recipient_count',
            'recipient_company', 'recipient_company_data',
            'recipient_department', 'recipient_department_data',
            'recipient_company_location', 'recipient_location_data',
            'employee', 'employee_data',
            'created_at', 'created_by', 'created_by_name',
            'updated_at', 'updated_by', 'updated_by_name'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_recipient_count(self, obj):
        """Get actual recipient count"""
        return obj.get_recipient_count()
    
    def get_created_by_name(self, obj):
        """Get creator's name"""
        if obj.created_by:
            if obj.created_by.employee_profile is not None:
                return obj.created_by.employee_profile.employee_full_name() if obj.created_by.employee_profile.employee_first_name or obj.created_by.employee_profile.employee_last_name else obj.created_by.username
            else:
                return obj.created_by.username if obj.created_by else None
        return None
    
    def get_updated_by_name(self, obj):
        """Get updater's name"""
        if obj.updated_by:
            if obj.updated_by.employee_profile is not None:
                return obj.updated_by.employee_profile.employee_full_name() if obj.updated_by.employee_profile.employee_first_name or obj.updated_by.employee_profile.employee_last_name else obj.updated_by.username
            else:
                return obj.updated_by.username if obj.updated_by else None
        return None
    
    def validate(self, data):
        """Validate recipient data based on recipient type"""
        recipient_type = data.get('recipient_type')
        
        if recipient_type == 'COMPANY':
            # For company type, we should have recipient_company
            pass  # Validation will be done in the view
        elif recipient_type == 'DEPARTMENT':
            # For department type, we should have recipient_department
            pass
        elif recipient_type == 'LOCATION':
            # For location type, we should have recipient_company_location
            pass
        elif recipient_type == 'SELECTIVE':
            # For selective type, we should have employee
            pass
        
        return data

class NoticeSerializer(serializers.ModelSerializer):
    """Main serializer for Notice model"""
    
    company_name = serializers.CharField(source='company.name', read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True)
    created_by_name = serializers.SerializerMethodField()
    published_by_name = serializers.SerializerMethodField()
    recipient_summary = serializers.CharField(source='get_recipient_summary', read_only=True)
    
    # Related data
    recipients = NoticeRecipientSerializer(many=True, read_only=True)
    attachments = NoticeAttachmentSerializer(many=True, read_only=True)
    read_statuses = NoticeReadStatusSerializer(many=True, read_only=True)
    statistics = NoticeStatisticsSerializer(read_only=True)
    
    class Meta:
        model = Notice
        fields = [
            'id', 'company', 'company_name', 'department', 'department_name',
            'title', 'content', 'reference_number', 'serial_number',
            'status', 'created_by', 'created_by_name', 'published_by', 'published_by_name',
            'created_at', 'updated_at', 'published_at',
            'recipient_summary', 'recipients', 'attachments', 'read_statuses', 'statistics'
        ]
        read_only_fields = [
            'id', 'reference_number', 'serial_number', 'created_by',
            'published_by', 'created_at', 'updated_at', 'published_at'
        ]
    
    def get_created_by_name(self, obj):
        """Get creator's name"""
        if obj.created_by.employee_profile is not None:
            return obj.created_by.employee_profile.employee_full_name() if obj.created_by.employee_profile.employee_first_name or obj.created_by.employee_profile.employee_last_name else obj.created_by.username
        else:
            return obj.created_by.username if obj.created_by else None
    
    def get_published_by_name(self, obj):
        """Get publisher's name"""
        if obj.published_by:
            if obj.published_by.employee_profile is not None:
                return obj.published_by.employee_profile.employee_full_name() if obj.published_by.employee_profile.employee_first_name or obj.published_by.employee_profile.employee_last_name else obj.published_by.username
            else:
                return obj.published_by.username if obj.published_by else None
        return None
    
    def validate(self, data):
        """Validate notice data"""
        # Check if title is not empty
        if not data.get('title', '').strip():
            raise serializers.ValidationError("Title cannot be empty")
        
        # Check if content is not empty
        if not data.get('content', '').strip():
            raise serializers.ValidationError("Content cannot be empty")
        
        # Validate department belongs to company
        if data.get('department') and data.get('company'):
            if data['department'].company != data['company']:
                raise serializers.ValidationError("Department must belong to the selected company")
        
        return data
    
    def validate_status(self, value):
        """Validate status changes"""
        if self.instance:
            # If notice is already published, it cannot be edited
            if self.instance.status == 'PUBLISHED' and value != 'PUBLISHED':
                raise serializers.ValidationError("Published notice cannot be changed back to draft")
        return value

class NoticeCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating notices with recipients"""
    
    department=serializers.SlugRelatedField(
        slug_field='department_code',
        queryset=CompanyDepartment.objects.all(),
        required=True,
        allow_null=False,
        help_text="Department Code for the notice"
    )

    recipients_data = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=True,
        help_text="List of recipient data with type and IDs"
    )
    
    attachment_files = serializers.ListField(
        child=serializers.FileField(),
        write_only=True,
        required=False,
        help_text="List of attachment files"
    )
    
    class Meta:
        model = Notice
        fields = [
            'company', 'department', 'title', 'content', 'status',
            'recipients_data', 'attachment_files'
        ]
    
    def validate_recipients_data(self, value):
        """Validate recipients data"""
        if not value:
            raise serializers.ValidationError("At least one recipient is required")
        
        valid_recipient_types = ['COMPANY', 'DEPARTMENT', 'LOCATION', 'SELECTIVE']
        
        for recipient_data in value:
            recipient_type = recipient_data.get('recipient_type')
            
            if recipient_type not in valid_recipient_types:
                raise serializers.ValidationError(f"Invalid recipient type: {recipient_type}")
            
            # Validate required fields based on recipient type
            if recipient_type == 'COMPANY':
                if not recipient_data.get('company_ids'):
                    raise serializers.ValidationError("company_ids is required for COMPANY recipient type")
            elif recipient_type == 'DEPARTMENT':
                if not recipient_data.get('department_codes'):
                    raise serializers.ValidationError("department_code is required for DEPARTMENT recipient type")
            elif recipient_type == 'LOCATION':
                if not recipient_data.get('location_codes'):
                    raise serializers.ValidationError("location_ids is required for LOCATION recipient type")
            elif recipient_type == 'SELECTIVE':
                if not recipient_data.get('employee_ids'):
                    raise serializers.ValidationError("user_ids is required for SELECTIVE recipient type")
        
        return value
    
    def create(self, validated_data):
        """Create notice with recipients and attachments"""
        recipients_data = validated_data.pop('recipients_data', [])
        attachment_files = validated_data.pop('attachment_files', [])
        
        # Create notice
        notice = Notice.objects.create(**validated_data)
        
        # Create recipients
        self._create_recipients(notice, recipients_data)
        
        # Create attachments
        self._create_attachments(notice, attachment_files)
        
        return notice
    
    def _create_recipients(self, notice, recipients_data):
        """Create notice recipients"""
        for recipient_data in recipients_data:
            recipient_type = recipient_data.get('recipient_type')
            
            recipient = NoticeRecipient.objects.create(
                notice=notice,
                recipient_type=recipient_type,
                created_by=self.context['request'].user
            )
            
            # Set M2M relationships based on type
            if recipient_type == 'COMPANY':
                company_ids = recipient_data.get('company_ids', [])
                if company_ids:
                    recipient.recipient_company.set(company_ids)
            
            elif recipient_type == 'DEPARTMENT':
                department_codes = recipient_data.get('department_codes', [])
                if department_codes:
                    qs= CompanyDepartment.objects.filter(department_code__in=department_codes)
                    recipient.recipient_department.set(qs)
            
            elif recipient_type == 'LOCATION':
                location_codes = recipient_data.get('location_codes', [])
                if location_codes:
                    qs = CompanyLocation.objects.filter(location_code__in=location_codes)
                    recipient.recipient_company_location.set(qs)
            
            elif recipient_type == 'SELECTIVE':
                employee_ids = recipient_data.get('employee_ids', [])
                if employee_ids:
                    users = HRMUser.objects.filter(employee_profile__employee_id__in=employee_ids)
                    recipient.employee.set(users)
    
    def _create_attachments(self, notice, attachment_files):
        """Create notice attachments"""
        for file_obj in attachment_files:
            NoticeAttachment.objects.create(
                notice=notice,
                file=file_obj,
                uploaded_by=self.context['request'].user
            )
        
class NoticeUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating notices (only draft notices can be updated)"""
    
    recipients_data = serializers.ListField(
        child=serializers.DictField(),
        write_only=True,
        required=False,
        help_text="List of recipient data to update"
    )
    
    class Meta:
        model = Notice
        fields = ['title', 'content', 'recipients_data']
    
    def validate(self, data):
        """Validate update data"""
        if self.instance and self.instance.status == 'PUBLISHED':
            raise serializers.ValidationError("Published notices cannot be edited")
        return data
    
    def update(self, instance, validated_data):
        """Update notice with recipients"""
        recipients_data = validated_data.pop('recipients_data', None)
        
        # Update basic fields
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        
        # Update recipients if provided
        if recipients_data is not None:
            # Delete existing recipients
            instance.recipients.all().delete()
            
            # Create new recipients reuse the same helper from create
            NoticeCreateSerializer._create_recipients(self, instance, recipients_data)
        return instance
    
class NoticeListSerializer(serializers.ModelSerializer):
    """Optimized serializer for notice list view"""
    
    company_name = serializers.CharField(source='company.name', read_only=True)
    department_name = serializers.CharField(source='department.name', read_only=True)
    created_by_name = serializers.SerializerMethodField()
    recipient_summary = serializers.CharField(source='get_recipient_summary', read_only=True)
    
    # Counts for performance
    attachment_count = serializers.SerializerMethodField()
    total_recipients = serializers.SerializerMethodField()
    total_read = serializers.SerializerMethodField()
    read_percentage = serializers.SerializerMethodField()
    
    class Meta:
        model = Notice
        fields = [
            'id', 'company', 'company_name', 'department', 'department_name',
            'title', 'reference_number', 'status', 'created_by_name',
            'created_at', 'updated_at', 'published_at',
            'recipient_summary', 'attachment_count', 'total_recipients', 
            'total_read', 'read_percentage'
        ]
    
    def get_created_by_name(self, obj):
        """Get creator's name"""
        if obj.created_by:
            if obj.created_by.employee_profile is not None:
                return obj.created_by.employee_profile.employee_full_name() if obj.created_by.employee_profile.employee_first_name or obj.created_by.employee_profile.employee_last_name else obj.created_by.username
            else:
                return obj.created_by.username if obj.created_by else None
        return None
    
    def get_attachment_count(self, obj):
        """Get number of attachments"""
        return getattr(obj, 'attachments_count', obj.attachments.count())
    
    def get_total_recipients(self, obj):
        """Get total number of recipients"""
        if hasattr(obj, 'statistics'):
            return obj.statistics.total_recipients
        return obj.read_statuses.count()
    
    def get_total_read(self, obj):
        """Get number of users who read the notice"""
        if hasattr(obj, 'statistics'):
            return obj.statistics.total_read
        return obj.read_statuses.filter(is_read=True).count()
    
    def get_read_percentage(self, obj):
        """Get read percentage"""
        if hasattr(obj, 'statistics'):
            return obj.statistics.read_percentage
        
        total = obj.read_statuses.count()
        read = obj.read_statuses.filter(is_read=True).count()
        return (read / total * 100) if total > 0 else 0

class NoticePublishSerializer(serializers.Serializer):
    """Serializer for publishing notices"""
    
    def validate(self, data):
        """Validate publish action"""
        if self.instance and self.instance.status == 'PUBLISHED':
            raise serializers.ValidationError("Notice is already published")
        return data
    
    def update(self, instance, validated_data):
        """Publish the notice"""
        instance._just_published = True  # Flag for signal handling
        instance.publish(self.context['request'].user)
        return instance

class NoticeStatsSerializer(serializers.Serializer):
    """Serializer for notice statistics"""
    
    total_notices = serializers.IntegerField()
    draft_notices = serializers.IntegerField()
    published_notices = serializers.IntegerField()
    notices_this_month = serializers.IntegerField()
    notices_today = serializers.IntegerField()
    total_attachments = serializers.IntegerField()
    average_read_rate = serializers.DecimalField(max_digits=5, decimal_places=2)


class NoticePDFExportSerializer(serializers.Serializer):
    """Serializer for PDF export request"""
    
    format = serializers.ChoiceField(
        choices=[('pdf', 'PDF'), ('doc', 'DOC')],
        default='pdf',
        help_text="Export format"
    )
    language = serializers.ChoiceField(
        choices=[('en', 'English'), ('bn', 'Bengali')],
        default='en',
        help_text="Language for PDF generation"
    )
    include_attachments = serializers.BooleanField(
        default=False,
        help_text="Whether to include attachments in export"
    )


class NoticeRecipientSummarySerializer(serializers.Serializer):
    """Serializer for recipient summary data"""
    
    companies = CompanyBasicSerializer(many=True)
    departments = DepartmentBasicSerializer(many=True)
    locations = LocationBasicSerializer(many=True)
    users = HRMUserBasicSerializer(many=True)
    recipient_summary = serializers.CharField()
    total_recipient_count = serializers.IntegerField()


class NoticeBulkActionSerializer(serializers.Serializer):
    """Serializer for bulk actions on notices"""
    
    notice_ids = serializers.ListField(
        child=serializers.UUIDField(),
        help_text="List of notice IDs to perform action on"
    )
    action = serializers.ChoiceField(
        choices=[
            ('publish', 'Publish'),
            ('delete', 'Delete'),
            ('mark_as_read','Mark as Read')
        ],
        help_text="Action to perform"
    )
    
    def validate_notice_ids(self, value):
        """Validate that all notice IDs exist"""
        if not value:
            raise serializers.ValidationError("At least one notice ID is required")
        
        existing_ids = set(
            Notice.objects.filter(id__in=value).values_list('id', flat=True)
        )
        invalid_ids = [notice_id for notice_id in value if notice_id not in existing_ids]
        
        if invalid_ids:
            raise serializers.ValidationError(f"Invalid notice IDs: {invalid_ids}")
        
        return value


class NoticeRecipientUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating notice recipients"""
    
    company_ids = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=False
    )
    department_codes = serializers.ListField(
        child=serializers.CharField(),
        write_only=True,
        required=False
    )
    location_codes = serializers.ListField(
        child=serializers.CharField(),
        write_only=True,
        required=False
    )
    employee_ids  = serializers.ListField(
        child=serializers.CharField(),
        write_only=True,
        required=False
    )
    
    class Meta:
        model = NoticeRecipient
        fields = [
            'recipient_type', 'department_codes', 'location_codes', 
            'company_ids', 'employee_ids'
        ]
    
    def update(self, instance, validated_data):
        """Update recipient with new M2M relationships"""
        # Update recipient type
        instance.recipient_type = validated_data.get('recipient_type', instance.recipient_type)
        instance.updated_by = self.context['request'].user
        instance.save()
        
        # Clear existing relationships
        instance.recipient_company.clear()
        instance.recipient_department.clear()
        instance.recipient_company_location.clear()
        instance.employee.clear()
        
        # Set new relationships based on type
        if instance.recipient_type == 'COMPANY':
            company_ids = validated_data.get('company_ids', [])
            if company_ids:
                instance.recipient_company.set(company_ids)
        
        elif instance.recipient_type == 'DEPARTMENT':
            department_codes = validated_data.get('department_codes', [])
            if department_codes:
                qs= CompanyDepartment.objects.filter(department_code__in=department_codes)
                instance.recipient_department.set(qs)
        
        elif instance.recipient_type == 'LOCATION':
            location_codes = validated_data.get('location_codes', [])
            if location_codes:
                qs = CompanyLocation.objects.filter(location_code__in=location_codes)
                instance.recipient_company_location.set(qs)
        
        elif instance.recipient_type == 'SELECTIVE':
            employee_ids = validated_data.get('employee_ids', [])
            if employee_ids:
                users = HRMUser.objects.filter(employee_profile__employee_id__in=employee_ids)
                instance.employee.set(users)
        return instance
    




from rest_framework import serializers
from django.utils.text import slugify
from django.template import Template, Context
from employee.models import EmployeeBasicInformation
from business_company.models import Company, CompanyLocation, CompanyDepartment, Designation
from .models import EmployeeDocumentType, DocumentTemplate, DocumentGeneration



class EmployeeDocumentTypeSerializer(serializers.ModelSerializer):
    """Serializer for Employee Document Type"""

    class Meta:
        model = EmployeeDocumentType
        fields = [
            'id', 'name','company', 'slug', 'description', 'category', 
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'slug', 'created_at', 'updated_at']
    
    def validate_name(self, value):
        """Ensure name is unique"""
        qs = EmployeeDocumentType.objects.filter(name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Name already exists")
        return value
    
    def create(self, validated_data):
        """Auto-generate slug on create"""
        validated_data["slug"] = slugify(validated_data["name"])
        return super().create(validated_data)


class DocumentTemplateSerializer(serializers.ModelSerializer):
    """Serializer for Document Template"""

    document_type_name = serializers.CharField(source='document_type.name', read_only=True)

    class Meta:
        model = DocumentTemplate
        fields = [
            'id', 'document_type', 'document_type_name', 'name','company',
            'template_content', 'is_default', 'is_active', 
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_name(self, value):
        """Ensure name is unique per document_type"""
        document_type = self.initial_data.get("document_type") or getattr(self.instance, "document_type_id", None)
        qs = DocumentTemplate.objects.filter(document_type_id=document_type, name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("Template with this name already exists for this document type.")
        return value


class DocumentGenerationSerializer(serializers.ModelSerializer):
    """Main serializer for Document Generation"""

    # Read-only display fields
    employee_name = serializers.CharField(source="employee.employee_full_name", read_only=True)
    template_name = serializers.CharField(source="template.name", read_only=True)
    document_type = serializers.CharField(source="template.document_type.name", read_only=True)
    generated_by_name = serializers.CharField(source="generated_by.get_full_name", read_only=True)

    class Meta:
        model = DocumentGeneration
        fields = [
            "id", "employee", "employee_name", "template", "template_name", 
            "document_type", "document_number", "employee_type", 
            "generated_content", "status", "generated_by", "generated_by_name", 
            "created_at", "generated_at", "notes"
        ]
        read_only_fields = [
            "id", "document_number", "generated_content", "status", 
            "generated_at", "generated_by"
        ]

    def to_representation(self, instance):
        """Add computed fields to output"""
        data = super().to_representation(instance)
        data['can_be_generated'] = instance.can_be_generated()
        data['context_preview'] = instance.get_context_data()
        return data


from service_payroll.models import EmployeeSalaryStructure,SalaryStructure
from business_company.models import EmployeeIDCreationSettings
from utils.employee_id import EmployeeID
class NewEmployeeDocumentGenerationSerializer(serializers.Serializer):
    """Serializer for creating document generation for NEW employees"""
    
    # Employee basic info
    employee_id = serializers.CharField(max_length=20, required=False, allow_blank=True)  # generated automatically
    employee_first_name = serializers.CharField(max_length=100)
    employee_middle_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    employee_last_name = serializers.CharField(max_length=100)
    employee_personal_phone_no = serializers.CharField(max_length=100)
    reports_to = serializers.PrimaryKeyRelatedField(queryset=EmployeeBasicInformation.objects.all())

    employee_email = serializers.EmailField(required=False, allow_blank=True)
    employee_present_address = serializers.CharField(required=False, allow_blank=True)
    mobile_bill = serializers.IntegerField(required=False, allow_null=True)
    overtime = serializers.CharField(max_length=255, required=False, allow_blank=True, default="No overtime is considered")
    
    # Company and location info
    employee_company = serializers.PrimaryKeyRelatedField(queryset=Company.objects.all())
    employee_department = serializers.PrimaryKeyRelatedField(queryset=CompanyDepartment.objects.all())
    employee_designation = serializers.PrimaryKeyRelatedField(queryset=Designation.objects.all())
    employee_working_location = serializers.PrimaryKeyRelatedField(queryset=CompanyLocation.objects.all())
    employee_appointment_location = serializers.PrimaryKeyRelatedField(
        queryset=CompanyLocation.objects.all(), 
        required=False, 
        allow_null=True
    )

    # Salary fields 
    salary_structure = serializers.PrimaryKeyRelatedField(queryset=SalaryStructure.objects.all())
    custom_base_salary = serializers.IntegerField(required=False, allow_null=True)

    # Dates
    employee_joining_date = serializers.DateField()
    employee_hiring_date = serializers.DateField(required=False, allow_null=True)
    
    # Template for letter
    template = serializers.PrimaryKeyRelatedField(queryset=DocumentTemplate.objects.all())
    
    # Optional notes
    notes = serializers.CharField(required=False, allow_blank=True)
    
    def validate(self, data):
        """Additional validations"""
        hiring_date = data.get('employee_hiring_date')
        joining_date = data.get('employee_joining_date')
        
        if hiring_date and joining_date and hiring_date > joining_date:
            raise serializers.ValidationError("Hiring date cannot be after joining date")
        
        return data
    
    def create(self, validated_data):
        """Create new employee and document generation"""
        template = validated_data.pop('template')
        notes = validated_data.pop('notes', '')
        salary_structure = validated_data.pop('salary_structure')
        custom_base_salary = validated_data.pop('custom_base_salary', None)

        reports_to = validated_data.pop('reports_to', None)
        employee_email = validated_data.pop('employee_email', None)
        employee_present_address = validated_data.pop('employee_present_address', None)
        mobile_bill = validated_data.pop('mobile_bill', None)
        overtime = validated_data.pop('overtime', 'No overtime is considered')
        employee_personal_phone_no = validated_data.pop('employee_personal_phone_no', '')

        # Generate employee ID if not provided
        if not validated_data.get('employee_id'):
            try:
                settings_instance = EmployeeIDCreationSettings.objects.get(
                    company=validated_data['employee_company'],
                    is_active=True
                )

                generated_employee_id = EmployeeID.generate_employee_id(
                    settings=settings_instance,
                    location=validated_data.get('employee_working_location'),
                    department=validated_data.get('employee_department')
                )
                validated_data['employee_id'] = generated_employee_id

            except EmployeeIDCreationSettings.DoesNotExist:
                raise serializers.ValidationError("No active EmployeeIDCreationSettings found for this company")
            except Exception as e:
                raise serializers.ValidationError(f"Failed to generate employee ID: {str(e)}")

        # Set default hiring date
        if not validated_data.get('employee_hiring_date'):
            validated_data['employee_hiring_date'] = validated_data['employee_joining_date']

        # Create new employee FIRST
        employee = EmployeeBasicInformation.objects.create(**validated_data)

        # Create reporting hierarchy. This is the employee's first and only
        # reporting line, so it is by definition their primary one -- without the
        # flag the org chart would draw every newly onboarded employee's manager
        # as a secondary, dashed edge.
        if reports_to:
            EmployeeReportingHierarchy.objects.create(
                employee=employee,
                manager=reports_to,
                hierarchy_level=1,
                is_active=True,
                is_primary=True,
                company=employee.employee_company,
                effective_from=employee.employee_joining_date,
            )

        # Create contact information
        if employee_email or employee_present_address:
            EmployeeContactInformation.objects.create(
                employee_id=employee,
                employee_personal_contact_no=employee_personal_phone_no,
                employee_personal_email=employee_email or '',
                employee_present_address=employee_present_address or '',
                employee_permanent_address=employee_present_address or ''  
            )

        # Create salary assignment
        try:
            salary_assignment_data = {
                'employee': employee,
                'salary_structure': salary_structure,
                'effective_from': employee.employee_joining_date,
                'is_active': True
            }
            
            if custom_base_salary is not None:
                salary_assignment_data['custom_base_salary'] = custom_base_salary
            
            EmployeeSalaryStructure.objects.create(**salary_assignment_data)
            
        except Exception as e:
            # If salary assignment creation fails, delete the employee to maintain consistency
            employee.delete()
            raise serializers.ValidationError(f"Failed to create salary assignment: {str(e)}")

        # Create document generation instance
        document_generation = DocumentGeneration(
            employee=employee,
            template=template,
            employee_type='new',
            generated_by=self.context['request'].user,
            notes=notes
        )
        
        # CRITICAL: Manually generate document number BEFORE saving
        # because bulk_create doesn't call save() and we need consistent behavior
        try:
            document_generation.document_number = document_generation.generate_document_number(
                generated_by_user=self.context['request'].user
            )
        except Exception as e:
            # If document number generation fails, clean up
            employee.delete()
            raise serializers.ValidationError(f"Failed to generate document number: {str(e)}")
        
        # Now save the document generation
        document_generation.save()
        
        # Handle custom data (mobile bill and overtime)
        custom_data = {}
        if mobile_bill:
            custom_data['mobile_bill'] = mobile_bill
        if overtime:
            custom_data['overtime'] = overtime
        
        if custom_data:
            import json
            document_generation.notes = f"{notes}\n\nCustom Data: {json.dumps(custom_data)}"
            document_generation.save()

        return document_generation



class ExistingEmployeeDocumentGenerationSerializer(serializers.Serializer):
    """Serializer for creating document generation for EXISTING employees"""
    
    employee_id = serializers.CharField(max_length=20)
    template = serializers.PrimaryKeyRelatedField(queryset=DocumentTemplate.objects.all())
    notes = serializers.CharField(required=False, allow_blank=True)
    
    def validate_employee_id(self, value):
        """Check if employee exists"""
        try:
            EmployeeBasicInformation.objects.get(employee_id=value)
            return value
        except EmployeeBasicInformation.DoesNotExist:
            raise serializers.ValidationError("Employee with this ID does not exist")
    
    def create(self, validated_data):
        """
        Create document generation for existing employee.
        If document already exists, return it instead of raising error.
        """
        employee_id = validated_data['employee_id']
        template = validated_data['template']
        notes = validated_data.get('notes', '')
        
        # Get existing employee
        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        
        # Check if document already exists
        existing_document = DocumentGeneration.objects.filter(
            employee=employee, 
            template=template
        ).first()
        
        if existing_document:
            # Document already exists - return it instead of creating new one
            # Optionally update notes if new notes provided
            if notes and notes != existing_document.notes:
                existing_document.notes = f"{existing_document.notes}\n\nUpdated: {notes}"
                existing_document.save()
            
            return existing_document
        
        # Create new document generation instance
        document_generation = DocumentGeneration(
            employee=employee,
            template=template,
            employee_type='existing',
            generated_by=self.context['request'].user,
            notes=notes
        )        
        try:
            document_generation.document_number = document_generation.generate_document_number(
                generated_by_user=self.context['request'].user
            )
        except Exception as e:
            raise serializers.ValidationError(f"Failed to generate document number: {str(e)}")
        
        # Now save with the document_number already set
        document_generation.save()
        
        return document_generation


class BulkExistingEmployeeDocumentGenerationSerializer(serializers.Serializer):
    """Serializer for creating document generation for MULTIPLE existing employees"""
    
    employee_ids = serializers.ListField(
        child=serializers.CharField(max_length=20),
        allow_empty=False
    )
    template = serializers.PrimaryKeyRelatedField(queryset=DocumentTemplate.objects.all())
    notes = serializers.CharField(required=False, allow_blank=True)
    
    def validate_employee_ids(self, value):
        """Check if all employees exist"""
        if not value:
            raise serializers.ValidationError("employee_ids cannot be empty")
        
        # Check for duplicates
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate employee IDs found")
        
        existing_employees = EmployeeBasicInformation.objects.filter(
            employee_id__in=value
        ).values_list('employee_id', flat=True)
        
        existing_set = set(existing_employees)
        provided_set = set(value)
        
        non_existing = provided_set - existing_set
        
        if non_existing:
            raise serializers.ValidationError(
                f"The following employee IDs do not exist: {', '.join(non_existing)}"
            )
        
        return value
    
    def create(self, validated_data):
        """
        Create document generation for multiple existing employees.
        If documents already exist, return them. Only create new ones for employees who don't have them.
        """
        employee_ids = validated_data['employee_ids']
        template = validated_data['template']
        notes = validated_data.get('notes', '')
        user = self.context['request'].user
        
        employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
        
        result_documents = []
        created_count = 0
        existing_count = 0
        
        # Use transaction to ensure atomicity
        with transaction.atomic():
            for employee in employees:
                # Check if document already exists for this employee
                existing_document = DocumentGeneration.objects.filter(
                    employee=employee,
                    template=template
                ).first()
                
                if existing_document:
                    # Document already exists - add to results
                    result_documents.append(existing_document)
                    existing_count += 1
                    
                    # Optionally update notes if new notes provided
                    if notes and notes != existing_document.notes:
                        existing_document.notes = f"{existing_document.notes}\n\nUpdated: {notes}"
                        existing_document.save()
                else:
                    # Create new document
                    document_generation = DocumentGeneration(
                        employee=employee,
                        template=template,
                        employee_type='existing',
                        generated_by=user,
                        notes=notes
                    )
                    
                    try:
                        # Save one by one - this triggers document number generation in save()
                        document_generation.save()
                        result_documents.append(document_generation)
                        created_count += 1
                    except Exception as e:
                        raise serializers.ValidationError(
                            f"Failed to create document for employee {employee.employee_id}: {str(e)}"
                        )
        

        
        return result_documents
class GenerateDocumentSerializer(serializers.Serializer):
    """Serializer for generating the actual document content"""
    
    document_generation_id = serializers.IntegerField()
    
    def validate_document_generation_id(self, value):
        """Validate document generation exists and can be generated"""
        try:
            document_generation = DocumentGeneration.objects.get(id=value)
            if not document_generation.can_be_generated():
                raise serializers.ValidationError("Document cannot be generated in current status")
            return value
        except DocumentGeneration.DoesNotExist:
            raise serializers.ValidationError("Document generation not found")
    
    def generate_document(self, user=None):
        """Generate the document content"""
        document_generation = DocumentGeneration.objects.get(id=self.validated_data['document_generation_id'])
        
        # Get context data
        context_data = document_generation.get_context_data()
        
        # Render template
        template_content = document_generation.template.template_content
        template = Template(template_content)
        context = Context(context_data)
        rendered_content = template.render(context)
        
        # Update document generation
        document_generation.generated_content = rendered_content
        document_generation.mark_as_generated(user)
        
        return document_generation
    
class EmployeeDocumentTagSerializer(serializers.ModelSerializer):

    class Meta:
        model=EmployeeDocumentTag
        fields=['id','document_generation ','document_generation']