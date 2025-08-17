from rest_framework import viewsets,status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction

from system_manager.utils import PrivateUserData

from audit.utils import AuditLogMixin
from ..models import *
from ..serializers import JobPostingSerializer


class JobPostingViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing job postings.
    """
    permission_classes=[IsAuthenticated]
    
    def get_queryset(self,request):
        """
        Return job postings filtered by the user's company.
        """
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        
        return JobPosting.objects.filter(company__in=companies).order_by('-created_at')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """
        Custom action to fetch all job postings for the user's company.
        """
        queryset=self.get_queryset(request)
        serializer = JobPostingSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['get'])
    def fetch_all_published_jobs(self, request):
        """
        Custom action to fetch all published job postings for the user's company.
        """
        queryset = self.get_queryset(request).filter(is_published=True)
        serializer = JobPostingSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'])
    def fetch_all_unpublished_jobs(self, request):
        """
        Custom action to fetch all unpublished job postings for the user's company.
        """
        queryset = self.get_queryset(request).filter(is_published=False)
        serializer = JobPostingSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['get'])
    def fetch_particular_job(self, request):
        """
        Custom action to fetch a specific job posting by ID.
        """
        job_id = request.query_params.get('job_id')
        if not job_id:
            return Response({"error": "Job ID is required."}, status=status.HTTP_400_BAD_REQUEST)
        
        job_posting = get_object_or_404(JobPosting, id=job_id, company__in=PrivateUserData._get_user_company_and_location(request)[0])
        serializer = JobPostingSerializer(job_posting)
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['post'])
    def create_job_posting(self, request):
        """
        Custom action to create a new job posting.
        """
        serializer = JobPostingSerializer(data=request.data)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    
    

    
    