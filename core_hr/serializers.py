from core_hr.models import DocumentCategory,DocumentType,DocumentRecieved,DocumentRequest,DocumentFile,DocumentTag
from rest_framework import serializers
from django.utils.translation import gettext_lazy as _
from .models import DocumentRequest, DocumentType, DocumentCategory
from employee.models import EmployeeBasicInformation, EmployeeContactInformation
from authentication.models import HRMUser
from utils.services.email.automated_email_service import AutomatedEmailService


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

        

