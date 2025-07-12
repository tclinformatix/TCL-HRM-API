from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from core_hr.models import DocumentRequest
from core_hr.serializers import DocumentRequestSerializer
from django.shortcuts import get_object_or_404
from django.utils import timezone
from datetime import timedelta
from django.db import transaction
from audit.utils import AuditLogMixin
from rest_framework.permissions import AllowAny
from notification.service import NotificationService
from notification.models import Notification



class DocumentRequestViewset(AuditLogMixin, viewsets.ModelViewSet):
    """Viewsets for HR to create, read, update, delete document requests"""
    permission_classes = [AllowAny]

    def get_queryset(self):
        return DocumentRequest.objects.select_related(
            'requester', 'document_type', 'document_category', 'assigned_to'
        ).prefetch_related('document_request_received')

    @action(detail=False, methods=['post'], url_path='create-document-request')
    def create_document_request(self, request):
        """Create document request"""
        serializer = DocumentRequestSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                document_request = serializer.save()
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='DocumentRequest',
                    record_id=str(document_request.id),
                    changes=serializer.data
                )


                notification = Notification.objects.create(
                        title=f"New Document Request: {document_request.document_type}",
                        description=f"A new document request has been created by {document_request.requester}",
                        notification_type='info'
                    )
                service=NotificationService()
                try:

                    if document_request.assigned_to:
                        service.send_to_user(notification, document_request.assigned_to)
                        return Response(f"Creation notification sent to assigned user for document request {document_request.id}")       
                except Exception as e:
                    return Response(f"Failed to send notification for document request {document_request.id}: {e}")
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['patch'], url_path='update-document-request')
    def update_document_request(self, request, pk=None):
        """Update an existing document request"""
        try:
            document_request = get_object_or_404(DocumentRequest, pk=pk)
            old_data = DocumentRequestSerializer(document_request).data
            
            serializer = DocumentRequestSerializer(document_request, data=request.data, partial=True)

            if serializer.is_valid():
                with transaction.atomic():
                    document_request = serializer.save()
                    new_data = DocumentRequestSerializer(document_request).data
                    changes = self._get_changes(old_data, new_data)
                    
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DocumentRequest',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'], url_path='delete-document-request')
    def delete_document_request(self, request, pk=None):
        """Delete an existing request"""
        try:
            document_request = get_object_or_404(DocumentRequest, pk=pk)

            if document_request.document_request_received.exists():
                return Response({
                    "error": "Cannot delete document request",
                    "message": "This document request has associated documents received",
                    "received_documents_count": document_request.document_request_received.count()
                }, status=status.HTTP_400_BAD_REQUEST)
            
            document_request_data = DocumentRequestSerializer(document_request).data
            
            with transaction.atomic():
                document_request.delete()
                
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='DocumentRequest',
                    record_id=str(pk),
                    changes=document_request_data
                )
            
            return Response({
                "message": f"Document request for {document_request.document_type.document_type_name} has been deleted successfully"
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'], url_path='fetch-all-document-request')
    def fetch_all_document_requests(self, request):
        """Fetch all document requests"""
        try:
            queryset = self.get_queryset()
            serializer = DocumentRequestSerializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='DocumentRequest',
                record_id='all',
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch document requests: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'], url_path='fetch-individual-document-request')
    def fetch_individual_document_request(self, request, pk=None):
        """Fetch individual document request"""
        try:
            document_request = get_object_or_404(DocumentRequest, pk=pk)
            serializer = DocumentRequestSerializer(document_request)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='DocumentRequest',
                record_id=str(pk)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Document Request not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

   
