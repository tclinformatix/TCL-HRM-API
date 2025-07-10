from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.parsers import MultiPartParser, FormParser
from django.db import transaction
from django.utils.translation import gettext_lazy as _
from core_hr.models import DocumentRecieved, DocumentFile, DocumentRequest
from .serializers import (
    DocumentUploadSerializer

)
from core_hr.serializers import DocumentRecievedSerializer,DocumentFileSerializer
from audit.utils import AuditLogMixin


class EmployeeDocumentFileViewset(viewsets.ModelViewSet):
    """ViewSet for uploading document files"""
    
    queryset = DocumentRecieved.objects.all()
    serializer_class = DocumentRecievedSerializer
    permission_classes = [AllowAny]  # Commented for testing
    parser_classes = (MultiPartParser, FormParser)

    def get_queryset(self):
        """Filter documents for current user"""
        if self.request.user.is_authenticated:
            return DocumentRecieved.objects.filter(uploaded_by=self.request.user)
        return DocumentRecieved.objects.all()  # For testing without auth

    @action(detail=False, methods=['post'], url_path='upload')
    def upload_documents(self, request):
        """
        Upload documents for an employee
        
        Expected payload:
        - document_request_id: ID of the document request
        - files: List of files to upload
        - notes: Optional notes (optional)
        """
        serializer = DocumentUploadSerializer(
            data=request.data, 
            context={'request': request}
        )
        
        if not serializer.is_valid():
            return Response(
                {
                    'success': False,
                    'message': _('Invalid data provided'),
                    'errors': serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        validated_data = serializer.validated_data
        document_request_id = validated_data['document_request_id']
        files = validated_data['files']
        notes = validated_data.get('notes', '')

        try:
            with transaction.atomic():
                # Get the document request object
                try:
                    document_request = DocumentRequest.objects.get(id=document_request_id)
                except DocumentRequest.DoesNotExist:
                    return Response(
                        {
                            'success': False,
                            'message': _('Document request not found'),
                            'error': f'No DocumentRequest found with ID: {document_request_id}'
                        },
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                
                # For testing - use a default user if not authenticated
                user = request.user if request.user.is_authenticated else None
                if not user:
                    # Get first user for testing purposes
                    from django.contrib.auth import get_user_model
                    User = get_user_model()
                    # For testing purpose its getting the first user
                    user = User.objects.first()
                
                # Create DocumentRecieved instance
                document_received = DocumentRecieved.objects.create(
                    document_request=document_request,
                    uploaded_by=user,
                    status='pending'
                )

                # Create DocumentFile instances for each uploaded file
                document_files = []
                for file in files:
                    document_file = DocumentFile.objects.create(
                        document_recieved=document_received,
                        document_file=file,
                        uploaded_by=user
                    )
                    document_files.append(document_file)

                # Serialize the response data
                document_received_serializer = DocumentRecievedSerializer(document_received)
                document_files_serializer = DocumentFileSerializer(document_files, many=True)
                
                return Response({
                    'success': True,
                    'message': _('Documents uploaded successfully'),
                    'data': {
                        'document_received': document_received_serializer.data,
                        'document_files': document_files_serializer.data,
                        'files_count': len(document_files),
                        'notes': notes
                    }
                }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {
                    'success': False,
                    'message': _('Failed to upload documents'),
                    'error': str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'], url_path='my-documents')
    def my_documents(self, request):
        """Get current user's uploaded documents"""
        documents = self.get_queryset().order_by('-document_upload_date')
        serializer = DocumentRecievedSerializer(documents, many=True)
        
        return Response({
            'success': True,
            'message': _('Documents retrieved successfully'),
            'data': serializer.data,
            'count': documents.count()
        })

    @action(detail=True, methods=['get'], url_path='files')
    def get_document_files(self, request, pk=None):
        """Get files for a specific document received"""
        document_received = self.get_object()
        files = DocumentFile.objects.filter(document_recieved=document_received)
        serializer = DocumentFileSerializer(files, many=True)
        
        return Response({
            'success': True,
            'message': _('Document files retrieved successfully'),
            'data': serializer.data,
            'count': files.count()
        })