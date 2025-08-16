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

    
    