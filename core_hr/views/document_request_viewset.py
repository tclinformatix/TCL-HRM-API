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

        """
          For single employee
            {
                "requester": 0c21cb0c-9d28-47c9-9dcf-c1d0460864d1,
                "document_type": 1,
                "document_category": 2,
                "assigned_to": "TCL10097",
                "request_description": "Generate monthly sales report",
                "purpose": "Management review",
                "priority": "medium",
                "submission_deadline": "2025-07-18T12:00:00Z"
            }
        """

        """
         For multiple users, expects a list
         {
                "requester": 0c21cb0c-9d28-47c9-9dcf-c1d0460864d1,
                "document_type": 1,
                "document_category": 2,
                "assigned_to": ["TCL10097","TCL10033"],
                "request_description": "Generate monthly sales report",
                "purpose": "Management review",
                "priority": "medium",
                "submission_deadline": "2025-07-18T12:00:00Z"
            }
        """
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
                
                # Send notification and email to assignees
                service = NotificationService()
                
                # Get assigned employees from the serializer
                assigned_employees = getattr(document_request, '_assigned_employees', [])
                assigned_employee_ids = getattr(document_request, '_assigned_employee_ids', [])
                
                # If no multiple assignments but single assignment exists, handle it
                if not assigned_employees and document_request.assigned_to:
                    assigned_employees = [document_request.assigned_to]
                    assigned_employee_ids = [document_request.assigned_to.employee_id]
                
                if assigned_employees:
                    # Ensure we have matching employees and IDs
                    if len(assigned_employees) != len(assigned_employee_ids):
                        logging.getLogger('document_request').warning(
                            f"Mismatch between assigned employees and IDs for document request {document_request.id}"
                        )
                        # Use the shorter list to avoid index errors
                        min_length = min(len(assigned_employees), len(assigned_employee_ids))
                        assigned_employees = assigned_employees[:min_length]
                        assigned_employee_ids = assigned_employee_ids[:min_length]
                    
                    for i, assigned_user in enumerate(assigned_employees):
                        assigned_user_id = assigned_employee_ids[i]
                        try:
                            if assigned_user.user_account:
                                # Send in-app notification
                                service.send_to_user(notification, assigned_user.user_account)
                                
                                # Send email notification
                                try:
                                    contact_info = EmployeeContactInformation.objects.get(employee_id=assigned_user)
                                    emails_to_send = []
                                    
                                    # Add personal email (required field)
                                    if contact_info.employee_personal_email:
                                        emails_to_send.append(contact_info.employee_personal_email)
                                    
                                    # Add office email if exists (optional field)
                                    if contact_info.employee_office_email:
                                        emails_to_send.append(contact_info.employee_office_email)
                                        
                                except EmployeeContactInformation.DoesNotExist:
                                    emails_to_send = []
                                    logging.getLogger('document_request').warning(
                                        f"Contact information not found for employee {assigned_user_id}"
                                    )
                                    
                                if emails_to_send:
                                    # Create assignee names list for email context
                                    all_assignee_names = [emp.employee_first_name for emp in assigned_employees]
                                    
                                    email_context = {
                                        'assigned_user_name': assigned_user.employee_first_name,
                                        'requester_name': document_request.requester.username,
                                        'document_type': document_request.document_type.document_type_name,
                                        'priority': document_request.priority,
                                        'purpose': document_request.purpose,
                                        'request_description': document_request.request_description or 'No description provided',
                                        'submission_deadline': document_request.submission_deadline,
                                        'request_id': document_request.id,
                                        'all_assignees': ', '.join(all_assignee_names),
                                        'is_multiple_assignees': len(assigned_employees) > 1
                                    }
                                    
                                    # Adjust email content for multiple assignees
                                    if len(assigned_employees) > 1:
                                        email_subject = f"New Document Request Assigned (Team Assignment): {document_request.document_type}"
                                        team_info = f"\n\nThis request has been assigned to multiple team members: {', '.join(all_assignee_names)}"
                                    else:
                                        email_subject = f"New Document Request Assigned: {document_request.document_type}"
                                        team_info = ""
                                    
                                    text_content = f"""
                                                Hello {assigned_user.employee_first_name},

                                                A new document request has been assigned to you.

                                                Details:
                                                - Requested by: {document_request.requester.username}
                                                - Document Type: {document_request.document_type.document_type_name}
                                                - Priority: {document_request.priority.upper()}
                                                - Purpose: {document_request.purpose}
                                                - Description: {document_request.request_description or 'No description provided'}
                                                - Deadline: {document_request.submission_deadline or 'Not specified'}{team_info}

                                                Please log in to the system to review and process this request.
    """
                                    
                                    success, message, log_id = AutomatedEmailService.send_email(
                                        to_emails=emails_to_send,
                                        subject=email_subject,
                                        text_content=text_content,
                                        purpose='notification',
                                        template_name='document_request_email_notifications',
                                        context_data=email_context
                                    )
                                    
                                    if not success:
                                        # Log email failure but don't fail the whole request
                                        logging.getLogger('document_request').warning(
                                            f"Failed to send email to {assigned_user_id} for document request {document_request.id}: {message}"
                                        )
                                    else:
                                        logging.getLogger('document_request').info(
                                            f"Email sent successfully to {assigned_user_id} for document request {document_request.id}"
                                        )
                                else:
                                    logging.getLogger('document_request').warning(
                                        f"No email addresses found for employee {assigned_user_id}"
                                    )
                                    
                        except Exception as e:
                            # Log error but continue with other assignees
                            logging.getLogger('document_request').error(
                                f"Failed to send notification to {assigned_user_id} for document request {document_request.id}: {e}"
                            )
                            continue
                            
                else:
                    # Handle case where no assignees are provided
                    logging.getLogger('document_request').info(
                        f"Document request {document_request.id} created without assignees"
                    )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            
        else:
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        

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

   
