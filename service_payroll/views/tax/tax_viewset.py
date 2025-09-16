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

            fiscal_year = request.query_params.get('fiscal_year',None)
            if fiscal_year:
                queryset = queryset.filter(fiscal_year=fiscal_year)
            serializer = PayrollRunSerializer(queryset,many=True)
            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error': f'Failed to fetch tax: {str(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)  
    