import os

from django.db import transaction
from django.db.models import Q, Count, Avg, Prefetch
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser


from core_hr.models import Notice, NoticeRecipient, NoticeAttachment, NoticeReadStatus, NoticeStatistics
from core_hr.serializers import (
    NoticeSerializer, NoticeCreateSerializer, NoticeListSerializer,
    NoticeUpdateSerializer, NoticePublishSerializer, NoticeAttachmentSerializer,
    NoticeRecipientSerializer, NoticeReadStatusSerializer, NoticeStatsSerializer, 
    NoticePDFExportSerializer, NoticeRecipientSummarySerializer, NoticeBulkActionSerializer,
    NoticeRecipientUpdateSerializer
)
from audit.utils import AuditLogMixin
from core_hr.utils.notice_analytics import NoticeAnalytics
from business_company.models import Company, CompanyDepartment, CompanyLocation
from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from utils.storage_helpers import delete_field_file, field_file_exists

class NoticeViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing notices with comprehensive CRUD operations and audit logging.
    Aligned with the provided model structure.
    """
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    serializer_class = NoticeSerializer

    def get_queryset(self):
        """Get optimized queryset with prefetched relations"""
        return Notice.objects.select_related(
            'company', 'department', 'created_by', 'published_by', 'statistics'
        ).prefetch_related(
            'recipients',
            'recipients__recipient_company',
            'recipients__recipient_department', 
            'recipients__recipient_company_location',
            'recipients__employee',
            'attachments',
            Prefetch('read_statuses', queryset=NoticeReadStatus.objects.select_related('user'))
        )
    
    @action(detail=False, methods=['get'])
    def fetch_all_notices(self, request):
        """Fetch all notices with filtering and pagination"""    
        # try:
        queryset = self.get_queryset()
        
        # Filter by company
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        
        # Filter by department
        department_id = request.query_params.get('department_id')
        if department_id:
            queryset = queryset.filter(
                Q(department_id=department_id) |
                Q(recipients__recipient_department=department_id)
            ).distinct()
        
        # Filter by location
        location_id = request.query_params.get('location_id')
        if location_id:
            queryset = queryset.filter(
                recipients__recipient_company_location=location_id
            ).distinct()
        
        # Filter by status
        status_filter = request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        # Filter by recipient type
        recipient_type = request.query_params.get('recipient_type')
        if recipient_type:
            queryset = queryset.filter(recipients__recipient_type=recipient_type).distinct()
        
        # Filter by date range
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(created_at__date__gte=start_date)
        if end_date:
            queryset = queryset.filter(created_at__date__lte=end_date)
        
        # Search functionality
        search = request.query_params.get('search')
        if search:
            queryset = queryset.filter(
                Q(title__icontains=search) |
                Q(content__icontains=search) |
                Q(reference_number__icontains=search)
            )
        
        # Ordering
        ordering = request.query_params.get('ordering', '-created_at')
        queryset = queryset.order_by(ordering)
        
        # Add annotation for counts (for performance)
        queryset = queryset.annotate(
            attachments_count=Count('attachments', distinct=True),
            read_statuses_count=Count('read_statuses', distinct=True),
        )
        
        # Pagination
        page = int(request.query_params.get('page', 1))
        page_size = int(request.query_params.get('page_size', 20))
        start = (page - 1) * page_size
        end = start + page_size
        
        total_count = queryset.count()
        notices = queryset[start:end]
        
        serializer = NoticeListSerializer(notices, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            model_name='Notice',
            action='READ',
            record_id='list',
            operation='Fetched all notices based on filters',
        )
        
        return Response({
            'results': serializer.data,
            'count': total_count,
            'page': page,
            'page_size': page_size,
            'total_pages': (total_count + page_size - 1) // page_size
        }, status=status.HTTP_200_OK)
        
        # except Exception as e:
        #     return Response(
        #         {"error": f"Failed to fetch notices: {str(e)}"},
        #         status=status.HTTP_500_INTERNAL_SERVER_ERROR
        #     )
    
    @action(detail=True, methods=['get'])
    def fetch_notice(self, request, pk=None):
        """Fetch a single notice with all details"""
        try:
            notice = get_object_or_404(self.get_queryset(), pk=pk)
            serializer = NoticeSerializer(notice)
            print(f"Summary: {notice.get_recipient_summary()}")
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Notice',
                record_id=str(pk)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Notice not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['post'])
    def create_notice(self, request):
        """Create a new notice with recipients and attachments"""
        
        # try:
        with transaction.atomic():
            serializer=NoticeCreateSerializer(
                data=request.data,
                context={'request': request}
            )
            
            if serializer.is_valid():
                # set created_by
                serializer.validated_data['created_by'] = request.user
                notice = serializer.save()
                
                print(f"Notice Recipients: {notice.get_all_recipient_users()}")
                
                # Handle recipients
                notice_recipients=NoticeRecipient.objects.get(notice=notice)
                for recipient in notice.get_all_recipient_users():
                    # add recipients to notice_recipients
                    notice_recipients.employee.add(recipient)
                    notice_recipients.save()
                
                if notice.status == 'PUBLISHED':
                    self._create_read_statuses(notice)
                
                # Log the create action
                # try:
                self.log_action(
                    request=request,
                    model_name='Notice',
                    action='CREATE',
                    record_id=str(notice.id),
                    changes={
                        **NoticeSerializer(notice).data,
                        'recipients_summary': notice.get_recipient_summary()
                    },
                    operation='Created a new notice'
                )
                # except Exception as e:
                #     print(f"Failed to log create action: {str(e)}")
                #     pass
                
                return Response(
                    NoticeSerializer(notice).data,
                    status=status.HTTP_201_CREATED
                )
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                
        # except Exception as e:
        #     return Response(
        #         {"error": f"Failed to create notice: {str(e)}"},
        #         status=status.HTTP_500_INTERNAL_SERVER_ERROR
        #     )

    @action(detail=True, methods=['put'])
    def update_notice(self, request, pk=None):
        """Update a notice (only draft notices can be updated)"""
        try:
            notice = get_object_or_404(Notice, pk=pk)
        except Notice.DoesNotExist:
            return Response(
                {"error": "Notice with this key was not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        if not notice.can_be_edited():
            return Response(
                {"error": "Only draft notices can be updated!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        # Get old data for change tracking
        old_data = NoticeSerializer(notice).data
        
        with transaction.atomic():
            # Update the notice
            serializer=NoticeUpdateSerializer(
                notice,
                data=request.data,
                context={'request': request}
            )
            if serializer.is_valid():
                serializer.save()
                
                notice.refresh_from_db()
                
                new_data = NoticeSerializer(notice).data
                changes=self._get_changes(old_data, new_data)
                
                self.log_action(
                    request=request,
                    model_name='Notice',
                    action='UPDATE',
                    record_id=str(notice.pk),
                    changes=changes,
                    operation='Updated a notice'
                )
                return Response(
                    NoticeSerializer(notice).data,
                    status=status.HTTP_200_OK
                )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['patch'])
    def publish_notice(self, request, pk=None):
        """Publish a notice (only draft notices can be published) and create read statuses for all affected users"""
        try:
            notice = get_object_or_404(Notice, pk=pk)
        except Notice.DoesNotExist:
            return Response(
                {"error": "Notice with this key was not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        if not notice.can_be_edited():
            return Response(
                {"error": "Notice is already published!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        old_status = notice.status
        with transaction.atomic():
            notice._just_published = True
            notice.publish(request.user)
            
            # Create read statuses for all recipients
            created_count = self._create_read_statuses(notice)

            # Update statistics
            if hasattr(notice, 'statistics'):
                notice.statistics.update_statistics()
            
            # Log the publish action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='Notice',
                record_id=str(notice.pk),
                changes={
                        'status': {'old': old_status, 'new': 'PUBLISHED'},
                        'published_at': notice.published_at.isoformat(),
                        'published_by': request.user.id,
                        'action': 'PUBLISHED',
                        'recipients_created': created_count
                    },
                operation='Published a notice and created read statuses'
            )
            
            return Response(
                    {
                        "message": "Notice published successfully",
                        "notice": NoticeSerializer(notice).data,
                        "recipients_notified": created_count
                    },
                    status=status.HTTP_200_OK
                )
    
    @action(detail=True,methods=['delete'])
    def delete_notice(self, request, pk=None):
        '''Delete a notice (only draft notices can be deleted) along with its recipients and attachments and also read statuses'''
        try:
            notice = get_object_or_404(Notice, pk=pk)
        except Notice.DoesNotExist:
            return Response(
                {"error": "Notice with this key was not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        if not notice.can_be_deleted():
            return Response(
                {"error": "Only draft notices can be deleted!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        notice_data = NoticeSerializer(notice).data
        
        # get all related recipients and attachments
        recipients = notice.recipients.all()
        attachments=notice.attachments.all()
        
        with transaction.atomic():
            # Delete attachments with their files
            if attachments.exists():
                for attachment in attachments:
                    if attachment.file and field_file_exists(attachment.file):
                        delete_field_file(attachment.file)
                    attachment.delete()
            # Delete recipients
            if recipients.exists():
                recipients.delete()
            # Delete read statuses
            NoticeReadStatus.objects.filter(notice=notice).delete()
            # Delete the notice itself
            notice.delete()
            
            # Log the delete action
            self.log_action(
                request=request,
                model_name='Notice',
                action='DELETE',
                record_id=str(pk),
                changes=notice_data,
                operation='Deleted a notice along with its recipients and attachments'
            )
            return Response(
                {"message": "Notice deleted successfully"},
                status=status.HTTP_204_NO_CONTENT
            )
    
    @action(detail=True, methods=['post'])
    def add_attachment(self, request, pk=None):
        """Add an attachment to a notice"""
        try:
            notice = get_object_or_404(Notice, pk=pk)
        except Notice.DoesNotExist:
            return Response(
                {"error": "Notice with this key was not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        if not notice.can_be_edited():
            return Response(
                {"error": "You can only add attachments to draft notices!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        files=request.FILES.getlist('files')
        if not files:
            return Response(
                {"error": "No files provided"},
                status=status.HTTP_400_BAD_REQUEST
            )
        attachments = []
        with transaction.atomic():
            for file in files:
                print(f"Adding file: {file.name} to notice {notice.pk}")
                # try:
                attachment = NoticeAttachment.objects.create(
                    notice=notice,
                    file=file,
                    uploaded_by=request.user
                )
                attachment.save()
                attachments.append(attachment)
                # except Exception as e:
                #     return Response(
                #         {"error": f"Failed to create attachment: {str(e)}"},
                #         status=status.HTTP_500_INTERNAL_SERVER_ERROR
                #     )
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='NoticeAttachment',
                    record_id=str(pk),
                    changes={
                        'file_count': len(files),
                        'filenames': [f.name for f in files]
                    },
                    operation='Added attachments to a notice'
                )
                
            return Response(
            {
                    "message": f"Successfully added {len(attachments)} attachments",
                    "attachments": NoticeAttachmentSerializer(attachments, many=True).data
                },
                status=status.HTTP_201_CREATED
            )
        return Response(
            {"error": "Failed to add attachments"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )
    
    @action(detail=True, methods=['delete'])
    def remove_attachment(self, request, pk=None ,attachment_id=None):
        '''Remove an attachment from a notice'''
        try:
            notice = get_object_or_404(Notice, pk=pk)
        except Notice.DoesNotExist:
            return Response(
                {"error": "Notice with this key was not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        try:
            attachment = NoticeAttachment.objects.get(pk=attachment_id, notice=notice)
        except NoticeAttachment.DoesNotExist:
            return Response(
                {"error": "Attachment with this key was not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        if attachment.file and field_file_exists(attachment.file):
            # Delete attachment file from storage and record of it
            delete_field_file(attachment.file)
            attachment.delete()
            self.log_action(
                request=request,
                action='DELETE',
                model_name='NoticeAttachment',
                record_id=str(attachment.pk),
                changes={
                    'notice': notice.pk,
                    'attachment_id': attachment.pk,
                    'filename': attachment.file.name
                },
                operation='Removed an attachment from a notice'
            )
            return Response(
                {"message": "Attachment removed successfully"},
                status=status.HTTP_204_NO_CONTENT
            )
        return Response(
            {"error": "Attachment file not found"},
            status=status.HTTP_404_NOT_FOUND
        )
    
    @action(detail=True,methods=['post'])
    def mark_as_read(self,request,pk=None):
        notice=get_object_or_404(Notice,pk=pk)
        # Get current user
        hrm_user=HRMUser.objects.get(user=request.user)
        
        read_status=NoticeReadStatus.objects.get(notice=notice,user=hrm_user)
        
        if not read_status.is_read:
            read_status.mark_as_read()
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='NoticeReadStatus',
                record_id=str(read_status.pk),
                changes={'is_read': read_status.is_read},
            )
            return Response(
                {
                    "message": "Notice marked as read",
                    "read_status": NoticeReadStatusSerializer(read_status).data
                },
                status=status.HTTP_200_OK
            )
        else:
             return Response(
                {
                    "message": "Notice was already read",
                    "read_status": NoticeReadStatusSerializer(read_status).data
                },
                status=status.HTTP_200_OK
            )
        
    @action(detail=False,methods=['get'])
    def my_notices(self,request):
        '''Get notices for the current user'''
        hrm_user=HRMUser.objects.get(id=request.user.id)
        
        # Get notices for this user using the notice manager
        notices = Notice.manager.for_user(hrm_user).filter(
            status='PUBLISHED'
        ).select_related(
            'company', 'department', 'created_by', 'statistics'
        ).prefetch_related(
            'attachments'
        ).order_by('-created_at')
        
        # Add read status information efficiently
        read_statuses = {
            rs.notice_id: rs for rs in 
            NoticeReadStatus.objects.filter(
                notice__in=notices,
                user=hrm_user
            ).select_related('notice')
        }
        notices_data = []
        for notice in notices:
            notice_data = NoticeSerializer(notice).data
            read_status = read_statuses.get(notice.id)
            
            if read_status:
                notice_data['is_read'] = read_status.is_read
                notice_data['read_at'] = read_status.read_at
            else:
                notice_data['is_read'] = False
                notice_data['read_at'] = None
            
            notices_data.append(notice_data)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='Notice',
            record_id='my_notices',
            changes={'user_id': hrm_user.id}
        )
        
        return Response(notices_data, status=status.HTTP_200_OK)

    
    @action(detail=False, methods=['get'])
    def statistics(self, request):
        """Fetch statistics for notices"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "Company ID is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            department_id = request.query_params.get('department_id')
            days=request.query_params.get('days')
            
            notice_id=request.query_params.get('notice_id')
            
            # Date Range
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            date_range = (start_date, end_date) if start_date and end_date else None

            notice_stats=NoticeAnalytics.generate_notice_statistics(
                company_id=company_id,department_id=department_id,date_range=date_range
            )
            department_wise_report=NoticeAnalytics.generate_department_wise_report(
                company_id=company_id
            )
            user_engagment_report=NoticeAnalytics.generate_user_engagement_report(
                company_id=company_id,days=days if days else 30
            )
            recipient_type_analysis=NoticeAnalytics.generate_recipient_type_analysis(
                company_id=company_id,days=days if days else 30
            )
            notice_performance_report=NoticeAnalytics.generate_notice_performance_report(
                notice_id=notice_id
            )
            
            
            # Log their read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Notice',
                record_id='ALL',
                operation="Notice Statistics Analysis"
            )
            return Response(data={
                'notice_stats':notice_stats,
                'department_wise_report':department_wise_report,
                'user_engagment_report':user_engagment_report,
                'recipient_type_analysis':recipient_type_analysis,
                'notice_performance_report':notice_performance_report
                },status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch statistics: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['post'])
    def bulk_action(self,request):
        '''Perform bulk action on notices'''
        
        company_id=request.data.get('company_id')
        
        if company_id is None:
            return Response({"error": "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        serializer=NoticeBulkActionSerializer(data=request.data)
        
        if serializer.is_valid():
            notice_ids=serializer.validated_data['notice_ids']
            action_type=serializer.validated_data['action']
            
            notices=Notice.objects.filter(id__in=notice_ids)
            results=[]
            
            with transaction.atomic():
                for notice in notices:
                    if action_type=='publish':
                        if notice.status=='DRAFT':
                            notice._just_published=True
                            notice.publish(request.user)
                            self._create_read_statuses(notice=notice)
                            results.append({'reference_no': notice.reference_number, 'status': 'published'})
                        else:
                            results.append({'reference_no': notice.reference_number, 'status': 'already published'})
                    
                    elif action_type=='delete':
                        if notice.can_be_deleted():
                            
                            # get all related recipients and attachments
                            recipients = notice.recipients.all()
                            attachments=notice.attachments.all()
                            
                            with transaction.atomic():
                                # Delete attachments with their files
                                if attachments.exists():
                                    for attachment in attachments:
                                        if attachment.file and field_file_exists(attachment.file):
                                            delete_field_file(attachment.file)
                                        attachment.delete()
                                # Delete recipients
                                if recipients.exists():
                                    recipients.delete()
                                # Delete read statuses
                                NoticeReadStatus.objects.filter(notice=notice).delete()
                                # Delete the notice itself
                                deleting_notice_ref_no=notice.reference_number
                                notice.delete()
                                results.append({'reference_no': deleting_notice_ref_no, 'status': 'deleted'})
                
                if action_type=='publish':
                    action='UPDATE'
                if action_type=='delete':
                    action='DELETE'
                    
                self.log_action(
                    request=request,
                    action=action,
                    model_name='Notice',
                    record_id=f"{', '.join([result['reference_no'] for result in results])}",
                    operation=f"{action}D {len(notices)} - Reference No's: {', '.join([result['reference_no'] for result in results])}",
                )
                return Response({
                    'message': f'Bulk {action_type} completed',
                    'results': results
                }, status=status.HTTP_200_OK)
            
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                            
        

    
    def _create_read_statuses(self, notice):
        """Create read statuses for all affected users"""
        
        users= notice.get_all_recipient_users()
        
        # Get existing read statuses to avoid duplicates
        existing_users = set(
            notice.read_statuses.values_list('user__id', flat=True)
        )
        
        # Create read statuses for new users
        new_users = [
            user for user in users 
            if user.id not in existing_users
        ]
        if new_users:
            # Bulk create read statuses for better performance
            read_statuses = [
                NoticeReadStatus(notice=notice, user=user)
                for user in new_users
            ]
            NoticeReadStatus.objects.bulk_create(read_statuses)
        
        return len(new_users)
            