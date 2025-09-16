from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData
from service_payroll.serializers import PayrollRunSerializer
from django.db.models import Q
import re


class TaxViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollRun.objects.filter(company__in=companies,location__in=locations)

    @action(detail=False, methods=['GET'])
    def fetch_all(self, request):

        """Fetches all payroll runs, with fiscal year details"""
        try:
            queryset = self.get_queryset(request)

            fiscal_start_year = request.query_params.get('fiscal_start_year',None)
            fiscal_end_year = request.query_params.get('fiscal_end_year',None)

            if fiscal_end_year and not fiscal_start_year:
                return Response({'error':"Must provide fiscal start year for a given end year"},status=status.HTTP_400_BAD_REQUEST)
            
            date_pattern = r"^\d{4}-\d{2}-\d{2}$"
            if fiscal_start_year and not re.match(date_pattern, fiscal_start_year):
                return Response(
                    {'error': "Invalid format for fiscal_start_year. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if fiscal_end_year and not re.match(date_pattern, fiscal_end_year):
                return Response(
                    {'error': "Invalid format for fiscal_end_year. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Apply filter if fiscal_start_year is provided
            if fiscal_start_year:
                queryset = queryset.filter(
                    Q(fiscal_start_year=fiscal_start_year, fiscal_end_year="") |
                    Q(fiscal_start_year=fiscal_start_year, fiscal_end_year=fiscal_end_year)
                )

            serializer = PayrollRunSerializer(queryset,many=True)
            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error': f'Failed to fetch tax: {str(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)  
        
    