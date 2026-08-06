from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.serializers import PayrollRunSerializer
from service_payroll.utils._utils_tax.utils_tax_summary import TaxSummaryUtils
from django.db.models import Q
import re
from django.utils import timezone
from service_payroll.utils.utils_tax import TaxDataExportService
import re
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error



class TaxViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @property
    def tax_summary_util(self):
        return TaxSummaryUtils(self.request)

    @require_permission(['tax-summary'],['view'])
    @action(detail=False, methods=['GET'])
    def utils(self, request):
        try:
            return Response(self.tax_summary_util.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Failed to fetch tax summary utils: {flatten_error(e)}'},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['tax-summary'],['view'])
    @action(detail=False, methods=['GET'])
    def fetch_all(self, request):
        try:
            return Response(self.tax_summary_util.fetch_all(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch payroll runs: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['tax-summary'],['view'])
    @action(detail=False, methods=['GET'])
    def fiscal_year_summary(self, request):
        try:
            return Response(self.tax_summary_util.fiscal_year_summary(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch fiscal year summary: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['tax-summary'],['view'])
    @action(detail=True, methods=['GET'])
    def payroll_run_summary(self, request, pk=None):
        try:
            return Response(self.tax_summary_util.payroll_run_summary(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch payroll run summary: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['tax-summary'],['view'])
    @action(detail=False, methods=['GET'])
    def employees_with_tax(self, request):
        try:
            return Response(self.tax_summary_util.employees_with_tax(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch employees with tax: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['tax-summary'],['view'])
    @action(detail=False, methods=['GET'])
    def employee_tax_details(self, request):
        try:
            return Response(self.tax_summary_util.employee_tax_details(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch employee tax details: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-summary'],['view','export','excel_export'])
    @action(detail=False, methods=['GET'])
    def export_fiscal_year_summary(self, request):
        try:
            return self.tax_summary_util.export_fiscal_year_summary()
        except Exception as e:
            return Response(
                {'error': f'Failed to export fiscal year summary: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-summary'],['view','export','excel_export'])
    @action(detail=True, methods=['GET'])
    def export_payroll_run_summary(self, request, pk=None):
        try:
            return self.tax_summary_util.export_payroll_run_summary(pk)
        except Exception as e:
            return Response(
                {'error': f'Failed to export payroll run summary: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-summary'],['view','export','excel_export'])
    @action(detail=False, methods=['GET'])
    def export_employee_tax_details(self, request):
        try:
            return self.tax_summary_util.export_employee_tax_details()
        except Exception as e:
            return Response(
                {'error': f'Failed to export employee tax details: {flatten_error(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


    