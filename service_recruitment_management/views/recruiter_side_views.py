import traceback

from datetime import timezone
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction

from audit.utils import AuditLogMixin
from system_manager.utils import PrivateUserData
from ..models import *
from ..serializers import *

class RecruiterSideViewsets(AuditLogMixin,viewsets.ViewSet):
    permission_classes=[IsAuthenticated]
    '''Enhanced viewset for managing job applications'''
    
    def get_queryset(self,request):
        '''Return job postings filtered by the user's company'''
        companies,locations=PrivateUserData._get_user_company_and_location(
            request=request
        )
        return JobPosting.objects.filter(
            company__in=companies
        ).exclude(status='draft').order_by('-created_at')
    
    
    # def get_serializer_class(self):
    #     '''Return appropriate serializer class based on action'''
    #     action_serializers={
    #         'fetch_job_cards_with_stats':JobCardsAnalyticsSerializer
    #     }
    
    #     return action_serializers.get(self.action,JobPostingSerializer)
    
    # def get_serializer_context(self):
    #     """Add additional context to serializer."""
    #     context = super().get_serializer_context()
    #     context.update({
    #         'action': getattr(self, 'action', None),
    #         'companies': PrivateUserData._get_user_company_and_location(self.request)[0] if hasattr(self, 'request') else []
    #     })
    #     return context

    @action(detail=False,methods=['get'])
    def fetch_job_cards_with_stats(self,request):
        try:
            # fetch only published jobs.
            queryset=self.get_queryset(request=request).select_related('company')
            
            serializer = JobCardsAnalyticsSerializer(queryset,many=True)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name="JobPosting",
                record_id=",".join(map(str, queryset.values_list("id", flat=True))),
                operation=f"Fetching jobs in recruiter side views. Fetched Jobs: {queryset.count()}"
            )
            return Response(
                {
                    'count':queryset.count(),
                    'results':serializer.data
                },status=status.HTTP_200_OK
            )
        except Exception as e:
            print(f"Error occured while fetching jobs for recruiter: {e}")
            traceback.print_exc()
            return Response(
                {'error':f"Failed to fetch jobs: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )     
        
