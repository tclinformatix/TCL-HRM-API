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
from utils.services.email.automated_email_service import AutomatedEmailService
from notification.utils.service import NotificationService
from notification.models import Notification
from authentication.models import HRMUser
from django.db import transaction
from employee.models import EmployeeContactInformation
import logging



class DocumentRecievedViewset(AuditLogMixin,viewsets.ModelViewSet):
    """Viewset for document recieved"""

    permission_classes=[IsAuthenticated]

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
            
            with transaction.atomic():
                # Update fields
                document_recieved.status = 'approved'
                document_recieved.approved_by = request.user
                document_recieved.approved_at = timezone.now()
                
                # Validate before saving
                document_recieved.full_clean()
                document_recieved.save()

                # Create notification for the uploader
                notification = Notification.objects.create(
                    title=f"Document Approved: {document_recieved.document_request.document_type}",
                    description=f"Your uploaded document has been approved by {request.user.username}",
                    notification_type='success'
                )

                # Send notification and email
                service = NotificationService()
                try:
                    uploader = document_recieved.uploaded_by
                    
                    # Send in-app notification
                    service.send_to_user(notification, uploader)
                    
                    # Send email notification
                    try:
                        # Get uploader's employee contact info
                        if hasattr(uploader, 'employee_profile') and uploader.employee_profile:
                            employee = uploader.employee_profile
                        else:
                            employee = uploader.employee_profile
                            
                        contact_info = EmployeeContactInformation.objects.get(employee_id=employee)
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
                            'requester_name': employee.employee_first_name,
                            'document_type': document_recieved.document_request.document_type.document_type_name,
                            'request_id': document_recieved.document_request.id,
                            'approved_by': request.user.username,
                            'approved_at': document_recieved.approved_at.strftime('%Y-%m-%d %H:%M'),
                            'document_purpose': document_recieved.document_request.purpose,
                            'submission_deadline': document_recieved.document_request.submission_deadline,
                            'request_description': document_recieved.document_request.request_description or 'No description provided'
                        }
                        
                        success, message, log_id = AutomatedEmailService.send_email(
                            to_emails=emails_to_send,
                            subject=f"Document Approved: {document_recieved.document_request.document_type}",
                            # text_content=f"""
                            #     Hello {employee.employee_first_name},

                            #     Great news! Your uploaded document has been approved.

                            #     Document Details:
                            #     - Document Type: {document_recieved.document_request.document_type.document_type_name}
                            #     - Request ID: {document_recieved.document_request.id}
                            #     - Purpose: {document_recieved.document_request.purpose}
                            #     - Approved by: {request.user.username}
                            #     - Approved on: {document_recieved.approved_at.strftime('%Y-%m-%d at %H:%M')}

                            #     Your document upload has been successfully processed and approved. No further action is required from your side.

                            #     If you have any questions, please contact the HR department.

                            #     Best regards,
                            #     HRM System
                            # """,
                            purpose='notification',
                            template_name='document_approval',
                            context_data=email_context
                        )
                        
                        if not success:
                            logging.getLogger('document_approval').warning(
                                f"Failed to send approval email for document {document_recieved.id}: {message}"
                            )
                    
                except Exception as e:
                    logging.getLogger('document_approval').error(
                        f"Failed to send notification for approved document {document_recieved.id}: {e}"
                    )

            serializer = DocumentRecievedSerializer(document_recieved)
            return Response({
                "message": "Document Approved Successfully",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({"error": str(e)}, 
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logging.getLogger('document_approval').error(f"Error in approve_document_recieved: {str(e)}")
            return Response({"error": "An error occurred while approving the document"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=['patch'], url_path='reject')
    def reject_document_recieved(self, request, pk=None):
        """Reject documents submission"""
        try:
            document_recieved = get_object_or_404(DocumentRecieved, pk=pk)

            if document_recieved.status != 'pending':
                return Response({"error": "Only pending requests can be rejected"},
                                status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Update fields
                document_recieved.status = 'rejected'
                document_recieved.rejected_by = request.user
                document_recieved.rejected_at = timezone.now()
                
                # Get rejection reason from request data
                rejection_reason = request.data.get('rejection_reason', 'No specific reason provided')
                document_recieved.rejection_reason = rejection_reason
                
                # Validate before saving
                document_recieved.full_clean()
                document_recieved.save()

                # Create notification for the uploader
                notification = Notification.objects.create(
                    title=f"Document Rejected: {document_recieved.document_request.document_type}",
                    description=f"Your uploaded document has been rejected by {request.user.username}. Please review and resubmit.",
                    notification_type='warning'
                )

                # Send notification and email
                service = NotificationService()
                try:
                    uploader = document_recieved.uploaded_by
                    
                    # Send in-app notification
                    service.send_to_user(notification, uploader)
                    
                    # Send email notification
                    try:
                        # Get uploader's employee contact info
                        if hasattr(uploader, 'employee_profile') and uploader.employee_profile:
                            employee = uploader.employee_profile
                        else:
                            employee = uploader.employee_profile
                            
                        contact_info = EmployeeContactInformation.objects.get(employee_id=employee)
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
                            'uploader_name': employee.employee_first_name,
                            'document_type': document_recieved.document_request.document_type.document_type_name,
                            'request_id': document_recieved.document_request.id,
                            'rejected_by': request.user.username,
                            'rejected_at': document_recieved.rejected_at.strftime('%Y-%m-%d %H:%M'),
                            'document_purpose': document_recieved.document_request.purpose,
                            'submission_deadline': document_recieved.document_request.submission_deadline,
                            'request_description': document_recieved.document_request.request_description or 'No description provided',
                            'rejection_reason': rejection_reason
                        }
                        
                        success, message, log_id = AutomatedEmailService.send_email(
                            to_emails=emails_to_send,
                            subject=f"Document Rejected: {document_recieved.document_request.document_type} - Action Required",
                            text_content=f"""
                                        Hello {employee.employee_first_name},

                                        Unfortunately, your uploaded document has been rejected and requires your attention.

                                        Document Details:
                                        - Document Type: {document_recieved.document_request.document_type.document_type_name}
                                        - Request ID: {document_recieved.document_request.id}
                                        - Purpose: {document_recieved.document_request.purpose}
                                        - Rejected by: {request.user.username}
                                        - Rejected on: {document_recieved.rejected_at.strftime('%Y-%m-%d at %H:%M')}

                                        Reason for Rejection:
                                        {rejection_reason}

                                        NEXT STEPS:
                                        Please review the rejection reason above and make necessary corrections. You will need to REUPLOAD your documents once the issues have been addressed.

                                        If you need clarification about the rejection reason, please contact the HR department or the person who rejected your submission.

                                        Thank you for your cooperation.

                                        Best regards,
                                        HRM System
                            """,
                            purpose='notification',
                            template_name='document_rejected',
                            context_data=email_context
                        )
                        
                        if not success:
                            logging.getLogger('document_rejection').warning(
                                f"Failed to send rejection email for document {document_recieved.id}: {message}"
                            )
                    
                except Exception as e:
                    logging.getLogger('document_rejection').error(
                        f"Failed to send notification to uploader for rejected document {document_recieved.id}: {e}"
                    )

            serializer = DocumentRecievedSerializer(document_recieved)
            return Response({
                "message": "Document Rejected Successfully. User has been notified to reupload.",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({"error": str(e)}, 
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logging.getLogger('document_rejection').error(f"Error in reject_document_recieved: {str(e)}")
            return Response({"error": "An error occurred while rejecting the document"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
            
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
        
