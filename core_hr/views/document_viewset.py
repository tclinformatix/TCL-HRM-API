from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from core_hr.models import DocumentCategory,DocumentType
from core_hr.serializers import DocumentCategorySerializer,DocumentTypeSerializer
from django.db import transaction
from audit.utils import AuditLogMixin
from django.shortcuts import get_object_or_404
from django.db.models import Q

class DocumentCategoryViewset(AuditLogMixin,viewsets.ModelViewSet):
    """"
    Viewsets for document category (CRUD)
    """

    def get_queryset(self):
        return DocumentCategory.objects.all().prefetch_related('document_type_categories','request_document_type')
    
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
            if document_category.document_type_categories.exists():
                return Response({
                    "error":"cannot delete document category",
                    "message":"This document category has associated document types"
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if document_category.request_document_type.exists():
                 return Response({
                    "error":"cannot delete document category",
                    "message":"This document category has associated document requests"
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
    

    @action(detail=True, methods=['get'],url_path='fetch-individual-document-category')
    def fetch_document_category(self,request,pk=None):
        """Fetch a single document category"""
        try:
            document_category=get_object_or_404(DocumentCategory,pk=pk)
            serializer=DocumentCategorySerializer(document_category)

            self.log_action(
                request=request,
                action='READ',
                model_name='DocumentCategory',
                record_id=str(pk)
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error":f"Document category not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'], url_path='search-document-category')
    def search_document_categories(self, request):
        """Search categories by document category name"""
        
        search_term = request.query_params.get('q', '').strip()
        
        if not search_term:
            return Response(
                {
                    'error': 'Search term is required',
                    'message': 'Please provide a search term using the "q" parameter'
                },
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            # Search categories by name (case-insensitive)
            document_categories = DocumentCategory.objects.filter(
                Q(document_category_name__icontains=search_term)
            ).order_by('document_category_name')
            
            serializer = DocumentCategorySerializer(document_categories, many=True)
            
            self.log_action(
                request=request,
                action='SEARCH',
                model_name='DocumentCategory',
                record_id=None
            )
            
            return Response(
                {
                    'count': document_categories.count(),
                    'search_term': search_term,
                    'results': serializer.data
                },
                status=status.HTTP_200_OK
            )
            
        except Exception as e:
            return Response(
                {
                    'error': 'Search failed',
                    'message': str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class DocumentTypeViewset(AuditLogMixin,viewsets.ModelViewSet):
    """Viewsets for Document Type (CRUD)"""

    def get_queryset(self):
         return DocumentType.objects.select_related('request_document_type').all()
    
    @action(detail=False,methods=['post'],url_path='create-document-type')
    def create_document_type(self,request):
        """Creates document type"""
        serializer=DocumentTypeSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                document_type=serializer.save()
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='DocumentType',
                    record_id=str(document_type.id),
                    changes=serializer.data
                )
                return Response(serializer.data,status=status.HTTP_201_CREATED)
        return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['patch'],url_path='update-document-type')
    def update_document_type(self,request,pk=None):
        """Update an existing document type"""
        try:
            document_type=get_object_or_404(DocumentType,pk=pk)
            old_data=DocumentTypeSerializer(document_type).data

            serializer=DocumentTypeSerializer(document_type,data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    document_type=serializer.save()
                    new_data=DocumentTypeSerializer(document_type).data
                    changes=self._get_changes(old_data,new_data)

                    self.log_action(
                        request=request,
                        action='update',
                        model_name='DocumentType',
                        record_id=str(pk),
                        changes=changes
                    )
                    return Response(serializer.data,status=status.HTTP_200_OK)
            return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error":str(e)},status=status.HTTP_404_NOT_FOUND)
    

    @action(detail=True,methods=['delete'],url_path='delete-document-type')
    def delete_document_type(self,request,pk=None):
        """Deletes an existing document type"""
        try:
            document_type=get_object_or_404(DocumentType,pk=pk)

            if document_type.request_document_type.exists():
                return Response({
                        "error":"cannot delete document Type",
                        "message":"This document type has associated document requests"
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            document_type_data=DocumentTypeSerializer(document_type).data

            with transaction.atomic():
                document_type.delete()

                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='DocumentType',
                    record_id=str(pk),
                    changes=document_type_data
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error":str(e)},status=status.HTTP_404_NOT_FOUND)

    @action(detail=False,methods=['get'],url_path='fetch-all-document-type')
    def fetch_all_document_type(self,request):
        try:
            queryset=self.get_queryset()
            serializer=DocumentTypeSerializer(queryset,many=True)

            self.log_action(
                    request=request,
                    action='GET',
                    model_name='DocumentCategory',
                    record_id='all',
                )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
             return Response(
                {"error": f"Failed to fetch document types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @action(detail=True,methods=['get'],url_path='fetch-individual-document-type')
    def fetch_individual_document_type(self,request,pk=None):
        try:
            document_type=get_object_or_404(DocumentType,pk=pk)
            serializer=DocumentTypeSerializer(document_type)

            self.log_action(
                request=request,
                action='READ',
                model_name='DocumentType',
                record_id=str(pk)
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error":f"Document Type not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )