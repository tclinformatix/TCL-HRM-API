from rest_framework import viewsets, status, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.parsers import MultiPartParser, FormParser
from django.shortcuts import get_object_or_404
from django.http import HttpResponse, Http404
from django.core.exceptions import ValidationError
from django_filters.rest_framework import DjangoFilterBackend
import os
import mimetypes
from core_hr.models import DocumentFile,DocumentRecieved
from core_hr.serializers import DocumentFileSerializer
from manage_permissions.crud_permissions import permission_gated_crud
from manage_permissions.manage_permission_decorators import require_permission


@permission_gated_crud('restricted')
class DocumentFileViewSet(viewsets.ModelViewSet):
    """ViewSet for DocumentFile model"""
    
    queryset = DocumentFile.objects.all()
    serializer_class = DocumentFileSerializer
    permission_classes=[IsAuthenticated]
    def perform_create(self, serializer):
        """Set uploaded_by to current user"""
        serializer.save(uploaded_by=self.request.user)
    
    def get_queryset(self):
        """Filter queryset based on user permissions"""
        queryset = super().get_queryset()
        return queryset
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'], url_path='download')
    def download_file(self, request, pk=None):
        """Download document file"""
        try:
            document_file = get_object_or_404(DocumentFile, pk=pk)
            
            if not document_file.document_file:
                return Response({"error": "No file attached"}, 
                                status=status.HTTP_404_NOT_FOUND)

            file_path = document_file.document_file.path
            
            if not os.path.exists(file_path):
                return Response({"error": "File not found"}, 
                                status=status.HTTP_404_NOT_FOUND)
            content_type, _ = mimetypes.guess_type(file_path)
            if not content_type:
                content_type = 'application/octet-stream'
            
            with open(file_path, 'rb') as f:
                response = HttpResponse(f.read(), content_type=content_type)
                response['Content-Disposition'] = f'attachment; filename="{os.path.basename(file_path)}"'
                return response
                
        except Exception as e:
            return Response({"error": "An error occurred while downloading the file"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # @action(detail=True, methods=['delete'], url_path='delete-file')
    # def delete_file(self, request, pk=None):
    #     """Delete document file"""
    #     try:
    #         document_file = get_object_or_404(DocumentFile, pk=pk)
    #         if document_file.document_file:
    #             document_file.document_file.delete(save=False)
    #         document_file.delete()
            
    #         return Response({"message": "File deleted successfully"},
    #                         status=status.HTTP_204_NO_CONTENT)
            
    #     except Exception as e:
    #         return Response({"error": "An error occurred while deleting the file"},
    #                         status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # @action(detail=False, methods=['get'], url_path='by-document/(?P<document_id>[^/.]+)')
    # def files_by_document(self, request, pk=None):
    #     """Get all files for a specific document"""
    #     try:
    #         document_recieved = get_object_or_404(DocumentRecieved, pk=pk)
    #         files = self.get_queryset().filter(document_recieved=document_recieved)
            
    #         serializer = self.get_serializer(files, many=True)
    #         return Response({
    #             "document_id": document_id,
    #             "files_count": files.count(),
    #             "files": serializer.data
    #         })
            
    #     except Exception as e:
    #         return Response({"error": "An error occurred while fetching files"},
    #                         status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    