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
from employee.models import EmployeeBasicInformation
from authentication.models import HRMUser
from utils.services.email.automated_email_service import AutomatedEmailService
import logging
from employee.models import EmployeeContactInformation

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

                # Create notification
                notification = Notification.objects.create(
                    title=f"New Document Request: {document_request.document_type}",
                    description=f"A new document request has been created by {document_request.requester}",
                    notification_type='info'
                )
                
                # Send notification and email
                service = NotificationService()
                try:
                    if document_request.assigned_to and document_request.assigned_to.user_account:
                        assigned_user = document_request.assigned_to.user_account
                        
                        # Send in-app notification
                        service.send_to_user(notification, assigned_user)
                        
                        # Send email notification
                        try:
                            contact_info = EmployeeContactInformation.objects.get(employee_id=document_request.assigned_to)
                            emails_to_send = []
                            
                            # Add personal email (required field)
                            if contact_info.employee_personal_email:
                                emails_to_send.append(contact_info.employee_personal_email)
                            
                            # Add office email if exists (optional field)
                            if contact_info.employee_office_email:
                                emails_to_send.append(contact_info.employee_office_email)
                                
                        except EmployeeContactInformation.DoesNotExist:
                            emails_to_send = []
                            
                        if emails_to_send:
                            email_context = {
                                'assigned_user_name': document_request.assigned_to.employee_first_name,
                                'requester_name': document_request.requester.username,
                                'document_type': document_request.document_type.document_type_name,
                                'priority': document_request.priority,
                                'purpose': document_request.purpose,
                                'request_description': document_request.request_description or 'No description provided',
                                'submission_deadline': document_request.submission_deadline,
                                'request_id': document_request.id
                            }
                            
                            success, message, log_id = AutomatedEmailService.send_email(
                                to_emails=emails_to_send,
                                subject=f"New Document Request Assigned: {document_request.document_type}",
                                text_content=f"""
                                                Hello {document_request.assigned_to.employee_first_name},

                                                A new document request has been assigned to you.

                                                Details:
                                                - Requested by: {document_request.requester.username}
                                                - Document Type: {document_request.document_type.document_type_name}
                                                - Priority: {document_request.priority.upper()}
                                                - Purpose: {document_request.purpose}
                                                - Description: {document_request.request_description or 'No description provided'}
                                                - Deadline: {document_request.submission_deadline or 'Not specified'}

                                                Please log in to the system to review and process this request.
                                                                                """,
                                purpose='notification',
                                template_name='document_request_email_notifications',
                                context_data=email_context
                            )
                            
                            if not success:
                                # Log email failure but don't fail the whole request
                                logging.getLogger('document_request').warning(
                                    f"Failed to send email for document request {document_request.id}: {message}"
                                )
                        
                        return Response(serializer.data, status=status.HTTP_201_CREATED)
                        
                except Exception as e:
                    # Log error but don't fail the request creation
                    logging.getLogger('document_request').error(
                        f"Failed to send notification for document request {document_request.id}: {e}"
                    )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
    
    @action(detail=True, methods=['patch'], url_path='update-document-request')
    def update_document_request(self, request, pk=None):
        """Update an existing document request"""
        try:
            document_request = get_object_or_404(DocumentRequest, pk=pk)
            old_data = DocumentRequestSerializer(document_request).data
            old_assigned_to = document_request.assigned_to
            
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
                    
                    # Send notification for any changes if someone is assigned
                    if document_request.assigned_to and changes:
                        # Create notification
                        notification = Notification.objects.create(
                            title=f"Document Request Updated: {document_request.document_type}",
                            description=f"A document request assigned to you has been updated",
                            notification_type='info'
                        )
                        
                        # Send notification and email
                        service = NotificationService()
                        try:
                            if document_request.assigned_to.user_account:
                                assigned_user = document_request.assigned_to.user_account
                                
                                # Send in-app notification
                                service.send_to_user(notification, assigned_user)
                                
                                # Send email notification
                                try:
                                    contact_info = EmployeeContactInformation.objects.get(employee_id=document_request.assigned_to)
                                    emails_to_send = []
                                    
                                    # Add personal email (required field)
                                    if contact_info.employee_personal_email:
                                        emails_to_send.append(contact_info.employee_personal_email)
                                    
                                    # Add office email if exists (optional field)
                                    if contact_info.employee_office_email:
                                        emails_to_send.append(contact_info.employee_office_email)
                                        
                                except EmployeeContactInformation.DoesNotExist:
                                    emails_to_send = []
                                    
                                if emails_to_send:
                                    
                                    email_context = {
                                        'assigned_user_name': document_request.assigned_to.employee_first_name,
                                        'requester_name': document_request.requester.username,
                                        'document_type': document_request.document_type.document_type_name,
                                        'priority': document_request.priority,
                                        'purpose': document_request.purpose,
                                        'request_description': document_request.request_description or 'No description provided',
                                        'submission_deadline': document_request.submission_deadline,
                                        'request_id': document_request.id
                                    }
                                    
                                    success, message, log_id = AutomatedEmailService.send_email(
                                        to_emails=emails_to_send,
                                        subject=f"Document Request Updated: {document_request.document_type}",
                                        text_content=f"""
                                            Hello {document_request.assigned_to.employee_first_name},

                                            A document request assigned to you has been updated. Please review the changes below:

                                            Current Details:
                                            - Requested by: {document_request.requester.username}
                                            - Document Type: {document_request.document_type.document_type_name}
                                            - Priority: {document_request.priority.upper()}
                                            - Purpose: {document_request.purpose}
                                            - Description: {document_request.request_description or 'No description provided'}
                                            - Deadline: {document_request.submission_deadline or 'Not specified'}

                                            Please log in to the system to review the updated request.


                                        """,
                                        purpose='notification',
                                        template_name='update_document_request_email_notifications',
                                        context_data=email_context
                                    )
                                    
                                    if not success:
                                        logging.getLogger('document_request').warning(
                                            f"Failed to send email for updated document request {document_request.id}: {message}"
                                        )
                                
                        except Exception as e:
                            logging.getLogger('document_request').error(
                                f"Failed to send notification for updated document request {document_request.id}: {e}"
                            )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
                    
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except DocumentRequest.DoesNotExist:
            return Response({"error": "Document request not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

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

   
