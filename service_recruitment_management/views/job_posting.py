import os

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

    @action(detail=False, methods=['put'])
    def publish_job_posting(self, request):
        """
        Custom action to publish a single or multiple(bulk) job posting.
        """
        job_ids = request.data.get('ids')
        if not job_ids:
            return Response({"error": "Job IDs are required."}, status=status.HTTP_400_BAD_REQUEST)
        
        jobs = JobPosting.objects.filter(id__in=job_ids, company__in=PrivateUserData._get_user_company_and_location(request)[0])
        
        if not jobs.exists():
            return Response({"error": "No valid job postings found."}, status=status.HTTP_404_NOT_FOUND)
        errors_count=0
        errors=[]
        success_count=0
        successes=[]
        for job in jobs:
            if job.is_published:
                errors.append(f"Job posting {job.id} is already published.")
                errors_count+=1
            job.is_published = True
            job.save()
            successes.append(f"Job posting {job.id} published successfully.")
            success_count+=1
        
        return Response({"message": f"{success_count} Job posting(s) published successfully.","success":{successes},"errors":{errors},"error_count":{errors_count}}, status=status.HTTP_200_OK)
    
    
    @action(detail=False, methods=['put'])
    def unpublish_job_posting(self, request):
        """
        Custom action to unpublish a single or multiple(bulk) job posting.
        """
        job_ids = request.data.get('ids')
        if not job_ids:
            return Response({"error": "Job IDs are required."}, status=status.HTTP_400_BAD_REQUEST)
        jobs = JobPosting.objects.filter(id__in=job_ids, company__in=PrivateUserData._get_user_company_and_location(request)[0])
        if not jobs.exists():
            return Response({"error": "No valid job postings found."}, status=status.HTTP_404_NOT_FOUND)
        
        errors_count = 0
        errors = []
        success_count = 0
        successes = []
        
        for job in jobs:
            if not job.is_published:
                errors.append(f"Job posting {job.id} is already unpublished.")
                errors_count += 1
            job.is_published = False
            job.save()
            successes.append(f"Job posting {job.id} unpublished successfully.")
            success_count += 1
        return Response({"message": f"{success_count} Job posting(s) unpublished successfully.", "success": successes, "errors": errors, "error_count": errors_count}, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['put'])
    def update_job_posting(self, request):
        """
        Custom action to update an existing job posting.
        """
        job_id = request.data.get('id')
        if not job_id:
            return Response({"error": "Job ID is required."}, status=status.HTTP_400_BAD_REQUEST)
        
        job_posting = get_object_or_404(JobPosting, id=job_id, company__in=PrivateUserData._get_user_company_and_location(request)[0])
        
        # A job posting can only be updated if it is unpublished
        if job_posting.is_published:
            return Response({"error": "Cannot update a published job posting."}, status=status.HTTP_400_BAD_REQUEST)
            
        serializer = JobPostingSerializer(job_posting, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['delete'])
    def delete_job_posting(self, request):
        """
        Custom action to delete a single or multiple job postings.
        """
        job_ids = request.data.get('ids')
        if not job_ids:
            return Response({"error": "Job IDs are required."}, status=status.HTTP_400_BAD_REQUEST)
        
        jobs = JobPosting.objects.filter(id__in=job_ids, company__in=PrivateUserData._get_user_company_and_location(request)[0])
        
        if not jobs.exists():
            return Response({"error": "No valid job postings found."}, status=status.HTTP_404_NOT_FOUND)
        
        error_count = 0
        errors = []
        success_count = 0
        successes = []
            
        for job in jobs:
            if job.is_published:
                errors.append(f"Cannot delete published job posting {job.id}.")
                error_count += 1
                continue
            if job.cover_image and os.path.isfile(job.cover_image.path):
                try:
                    os.remove(job.cover_image.path)
                except OSError as e:
                    print(f"Error deleting cover image for job {job.id}: {e}")
            job.delete()
            successes.append(f"Job posting {job.id} deleted successfully.")
            success_count += 1
        
        return Response({"message": f"{success_count} Job posting(s) deleted successfully.", "success": successes, "errors": errors, "error_count": error_count}, status=status.HTTP_200_OK)
    
    

    
    