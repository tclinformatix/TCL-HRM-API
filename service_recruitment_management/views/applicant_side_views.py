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
    '''Viewsets for applicant to apply for jobs'''
    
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
    