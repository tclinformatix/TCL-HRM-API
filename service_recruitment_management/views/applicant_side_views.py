import traceback

from datetime import timezone
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.shortcuts import get_object_or_404
from django.db import transaction

from ..models import *
from ..serializers import JobPostingListSerializer,JobPostingDetailSerializer,JobDefaultQuestionAnswerApplicantSerializer,JobDefaultQuestionAnswerApplicantReadSerializer

from audit.utils import AuditLogMixin

class ApplicantJobViewSets(AuditLogMixin,viewsets.ViewSet):
    """
    Viewsets for applicant to apply for jobs andto interact with job default questions.
    Applicants can:
    - View their own applications
    - Submit new applications (one per job per email)
    - Cannot modify or delete existing applications
    """

    
    permission_classes=[AllowAny]
    
    @action(detail=False,methods=['get'])
    def fetch_all_published_jobs(self,request):
        try:
            company_id=request.query_params.get('company_id')
            if company_id:
                try:
                    get_company=Company.objects.get(id=company_id)
                except Company.DoesNotExist:
                    return Response(
                        {"error:":f"No company exists with ID: {company_id}"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                queryset=JobPosting.objects.filter(
                    company=get_company,is_published=True,status='published'
                ).order_by('-created_at')
                
                fetched_job_ids=[]
                for job in queryset:
                    fetched_job_ids.append(job.id)
                
                try:
                    serializer=JobPostingListSerializer(queryset,many=True)
                except ValidationError as e:
                    return Response(
                        {'error':f'{e}'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='JobPosting',
                    record_id=f'Published jobs: {fetched_job_ids}',
                    changes={'record_count':queryset.count()}
                )
                return Response(
                    {
                        'count':queryset.count(),
                        'results':serializer.data
                    },status=status.HTTP_200_OK
                )
                
            else:
                return Response(
                    {"error":"Company ID is required!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        except Exception as e:
            print(f"Exception occured: {e}")
            return Response(
                {'error':"An unexpected error occured!"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['get'])
    def get_job_posting_details(self,request):
        try:
            job_id=request.query_params.get('job_id')
            if job_id:
                try:
                    get_job=JobPosting.objects.get(id=job_id)
                except JobPosting.DoesNotExist:
                    return Response({
                        'error':f"Job posting with {job_id} was not found"
                    },status=status.HTTP_404_NOT_FOUND)
                
                try:
                    if not (get_job.is_published):
                        return Response({
                            'error':"No job exists with this ID"
                        },status=status.HTTP_400_BAD_REQUEST)
                        
                    serializer=JobPostingDetailSerializer(get_job,many=False)
                    self.log_action(
                        request=request,
                        action='READ',
                        model_name='JobPosting',
                        record_id=job_id,
                        operation="Details of job"
                    )
                    return Response({
                        'data':serializer.data
                    },status=status.HTTP_200_OK)
                    
                except ValidationError as e:
                    return Response({
                        'error':f"Error {serializer.error_messages}"
                    },status=status.HTTP_400_BAD_REQUEST)
            else:
                return Response(
                    {'error': 'Job ID is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )
        except Exception as e:
            print(f"Exception occured: {e}")
            return Response(
                {'error':"An unexpected error occured!"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['post'])
    def submit_default_questionnaire(self,request):
        """Submit a new job application"""
        try:
            serializer=JobDefaultQuestionAnswerApplicantSerializer(request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    application=serializer.save()
                    
                    # log the action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='JobDefaultQuestionAnswer',
                        record_id=str(application.id),
                        changes=serializer.data
                    )
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            print(f"Exception occured: {e}")
            traceback.print_exc()
            return Response({
                'error':"An unexpected error occured!"
            },status=status.HTTP_500_INTERNAL_SERVER_ERROR)