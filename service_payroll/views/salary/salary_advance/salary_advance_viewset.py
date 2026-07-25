from django.db import transaction
from django.db.models import Sum, Prefetch
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.numbered_canvas import NumberedCanvas
from datetime import datetime
from django.http import HttpResponse
from django.conf import settings
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
import io,os
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from manage_permissions.manage_permission_decorators import require_permission
from ....utils.utils_salary_advance.utils_salary_advance_creation_workflow import SalaryAdvanceUtils
from ....utils.utils_salary_advance.utils_salary_advance import AdvanceAnalytics
from ....utils.utils_salary_advance.utils_salary_advance_statistics import SalaryAdvanceStatistics
from django.utils.timezone import localtime, now
from system_manager.utils.pagination import Pagination
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history

class SalaryAdvanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary advances with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]
        
    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_utils(self,request):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        pay_period = self.request.query_params.get("pay_period","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            builder.add_choices("status",SalaryAdvance.STATUS_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee()
        if pay_period == "true":
            builder.add_pay_period()

        return Response(builder.build(),status=status.HTTP_200_OK)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary advances with optional filtering"""

        # Apply filters
        company_id = request.query_params.get("company_id")
        if not company_id:
            return Response({'error':"Company ID is required"},status=status.HTTP_400_BAD_REQUEST)
        
        status_filter = request.query_params.get('status','')
        employee_id = request.query_params.get('employee_id')
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        search = request.query_params.get('search')

        queryset = SalaryAdvance.objects.filter(employee__employee_company__id=company_id)

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        if start_date:
            queryset = queryset.filter(advance_date__gte=start_date)

        if end_date:
            queryset = queryset.filter(advance_date__lte=end_date)

        if status_filter:
            queryset = queryset.filter(status=status_filter)

        if search:
            queryset = queryset.filter(
                Q(employee__employee_id__icontains=search)|
                Q(employee__employee_first_name__icontains=search)|
                Q(employee__employee_middle_name__icontains=search)|
                Q(employee__employee_last_name__icontains=search)|
                Q(status__icontains=search)
            )
        # Order by most recent first
        queryset = queryset.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = SalaryAdvanceListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryAdvance',
            record_id='all'
        )

        return Response(data)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_advance(self, request, pk=None):
        """Fetch a single salary advance by ID"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)
            serializer = SalaryAdvanceSerializer(advance,context={'request': self.request})

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-advance-management'],['create'])
    @action(detail=False, methods=['post'])
    def create_advance(self, request):
        """Create a new salary advance"""
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                create_data = salary_advance_util.create_salary_advance_request()
                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryAdvance',
                    record_id=str(create_data['id'])
                )

                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['update'])
    @action(detail=True, methods=['put'])
    def update_advance(self, request, pk=None):
        """Update a salary advance"""
        try:
            
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                update_data = salary_advance_util.update_salary_advance_request(pk)
                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(update_data['id']),  
                )


            return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-advance-management'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_advance(self, request, pk=None):
        """Delete a salary advance"""
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            # Only allow deletion of pending advances
            with transaction.atomic():
                
                deleted_data = salary_advance_util.delete_salary_advance_request(pk)
                if 'error' in deleted_data or 'id' not in deleted_data:
                    return Response(deleted_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAdvance',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        

    @require_permission(['salary-advance-management'],['update'])
    @action(detail=True, methods=['post'])
    def mark_paid(self, request, pk=None):
        """Mark a salary advance as paid"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Check if advance can be marked as paid
            if advance.status != 'APPROVED':
                return Response(
                    {
                        "error": f"Cannot mark advance as paid with status '{advance.status}'. Only approved advances can be marked as paid."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            old_data = SalaryAdvanceSerializer(advance,context={'request': self.request}).data

            with transaction.atomic():
                advance.status = 'PAID'
                advance.save()

                new_data = SalaryAdvanceSerializer(advance,context={'request': self.request}).data
                changes = self._get_changes(old_data, new_data)

                # Log the status change
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(pk),
                    changes=changes
                )

                return Response(SalaryAdvanceSerializer(advance,context={'request': self.request}).data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def company_stats(self, request):
        """Company-wide advance taken / recovered / outstanding totals, with a status breakdown."""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            pay_period_id = request.query_params.get('pay_period_id')

            stats_util = SalaryAdvanceStatistics(request)
            data = stats_util.company_stats(
                company_id=company_id, start_date=start_date, end_date=end_date, pay_period_id=pay_period_id
            )

            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'company_stats_{company_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def employee_stats(self, request):
        """An employee's full advance history plus current advance's past/projected recoveries."""
        try:
            employee_id = request.query_params.get('employee_id')
            advance_id = request.query_params.get('advance_id',None)
            if not employee_id:
                return Response({'error': "Employee ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            stats_util = SalaryAdvanceStatistics(request)
            data = stats_util.employee_stats(employee_id=employee_id,advance_id=advance_id)

            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'employee_stats_{employee_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': f'No employee found with the ID: {employee_id}'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['get'])
    def get_salary_advance_history(self, request, pk=None):
        try:
            history = get_instance_history(model_name='SalaryAdvance',record_id=pk,label='Salary Advance')
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching salary advance history: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission(['salary-advance-signatory'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_salary_advance_model_history(self, request):
        try:
            search = request.query_params.get('search')
            history = get_model_history(model_name='SalaryAdvance',search=search)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching salary advance model history: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )