from core_hr.models import DocumentCategory,DocumentType
from rest_framework import serializers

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