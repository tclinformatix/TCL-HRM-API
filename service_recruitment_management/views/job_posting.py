import os

from datetime import timezone
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction

from system_manager.utils.private_user_data import PrivateUserData
from audit.utils import AuditLogMixin
from ..models import *
from ..serializers import (
    JobPostingSerializer,
    JobPostingListSerializer,
    JobPostingDetailSerializer,
    JobPostingCreateSerializer,
    JobPostingPublishSerializer,
    JobPostingBulkDeleteSerializer,
    JobSpecificQuestionnaireSectionsCreateSerializer,
    JobSpecificQuestionnaireSectionsSerializer,
    QuestionSerializer,
    QuestionnaireListSerializer,
    JobQuestionnaireSectionPublishSerializer
)
from utils.storage_helpers import delete_field_file, field_file_exists


class JobPostingViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """
    Enhanced ViewSet for managing job postings with improved serializers
    and comprehensive audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self, request):
        """Return job postings filtered by the user's company."""
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return JobPosting.objects.filter(company__in=companies).order_by('-created_at')
    
    def get_serializer_class(self):
        """Return appropriate serializer class based on action."""
        action_serializers = {
            'fetch_all': JobPostingListSerializer,
            'fetch_all_published_jobs': JobPostingListSerializer,
            'fetch_all_unpublished_jobs': JobPostingListSerializer,
            'fetch_particular_job': JobPostingDetailSerializer,
            'create_job_posting': JobPostingCreateSerializer,
            'update_job_posting': JobPostingSerializer,
            'publish_job_posting': JobPostingPublishSerializer,
            'unpublish_job_posting': JobPostingPublishSerializer,
            'delete_job_posting': JobPostingBulkDeleteSerializer,
            'publish_question': JobQuestionnaireSectionPublishSerializer,
        }
        
        return action_serializers.get(self.action, JobPostingSerializer)
    
    def get_serializer_context(self):
        """Add additional context to serializer."""
        context = super().get_serializer_context()
        context.update({
            'action': getattr(self, 'action', None),
            'companies': PrivateUserData._get_user_company_and_location(self.request)[0] if hasattr(self, 'request') else []
        })
        return context
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all job postings for the user's company with optimized serialization."""
        try:
            queryset = self.get_queryset(request).select_related('company', 'department')
            
            # Add filtering capabilities
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            job_type_filter = request.query_params.get('job_type')
            if job_type_filter:
                queryset = queryset.filter(job_type=job_type_filter)
            
            serializer = self.get_serializer(queryset, many=True)
            
            # Log the read action with query info
            self.log_action(
                request=request,
                action='READ',
                model_name='JobPosting',
                record_id='all',
                changes={
                    'filters_applied': {
                        'status': status_filter,
                        'job_type': job_type_filter
                    },
                    'record_count': queryset.count()
                }
            )
            
            return Response({
                'count': queryset.count(),
                'results': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch job postings: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_all_published_jobs(self, request):
        """Fetch all published job postings."""
        try:
            queryset = self.get_queryset(request).filter(
                is_published=True
            ).select_related('company', 'department')
            
            serializer = self.get_serializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='JobPosting',
                record_id='published',
                changes={'record_count': queryset.count()}
            )
            
            return Response({
                'count': queryset.count(),
                'results': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch published job postings: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def fetch_all_unpublished_jobs(self, request):
        """Fetch all unpublished job postings."""
        try:
            queryset = self.get_queryset(request).filter(
                is_published=False
            ).select_related('company', 'department')
            
            serializer = self.get_serializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='JobPosting',
                record_id='unpublished',
                changes={'record_count': queryset.count()}
            )
            
            return Response({
                'count': queryset.count(),
                'results': serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch unpublished job postings: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_particular_job(self, request):
        """Fetch a specific job posting by ID with detailed information."""
        try:
            job_id = request.query_params.get('job_id')
            if not job_id:
                return Response(
                    {"error": "Job ID is required."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            job_posting = get_object_or_404(
                JobPosting.objects.select_related('company', 'department'),
                id=job_id, 
                company__in=companies
            )
            
            serializer = self.get_serializer(job_posting)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='JobPosting',
                record_id=str(job_id)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Job posting not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['post'])
    def create_job_posting(self, request):
        """Create a new job posting with enhanced validation."""
        try:
            serializer = self.get_serializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    job_posting = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='JobPosting',
                        record_id=str(job_posting.id),
                        changes=serializer.data
                    )
                    
                    # Return detailed response
                    response_serializer = JobPostingDetailSerializer(
                        job_posting, 
                        context=self.get_serializer_context()
                    )
                    
                return Response(response_serializer.data, status=status.HTTP_201_CREATED)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except APIException as e:
            return Response(
                {"error": f"JSON Parse error: {str(e)}"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to create job posting: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['put'])
    def publish_job_posting(self, request):
        """Publish single or multiple job postings with enhanced validation."""
        try:
            serializer = self.get_serializer(data=request.data)
            
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            job_ids = serializer.validated_data['ids']
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            jobs = JobPosting.objects.filter(id__in=job_ids, company__in=companies)
            
            if not jobs.exists():
                return Response(
                    {"error": "No valid job postings found."}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            results = {
                'successful': [],
                'failed': [],
                'success_count': 0,
                'error_count': 0
            }
            
            with transaction.atomic():
                for job in jobs:
                    if job.application_end_date is None or job.application_start_date is None:
                        results['failed'].append({
                            'id': job.id,
                            'title': job.title,
                            'error': 'Cannot publish job without start and end dates'
                        })
                        results['error_count'] += 1
                        continue
                    try:
                        # check if the jobs have questionnaire sections which are still unpublished
                        if(JobSpecificQuestionnaireSections.objects.filter(job_posting=job,status="DRAFT").exists()):
                            results['failed'].append({
                                'id':job.id,
                                'title':job.title,
                                'error':"Cannot publish job as it has Unpublished questionnaires in it."
                            })
                            results['error_count']+=1
                            continue
                        
                        # Use the serializer validation for individual jobs
                        job_serializer = JobPostingSerializer(
                            job, 
                            data={'is_published': True}, 
                            partial=True,
                            context=self.get_serializer_context()
                        )
                        
                        if job_serializer.is_valid():
                            old_data = JobPostingSerializer(job).data
                            job_serializer.save()
                            job.last_updated_by=request.user
                            job.save()
                            
                            new_data = JobPostingSerializer(job).data
                            changes = self._get_changes(old_data, new_data)
                            
                            # Log the update action
                            self.log_action(
                                request=request,
                                action='UPDATE',
                                model_name='JobPosting',
                                record_id=str(job.id),
                                changes={
                                    'action': 'PUBLISH',
                                    **changes
                                }
                            )
                            
                            results['successful'].append({
                                'id': job.id,
                                'title': job.title,
                                'message': 'Published successfully'
                            })
                            results['success_count'] += 1
                        else:
                            error_msg = '; '.join([
                                f"{field}: {', '.join(errors)}" 
                                for field, errors in job_serializer.errors.items()
                            ])
                            results['failed'].append({
                                'id': job.id,
                                'title': job.title,
                                'error': error_msg
                            })
                            results['error_count'] += 1
                            
                    except Exception as e:
                        results['failed'].append({
                            'id': job.id,
                            'title': getattr(job, 'title', 'Unknown'),
                            'error': str(e)
                        })
                        results['error_count'] += 1
            
            response_status = status.HTTP_200_OK if results['success_count'] > 0 else status.HTTP_400_BAD_REQUEST
            
            return Response({
                'message': f"{results['success_count']} job posting(s) published successfully.",
                **results
            }, status=response_status)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to publish job postings: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['put'])
    def unpublish_job_posting(self, request):
        """Unpublish single or multiple job postings."""
        try:
            serializer = self.get_serializer(data=request.data)
            
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            job_ids = serializer.validated_data['ids']
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            jobs = JobPosting.objects.filter(id__in=job_ids, company__in=companies)
            
            if not jobs.exists():
                return Response(
                    {"error": "No valid job postings found."}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            results = {
                'successful': [],
                'failed': [],
                'success_count': 0,
                'error_count': 0
            }
            
            with transaction.atomic():
                for job in jobs:
                    try:
                        if not job.is_published:
                            results['failed'].append({
                                'id': job.id,
                                'title': job.title,
                                'error': 'Job is already unpublished'
                            })
                            results['error_count'] += 1
                            continue
                        
                        old_data = JobPostingSerializer(job).data
                        
                        job.is_published = False
                        job.status = "draft"
                        job.last_updated_by=request.user
                        job.save()
                        
                        new_data = JobPostingSerializer(job).data
                        changes = self._get_changes(old_data, new_data)
                        
                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='JobPosting',
                            record_id=str(job.id),
                            changes={
                                'action': 'UNPUBLISH',
                                **changes
                            }
                        )
                        
                        results['successful'].append({
                            'id': job.id,
                            'title': job.title,
                            'message': 'Unpublished successfully'
                        })
                        results['success_count'] += 1
                        
                    except Exception as e:
                        results['failed'].append({
                            'id': job.id,
                            'title': getattr(job, 'title', 'Unknown'),
                            'error': str(e)
                        })
                        results['error_count'] += 1
            
            return Response({
                'message': f"{results['success_count']} job posting(s) unpublished successfully.",
                **results
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to unpublish job postings: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['put'])
    def update_job_posting(self, request, pk=None):
        """Update an existing job posting with enhanced validation."""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            try:
                job_posting = JobPosting.objects.get(
                    id=pk, 
                    company__in=companies
                )
            except JobPosting.DoesNotExist:
                return Response(
                    {"error": "Job posting not found."}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get old data for change tracking
            old_data = JobPostingSerializer(job_posting).data
            
            serializer = self.get_serializer(
                job_posting, 
                data=request.data, 
                partial=True
            )
            
            if serializer.is_valid():
                with transaction.atomic():
                    job_posting.last_updated_by=request.user
                    job_posting.save()
                    serializer.save()
                    
                    # Get new data and calculate changes
                    new_data = JobPostingSerializer(job_posting).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='JobPosting',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    # Return detailed response
                    response_serializer = JobPostingDetailSerializer(
                        job_posting, 
                        context=self.get_serializer_context()
                    )
                return Response(response_serializer.data, status=status.HTTP_200_OK)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to update job posting: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['delete'])
    def delete_job_posting(self, request):
        """Delete single or multiple job postings with enhanced validation."""
        try:
            serializer = self.get_serializer(data=request.data)
            
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            job_ids = serializer.validated_data['ids']
            force = serializer.validated_data.get('force', False)
            
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            jobs = JobPosting.objects.filter(id__in=job_ids, company__in=companies)
            
            if not jobs.exists():
                return Response(
                    {"error": "No valid job postings found."}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            results = {
                'successful': [],
                'failed': [],
                'success_count': 0,
                'error_count': 0
            }
            
            with transaction.atomic():
                for job in jobs:
                    try:
                        # Check if job can be deleted
                        if job.is_published and not force:
                            results['failed'].append({
                                'id': job.id,
                                'title': job.title,
                                'error': 'Cannot delete published job posting. To delete it, unpublish the job posting first and then delete it.'
                            })
                            results['error_count'] += 1
                            continue
                        
                        # Get data for logging before deleting
                        job_data = JobPostingSerializer(job).data
                        job_id = job.id
                        job_title = job.title
                        
                        # Remove cover image file if exists
                        if job.cover_image and field_file_exists(job.cover_image):
                            try:
                                delete_field_file(job.cover_image)
                            except OSError as e:
                                print(f"Warning: Could not delete cover image for job {job.id}: {e}")
                        
                        job.delete()
                        
                        # Log the delete action
                        self.log_action(
                            request=request,
                            action='DELETE',
                            model_name='JobPosting',
                            record_id=str(job_id),
                            changes={
                                'forced': force,
                                **job_data
                            }
                        )
                        
                        results['successful'].append({
                            'id': job_id,
                            'title': job_title,
                            'message': 'Deleted successfully'
                        })
                        results['success_count'] += 1
                        
                    except Exception as e:
                        results['failed'].append({
                            'id': job.id,
                            'title': getattr(job, 'title', 'Unknown'),
                            'error': str(e)
                        })
                        results['error_count'] += 1
            
            return Response({
                'message': f"{results['success_count']} job posting(s) deleted successfully.",
                **results
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to delete job postings: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['get'])
    def statistics(self, request):
        """Get job posting statistics for the user's company."""
        try:
            from django.utils import timezone as django_timezone
            from django.db.models import Count
            
            queryset = self.get_queryset(request)
            
            stats = {
                'total_jobs': queryset.count(),
                'published_jobs': queryset.filter(is_published=True).count(),
                'draft_jobs': queryset.filter(is_published=False).count(),
                'active_jobs': queryset.filter(
                    is_published=True,
                    application_start_date__isnull=False,
                    application_end_date__isnull=False,
                    application_start_date__lte=django_timezone.now().date(),
                    application_end_date__gte=django_timezone.now().date()
                ).count(),
                'jobs_by_type': {},
                'jobs_by_department': {}
            }
            
            # Jobs by type
            job_types = queryset.values('job_type').annotate(count=Count('job_type'))
            for item in job_types:
                if item['job_type']:  # Handle null job_type
                    stats['jobs_by_type'][item['job_type']] = item['count']
            
            # Jobs by department
            departments = queryset.values('department__name').annotate(count=Count('department'))
            for item in departments:
                dept_name = item['department__name'] or 'No Department'
                stats['jobs_by_department'][dept_name] = item['count']
            
            self.log_action(
                request=request,
                action='READ',
                model_name='JobPosting',
                record_id='statistics',
                changes=stats
            )
            
            return Response(stats, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch statistics: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def duplicate_job(self, request):
        """Create a duplicate of an existing job posting."""
        try:
            job_id = request.data.get('job_id')
            if not job_id:
                return Response(
                    {"error": "job_id is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            try:
                original_job = get_object_or_404(
                    JobPosting, 
                    id=job_id, 
                    company__in=companies
                )
            except:
                return Response(
                    {"error": "Job posting not found"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Create duplicate data
            duplicate_data = JobPostingCreateSerializer(original_job).data
            
            # Modify for duplication
            duplicate_data['title'] = f"Copy of {duplicate_data['title']}"
            duplicate_data['is_published'] = False
            duplicate_data['status'] = 'draft'
            
            # Remove fields that shouldn't be duplicated
            fields_to_remove = ['id', 'created_at', 'updated_at', 'cover_image']
            for field in fields_to_remove:
                duplicate_data.pop(field, None)
            
            # Create the duplicate
            serializer = JobPostingCreateSerializer(
                data=duplicate_data,
                context=self.get_serializer_context()
            )
            
            if serializer.is_valid():
                with transaction.atomic():
                    duplicate_job = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='JobPosting',
                        record_id=str(duplicate_job.id),
                        changes={
                            'action': 'DUPLICATE',
                            'original_job_id': job_id,
                            **serializer.data
                        }
                    )
                    
                    response_serializer = JobPostingDetailSerializer(
                        duplicate_job,
                        context=self.get_serializer_context()
                    )
                    
                return Response(response_serializer.data, status=status.HTTP_201_CREATED)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to duplicate job posting: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['post'])
    def bulk_update_status(self, request):
        """Bulk update job posting status."""
        try:
            job_ids = request.data.get('ids', [])
            new_status = request.data.get('status')
            valid_statuses = [choice[0] for choice in JobPosting.JOB_POSTING_STATUS_CHOICES]
            if new_status not in valid_statuses:
                return Response(
                    {'error':f"Invalid status: {new_status}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if not job_ids:
                return Response(
                    {"error": "Job IDs are required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not new_status:
                return Response(
                    {"error": "Status is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            jobs = JobPosting.objects.filter(id__in=job_ids, company__in=companies)
            
            if not jobs.exists():
                return Response(
                    {"error": "No valid job postings found"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            updated_count = 0
            failed_updates = []
            fail_count = 0
            with transaction.atomic():
                for job in jobs:
                    if new_status=='published':
                        if job.application_start_date is None or job.application_end_date is None:
                            failed_updates.append({
                                'id': job.id,
                                'title': job.title,
                                'error': 'Cannot publish job without start and end dates'
                            })
                            fail_count += 1
                            continue
                    if not job.is_published:  # Only update unpublished jobs
                        old_status = job.status
                        job.status = new_status
                        job.last_updated_by=request.user
                        job.save()
                        
                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='JobPosting',
                            record_id=str(job.id),
                            changes={
                                'action': 'BULK_STATUS_UPDATE',
                                'status': {
                                    'old': old_status,
                                    'new': new_status
                                }
                            }
                        )
                        
                        updated_count += 1
            
            return Response({
                'message': f'Updated status for {updated_count} job postings',
                'updated_count': updated_count,
                'new_status': new_status,
                'failed_updates': failed_updates,
                'fail_count': fail_count
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Bulk status update failed: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'])
    def audit_history(self, request, pk=None):
        """Get audit history for a specific job posting."""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            job_posting = get_object_or_404(
                JobPosting, 
                id=pk, 
                company__in=companies
            )
            
            # Get audit logs for this job posting
            from audit.models import CRUDLog
            audit_logs = CRUDLog.objects.filter(
                model_name='JobPosting',
                record_id=str(pk)
            ).order_by('-timestamp')
            
            # Serialize audit logs
            audit_data = []
            for log in audit_logs:
                audit_data.append({
                    'id': str(log.id),
                    'action': log.action,
                    'user': log.user.username if log.user else 'System',
                    'timestamp': log.timestamp,
                    'ip_address': log.ip_address,
                    'changes': log.changes
                })
            
            self.log_action(
                request=request,
                action='READ',
                model_name='JobPosting',
                record_id=f'{pk}_audit_history',
                changes={'audit_records_count': len(audit_data)}
            )
            
            return Response({
                'job_id': pk,
                'job_title': job_posting.title,
                'audit_history': audit_data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch audit history: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    

class JobSpecificQuestionnaireSectionViewset(AuditLogMixin,viewsets.ViewSet):
    """
    ViewSet for managing job-specific questionnaire sections.
    
    Role-based permissions:
    - Job Poster: Can create, update, and manage questionnaires for their jobs
    """
    
    @action(detail=False,methods=['get'])
    def fetch_questionnaire_section_by_job(self,request):
        try:
            job_posting_id=request.query_params.get('job_posting_id')
            if not job_posting_id:
                return Response(
                    {'error':"Job Posting parameter is required!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            try:
                queryset=JobSpecificQuestionnaireSections.objects.filter(job_posting_id=job_posting_id,job_posting__company__in=companies)
            except Exception as e:
                print(f"Error: {e}")
                return Response(
                    {'error':"Error retrieving comapny for the user."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            serializer=QuestionnaireListSerializer(queryset,many=True)
            
            # log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name="JobSpecificQuestionnaireSections",
                record_id=f"jobs:{job_posting_id}"
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error':f'Failed to fetch questionnaire:{str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['post'])
    def create_questionnaire_section(self,request):
        '''Create a new questionnaire section'''
        try:
            serializer = JobSpecificQuestionnaireSectionsCreateSerializer(data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    questionnaire=serializer.save(created_by=request.user)
                    
                    # Log the action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='JobSpecificQuestionnaireSections',
                        record_id=str(questionnaire.id),
                        changes=serializer.data
                    )
                    return_serializer=JobSpecificQuestionnaireSectionsSerializer(questionnaire)
                    return Response(return_serializer.data,status=status.HTTP_201_CREATED)
        except Exception as e:
            print(f"Exception occured: {e}")
            return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False,methods=['put'])
    def update_questionnaire_section(self,request,pk=None):
        '''Update a questionnaire'''
        try:
            try:
                questionnaire = JobSpecificQuestionnaireSections.objects.select_related(
                    'job_posting', 'job_posting__company'
                ).get(id=pk)
            except JobSpecificQuestionnaireSections.DoesNotExist:  
                return Response(
                    {'error': f"No questionnaire section was found with this id: {pk}"},
                    status=status.HTTP_404_NOT_FOUND
                )
            companies, locations = PrivateUserData._get_user_company_and_location(request)

            is_allowed = JobSpecificQuestionnaireSections.objects.filter(
                id=questionnaire.id,
                job_posting__company__in=companies
            ).exists()

            if not is_allowed:
                return Response(
                    {'error': "You don't have permission to update this questionnaire section."},
                    status=status.HTTP_403_FORBIDDEN
                )
                               
            q_status_cur = (questionnaire.status or "").strip().upper()
            job_status_cur = (getattr(questionnaire.job_posting, "status", "") or "").strip().upper()
            
            # Normalize incoming status (if provided); otherwise assume it stays the same
            incoming_status = request.data.get("status")
            incoming_status = (str(incoming_status).strip().lower()
                            if incoming_status is not None
                            else q_status_cur)
            
            if job_status_cur == "PUBLISHED":
                return Response(
                    {
                        "error": (
                            "Cannot update questionnaire because the Job Posting is already published. "
                            "Unpublish the job first."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # 1) If the questionnaire is currently published…
            if q_status_cur == "PUBLISHED":
                # 2) …allow ONLY if the payload changes status to something other than 'published'
                if incoming_status == "PUBLISHED":
                    return Response(
                        {
                            "error": (
                                "Cannot update a published questionnaire. "
                                "To edit, first change its status to a non-published state."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            
            # Get old data for change tracking
            old_data = JobSpecificQuestionnaireSectionsSerializer(questionnaire).data
            serializer = JobSpecificQuestionnaireSectionsCreateSerializer(
                    questionnaire, data=request.data, partial=True
                )
            if serializer.is_valid():
                with transaction.atomic():
                    updated_questionnaire = serializer.save()
                    # Get new data and compare for changes
                    new_data = JobSpecificQuestionnaireSectionsSerializer(updated_questionnaire).data
                    changes = self._get_changes(old_data, new_data)
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='JobSpecificQuestionnaireSections',
                        record_id=str(pk),
                        changes=changes

                    ) 
                    return Response(new_data, status=status.HTTP_200_OK)
            return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            print(e)
            return Response(
                {"error": "Error updating questionnaire"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False,methods=['patch'])
    def update_status_questionnaire_section(self,request,pk=None):
        try:
            try:
                questionnaire = JobSpecificQuestionnaireSections.objects.select_related(
                    'job_posting', 'job_posting__company'
                ).get(id=pk)
            except JobSpecificQuestionnaireSections.DoesNotExist:
                return Response(
                    {'error': f"No questionnaire section was found with this id: {pk}"},
                    status=status.HTTP_404_NOT_FOUND
                )
            companies, locations = PrivateUserData._get_user_company_and_location(request)

            is_allowed = JobSpecificQuestionnaireSections.objects.filter(
                id=questionnaire.id,
                job_posting__company__in=companies
            ).exists()

            if not is_allowed:
                return Response(
                    {'error': "You don't have permission to update this questionnaire section."},
                    status=status.HTTP_403_FORBIDDEN
                )
            new_status = request.data.get('status')
            if new_status:
                if new_status not in ['DRAFT', 'PUBLISHED', 'ARCHIVED', 'CLOSED']:
                    return Response(
                        {'error':"Invalid status."},
                        
                    )
            else:
                return Response(
                    {'error':"Status is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            old_status=questionnaire.status
            questionnaire.status=new_status
            questionnaire.save()
            
            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='JobSpecificQuestionnaireSections',
                record_id=str(pk),
                changes={
                    'status': {'old': old_status, 'new': new_status},
                },
                operation='STATUS_UPDATE'
            )
            return Response({
                'id':questionnaire.id,
                'status':questionnaire.status,
                'message': f'Questionnaire status updated to {new_status}'
            },status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": "Error updating questionnaire response!"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True,methods=['put'])
    def publish_questionnaire_section(self,request):
        '''Publish question. Bulk selection or single selection'''
        try:
            serializer=JobQuestionnaireSectionPublishSerializer(data=request.data)
            
            if not serializer.is_valid():
                return Response(serializer.errors,status=status.HTTP_400_BAD_REQUEST)
            
            questionnaire_ids=serializer.validated_data['ids']
            
            questionnaires=JobSpecificQuestionnaireSections.objects.filter(
                id__in=questionnaire_ids
            )
            if not questionnaires.exists():
                return Response(
                    {'error':"No valid questionnaire section to publish found."}
                )
            
            results={
                'successful':[],
                'failed':[],
                'success_count':0,
                'error_count': 0
            }
            with transaction.atomic():
                for questionnaire in questionnaires:
                    if questionnaire.status=="PUBLISHED":
                        results['failed'].append({
                            'id':questionnaire.id,
                            'title':questionnaire.title,
                            'error': "The questionnaire is already published!"
                        })
                        results['error_count']+=1
                        continue
                    # Use the serializer validation for individual questionnaires
                    questionnaire_serializer=JobSpecificQuestionnaireSectionsSerializer(
                        questionnaire,
                        data={'status':'PUBLISHED'},
                        partial=True,
                    )
                    if questionnaire_serializer.is_valid():
                        old_data=JobSpecificQuestionnaireSectionsSerializer(questionnaire).data
                        questionnaire_serializer.save()
                        questionnaire.save()
                        new_data=JobSpecificQuestionnaireSectionsSerializer(questionnaire).data
                        
                        changes=self._get_changes(old_data=old_data,new_data=new_data)
                        
                        self.log_action(
                            request=request,
                            action="UPDATE",
                            model_name="JobSpecificQuestionnaireSections",
                            record_id=questionnaire.id,
                            changes={
                                'action':"PUBLISH",
                                **changes
                            }
                        )
                        results['successful'].append({
                            'id':questionnaire.id,
                            'title':questionnaire.title,
                            'message':"Published successfully"
                        })
                        results['success_count']+=1
                    else:
                        error_msg = '; '.join([
                            f"{field}: {', '.join(errors)}" 
                            for field, errors in questionnaire_serializer.errors.items()
                        ])
                        results['failed'].append({
                            'id': questionnaire.id,
                            'title': questionnaire.title,
                            'error': error_msg
                        })
                        results['error_count'] += 1           
            response_status = status.HTTP_200_OK if results['success_count'] > 0 else status.HTTP_400_BAD_REQUEST
            return Response({
                'message': f"{results['success_count']} job posting(s) published successfully.",
                **results
            }, status=response_status)
            
            
        except Exception as e:
            print(f"Error: {e}")
            return Response(
                {'error':"Cannot publish questionnaire. Something went wrong."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['delete'])
    def delete_questionnaire_section(self,request,pk=None):
        """Delete a questionnaire (if not published)
            -In frontend part, the application must raise user caution that, if a questionnaire is deleted,
            related questionnaire will also be deleted as well. The related questionnaires must be shown before deletion.
        """

        try:
            try:
                questionnaire = JobSpecificQuestionnaireSections.objects.select_related(
                    'job_posting', 'job_posting__company'
                ).get(id=pk)
            except JobSpecificQuestionnaireSections.DoesNotExist:  # <- fixed model here
                return Response(
                    {'error': f"No questionnaire section was found with this id: {pk}"},
                    status=status.HTTP_404_NOT_FOUND
                )
            companies, locations = PrivateUserData._get_user_company_and_location(request)

            is_allowed = JobSpecificQuestionnaireSections.objects.filter(
                id=questionnaire.id,
                job_posting__company__in=companies
            ).exists()

            if not is_allowed:
                return Response(
                    {'error': "You don't have permission to update this questionnaire section."},
                    status=status.HTTP_403_FORBIDDEN
                )
            if questionnaire.status=='PUBLISHED':
                return Response(
                    {'error':"Can not delete a published questionnaire section. Unpublish it to delete."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            questionnaire_data = JobSpecificQuestionnaireSectionsSerializer(questionnaire).data
            
            with transaction.atomic():
                try:
                    questions_related_to_questionnaire=Question.objects.filter(questionnaire=questionnaire)
                    if questions_related_to_questionnaire.exists():
                        questions_related_to_questionnaire.delete()
                except Exception as e:
                    print(f"Error occured while deleting questions for questionnaire: {e}")
                    pass
                questionnaire.delete()
                # Log the action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='JobSpecificQuestionnaireSections',
                    record_id=str(pk),
                    changes=questionnaire_data
                )
                return Response(
                    {'message':"Questionnaire section deleted successfully."},
                    status=status.HTTP_204_NO_CONTENT
                )

        except Exception as e:
            return Response({
                'error':"Error deleting questionnaire response"
            },status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class QuestionViewset(AuditLogMixin,viewsets.ViewSet):
    """
    ViewSet for managing questions within questionnaires.
    """
    permission_classes=[IsAuthenticated]
    
    def get_queryset(self):
        return Question.objects.select_related('questionnaire').prefetch_related('options')
    
    @action(detail=False,methods=['get'])
    def fetch_by_questionnaire(self,request):
        """Fetch all questions for a specific questionnaire"""
        try:
            questionnaire_id = request.query_params.get('questionnaire_id')
            if not questionnaire_id:
                return Response(
                    {"error": "questionnaire_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            queryset = self.get_queryset().filter(questionnaire_id=questionnaire_id).order_by('order')
            serializer=QuestionSerializer(queryset,many=True)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Question',
                record_id=f'{questionnaire_id}'
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        except Exception as e:
            print(f"{e}")
            return Response(
                {'error':"Error fetching questions for this questionnaire"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['post'])
    def create_question(self,request):
        """Create a new question"""
        try:
            serializer = QuestionSerializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    question=serializer.save()
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='Question',
                        record_id=str(question.id),
                        changes=serializer.data
                    )
                    return Response(serializer.data,status=status.HTTP_201_CREATED)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            print(f"error:{e}")
            return Response(
                {'error':"Something went wrong. Please try again later!"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['post'])
    def update_question(self,request,pk=None):
        """Update a question"""
        try:
            question_id=pk
            if question_id:
                try:
                    question=Question.objects.get(id=question_id)
                except Question.DoesNotExist:
                    return Response(
                        {'error':"No question was found with this ID."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                # Get old data for change tracking
                old_data = QuestionSerializer(question).data
                serializer = QuestionSerializer(question, data=request.data, partial=True)

                if serializer.is_valid():
                    with transaction.atomic():
                        updated_question=serializer.save()
                        # Get new data and compare for changes
                        new_data = QuestionSerializer(updated_question).data
                        changes = self._get_changes(old_data, new_data)
                        # Log update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='Question',
                            record_id=str(pk),
                            changes=changes
                        )
                        return Response(
                            new_data,status=status.HTTP_200_OK
                        )
                return Response(
                    {'error':serializer.errors},
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            else:
                return Response(
                    {'error':"question_id is missing."},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
        except Exception as e:
            print(f"Error: {e}")
            return Response(
                {'error':"Something went wrong. Please try again later."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    
    @action(detail=True,methods=['delete'])
    def delete_question(self,request,pk=None):
        '''Delete question'''
        try:
            question_id=pk
            if question_id:
                try:
                    question=Question.objects.get(id=question_id)
                except Question.DoesNotExist:
                    return Response(
                        {'error':"Question not found with this ID"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                question_data=QuestionSerializer(question).data
                
                with transaction.atomic():
                    question.delete()
                    
                    # log the delete action
                    self.log_action(
                        request=request,
                        action='DELETE',
                        model_name='Question',
                        record_id=str(question.id),
                        changes=question_data
                    )
                    return Response(
                        status=status.HTTP_204_NO_CONTENT
                    )
                
            return Response(
                {'error':"question_id is missing!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            print(f"Error: {e}")
            return Response(
                {'error':'Something went wrong! Please try again later.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )