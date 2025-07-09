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



class DocumentRequestSerializer(serializers.ModelSerializer):
    email_notification_sent = serializers.BooleanField(read_only=True, default=False)
    email_message = serializers.CharField(read_only=True, default="")
    
    class Meta:
        model = DocumentRequest
        fields = [
            'id', 'requester', 'document_type', 'document_category',
            'assigned_to', 'request_description', 'purpose',
            'priority', 'submission_deadline', 'created_at', 'updated_at',
            'email_notification_sent', 'email_message'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def to_representation(self, instance):
        """Customize the serialized representation"""
        representation = super().to_representation(instance)
        
        # Add email notification fields if they exist on the instance
        if hasattr(instance, 'email_notification_sent'):
            representation['email_notification_sent'] = instance.email_notification_sent
        else:
            representation['email_notification_sent'] = False
            
        if hasattr(instance, 'email_message'):
            representation['email_message'] = instance.email_message
        else:
            representation['email_message'] = ""
        
        return representation
    
    def validate_assigned_to(self, value):
        """Validate that assigned employee exists"""
        if value:
            try:
                EmployeeBasicInformation.objects.get(employee_id=value.employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                raise serializers.ValidationError(
                    _("Employee does not exist.")
                )
        return value
    
    def validate_document_type(self, value):
        """Validate that document type exists"""
        if value:
            try:
                DocumentType.objects.get(id=value.id)
            except DocumentType.DoesNotExist:
                raise serializers.ValidationError(
                    _("Document type does not exist.")
                )
        return value
    
    def validate_document_category(self, value):
        """Validate that document category exists"""
        if value:
            try:
                DocumentCategory.objects.get(id=value.id)
            except DocumentCategory.DoesNotExist:
                raise serializers.ValidationError(
                    _("Document category does not exist.")
                )
        return value
    
    def validate_requester(self, value):
        """Validate that requester exists"""
        if value:
            try:
                HRMUser.objects.get(id=value.id)
            except HRMUser.DoesNotExist:
                raise serializers.ValidationError(
                    _("Requester does not exist.")
                )
        return value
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
        fields=['id','document_received','employee_work_info','employee_educational_info',
                'employee_other_documents','tagged_by','notes']
        read_only_fields=['id','created_at']

        

