from rest_framework import viewsets,status
from core_hr.serializers import DocumentRecievedSerializer
from core_hr.models import DocumentRecieved
from audit.utils import AuditLogMixin
from rest_framework.decorators import action
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from django.utils import timezone
from django.core.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated,AllowAny


class DocumentRecievedViewset(AuditLogMixin,viewsets.ModelViewSet):
    """Viewset for document recieved"""

    permission_classes=[AllowAny]

    def get_queryset(self):
        return DocumentRecieved.objects.all()
    @action(detail=False,methods=['get'],url_path='fetch-all-documents-recieved')
    def fetch_documents_recieved(self,request):
        """Fetch all documents recieved"""
        try:
            queryset=self.get_queryset()
            serializer=DocumentRecievedSerializer(queryset,many=True)

            self.log_action(
                request=request,
                action='READ',
                model_name='DocumentRecieved',
                record_id='all'
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error":f"Failed to fetch documents:{str(e)}"},
                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['patch'], url_path='approve')
    def approve_document_recieved(self, request, pk=None):
        """Approve documents submission"""
        try:

            document_recieved = get_object_or_404(DocumentRecieved, pk=pk)

            if document_recieved.status != 'pending':
                return Response({"error": "Only pending requests can be approved"},
                                status=status.HTTP_400_BAD_REQUEST)
            
            # Update fields
            document_recieved.status = 'approved'
            document_recieved.approved_by = request.user if request.user.is_authenticated else None
            document_recieved.approved_at = timezone.now()
            
            # Validate before saving
            document_recieved.full_clean()
            document_recieved.save()

            serializer = DocumentRecievedSerializer(document_recieved)
            return Response({
                "message": "Document Approved Successfully",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({"error": str(e)}, 
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            # Log the actual error to help debug
            print(f"Error in approve_document_recieved: {str(e)}")
            return Response({"error": "An error occurred while approving the document"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=['patch'],url_path='reject')
    def reject_document_recieved(self,request,pk=None):
        """Reject documents submission"""
        try:
            document_recieved=get_object_or_404(DocumentRecieved,pk=pk)
            if document_recieved.status != "pending":
                return Response({"error":"Only pending request can be reject"})
            
            document_recieved.status='reject'
            document_recieved.save()

            serializer=DocumentRecievedSerializer(document_recieved)
            return Response({
                "message":"Document rejected",
                "data":serializer.data
            })
        except ValidationError as e:
            return Response({"error": str(e)}, 
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "An error occurred while rejecting the document"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
        # if rejected it will send notification again to submit
        # will be implemented tomorrow (10/07/25)

    @action(detail=True, methods=['patch'], url_path='reverse')
    def reverse_document_recieved(self, request, pk=None):
        """Reverse documents submission"""
        try:
            document_recieved = get_object_or_404(DocumentRecieved, pk=pk)
        
            if document_recieved.status not in ['approved', 'rejected']:
                return Response({"error": "Only approved or rejected documents can be reversed"}, 
                                status=status.HTTP_400_BAD_REQUEST)
            previous_status = document_recieved.status
            document_recieved.status = 'pending'
            document_recieved.save()

            serializer = DocumentRecievedSerializer(document_recieved)
            
            return Response({
                "message": f"Document {previous_status} status reversed to pending successfully",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({"error": str(e)}, 
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "An error occurred while reversing the document status"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)