from core_hr.models import DocumentCategory,DocumentType,DocumentRecieved,DocumentRequest,DocumentFile,DocumentTag
from rest_framework import serializers
from django.utils.translation import gettext_lazy as _
from django.contrib.auth import get_user_model

from .models import *
from employee.models import EmployeeBasicInformation, EmployeeContactInformation
from authentication.models import HRMUser
from utils.services.email.automated_email_service import AutomatedEmailService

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
        return f"{obj.user.first_name} {obj.user.last_name}" if obj.user.first_name else obj.user.username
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
    location=serializers.SlugRelatedField(
        slug_field='location_code',
        queryset=CompanyLocation.objects.all(),
        required=True,
        allow_null=False,
        help_text="Location Code for the notice"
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
                if not recipient_data.get('department_ids'):
                    raise serializers.ValidationError("department_code is required for DEPARTMENT recipient type")
            elif recipient_type == 'LOCATION':
                if not recipient_data.get('location_ids'):
                    raise serializers.ValidationError("location_ids is required for LOCATION recipient type")
            elif recipient_type == 'SELECTIVE':
                if not recipient_data.get('user_ids'):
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
                department_ids = recipient_data.get('department_ids', [])
                if department_ids:
                    recipient.recipient_department.set(department_ids)
            
            elif recipient_type == 'LOCATION':
                location_ids = recipient_data.get('location_ids', [])
                if location_ids:
                    recipient.recipient_company_location.set(location_ids)
            
            elif recipient_type == 'SELECTIVE':
                user_ids = recipient_data.get('user_ids', [])
                if user_ids:
                    users = HRMUser.objects.filter(id__in=user_ids)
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
            
            # Create new recipients
            self._create_recipients(instance, recipients_data)
        
        return instance
    
    def _create_recipients(self, notice, recipients_data):
        """Create notice recipients (same as in create serializer)"""
        for recipient_data in recipients_data:
            recipient_type = recipient_data.get('recipient_type')
            
            recipient = NoticeRecipient.objects.create(
                notice=notice,
                recipient_type=recipient_type,
                created_by=self.context['request'].user,
                updated_by=self.context['request'].user
            )
            
            # Set M2M relationships based on type
            if recipient_type == 'COMPANY':
                company_ids = recipient_data.get('company_ids', [])
                if company_ids:
                    recipient.recipient_company.set(company_ids)
            
            elif recipient_type == 'DEPARTMENT':
                department_ids = recipient_data.get('department_ids', [])
                if department_ids:
                    recipient.recipient_department.set(department_ids)
            
            elif recipient_type == 'LOCATION':
                location_ids = recipient_data.get('location_ids', [])
                if location_ids:
                    recipient.recipient_company_location.set(location_ids)
            
            elif recipient_type == 'SELECTIVE':
                user_ids = recipient_data.get('user_ids', [])
                if user_ids:
                    users = HRMUser.objects.filter(id__in=user_ids)
                    recipient.employee.set(users)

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
            return obj.created_by.employee_profile.employee_full_name() if obj.created_by.employee_profile.employee_first_name or obj.created_by.employee_profile.employee_last_name else obj.created_by.username
        return None
    
    def get_attachment_count(self, obj):
        """Get number of attachments"""
        return getattr(obj, 'attachment_count', obj.attachments.count())
    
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
            ('archive', 'Archive')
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
    department_ids = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=False
    )
    location_ids = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=False
    )
    user_ids = serializers.ListField(
        child=serializers.IntegerField(),
        write_only=True,
        required=False
    )
    
    class Meta:
        model = NoticeRecipient
        fields = [
            'recipient_type', 'company_ids', 'department_ids', 
            'location_ids', 'user_ids'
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
            department_ids = validated_data.get('department_ids', [])
            if department_ids:
                instance.recipient_department.set(department_ids)
        
        elif instance.recipient_type == 'LOCATION':
            location_ids = validated_data.get('location_ids', [])
            if location_ids:
                instance.recipient_company_location.set(location_ids)
        
        elif instance.recipient_type == 'SELECTIVE':
            user_ids = validated_data.get('user_ids', [])
            if user_ids:
                users = HRMUser.objects.filter(id__in=user_ids)
                instance.employee.set(users)
        
        return instance