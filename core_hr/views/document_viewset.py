from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from core_hr.models import DocumentCategory,DocumentType
from core_hr.serializers import DocumentCategorySerializer,DocumentTypeSerializer
from django.db import transaction
from audit.utils import AuditLogMixin
from django.shortcuts import get_object_or_404

class DocumentCategoryViewset(AuditLogMixin,viewsets.ModelViewSet):
    """"
    Viewsets for document category (CRUD)
    """

    def get_queryset(self):
        return DocumentCategory.objects.all()
    
    @action(detail=False,methods=['POST'],url_path='create-document-category')
    def create_document_category(self,request):
        """Creates Document category"""
        serializer=DocumentCategorySerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                document_category=serializer.save()

                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='DocumentCategory',
                    record_id=str(document_category.id),
                    changes=serializer.data
                )

                return Response(serializer.data,status=status.HTTP_201_CREATED)
        return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False,methods=['PATCH'],url_path='update-document-category')
    def update_document_category(self,request,pk=None):
        """Update an existing document category"""
        try:
            document_category=get_object_or_404(DocumentCategory,pk=pk)

            old_data=DocumentCategorySerializer(document_category).data

            serializer=DocumentCategorySerializer(document_category,data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    document_category=serializer.save()

                    new_data=DocumentCategorySerializer(document_category).data
                    changes=self._get_changes(old_data,new_data)

                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DocumentCategory',
                        record_id=str(pk),
                        changes=changes
                    )
                    return Response(serializer.data,status=status.HTTP_200_OK)
                return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error":str(e)},status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'],url_path='delete-document-category')
    def delete_document_category(self,request,pk=None):
        """Delete an existing document category"""
        try:
            document_category=get_object_or_404(DocumentCategory,pk=pk)

            # Cant delete if there is a document type connected with Document Category
            if document_category.documenttype_set.exists():
                return Response({
                    "error":"cannot delete document category",
                    "message":"This document category has associated document types"
                }, status=status.HTTP_400_BAD_REQUEST)
            
            document_category_data=DocumentCategorySerializer(document_category).data

            with transaction.atomic():
                document_category.delete()

                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='DocumentCategory',
                    record_id=str(pk),
                    changes=document_category_data
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error":str(e)},status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False,methods=['get'],url_path='fetch-all-document-category')
    def fetch_all_document_category(self,request):
        """Fetch all document category"""
        try:
            queryset=self.get_queryset()
            serializer=DocumentCategorySerializer(queryset,many=True)

            self.log_action(
                request=request,
                action='GET',
                model_name='DocumentCategory',
                record_id='all',
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
             return Response(
                {"error": f"Failed to fetch categories: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    

    
