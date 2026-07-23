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

    def get_queryset(self,request,filter_status=''):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        if filter_status:
            return SalaryAdvance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations,
                                                status=filter_status).select_related(
                'employee', 'recovery_start_period', 'approved_by'
            ).all()
        else:
            return SalaryAdvance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
                'employee', 'recovery_start_period', 'approved_by'
            ).all()
        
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
            if not employee_id:
                return Response({'error': "Employee ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            stats_util = SalaryAdvanceStatistics(request)
            data = stats_util.employee_stats(employee_id=employee_id)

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

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def pay_period_stats(self, request):
        """
        Who's being recovered in a pay period and how much. Defaults to the
        current (payroll not yet processed) pay period when none is given.
        Past/processed periods show actual recoveries; the current/upcoming
        one shows projected deductions.
        """
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            pay_period_id = request.query_params.get('pay_period_id')

            stats_util = SalaryAdvanceStatistics(request)
            data = stats_util.pay_period_stats(company_id=company_id, pay_period_id=pay_period_id)

            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'pay_period_stats_{pay_period_id or "current"}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    # @require_permission(['restricted'],['view'])
    # @action(detail=True, methods=['post'])
    # def record_recovery(self, request, pk=None):
    #     """Record recovery of salary advance"""
    #     try:
    #         advance = get_object_or_404(SalaryAdvance, pk=pk)

    #         # Check if advance can have recovery recorded
    #         if advance.status not in ['PAID']:
    #             return Response(
    #                 {
    #                     "error": f"Cannot record recovery for advance with status '{advance.status}'. Only paid advances can have recovery recorded."},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )

    #         old_data = SalaryAdvanceSerializer(advance,context={'request': self.request}).data

    #         serializer = SalaryAdvanceRecoverySerializer(advance, data=request.data, partial=True)
    #         if serializer.is_valid():
    #             with transaction.atomic():
    #                 serializer.save()

    #                 new_data = SalaryAdvanceSerializer(advance,context={'request': self.request}).data
    #                 changes = self._get_changes(old_data, new_data)

    #                 # Log the recovery action
    #                 self.log_action(
    #                     request=request,
    #                     action='UPDATE',
    #                     model_name='SalaryAdvance',
    #                     record_id=str(pk),
    #                     changes=changes
    #                 )

    #                 return Response(SalaryAdvanceSerializer(advance,context={'request': self.request}).data)
    #         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    #     except Exception as e:
    #         return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    # @require_permission(['salary-advance-management'],['view'])
    # @action(detail=False, methods=['get'])
    # def get_statistics(self, request):
    #     """Get salary advance statistics"""
    #     try:
    #         # Get filter parameters
    #         employee_id = request.query_params.get('employee_id')
    #         start_date = request.query_params.get('start_date')
    #         end_date = request.query_params.get('end_date')

    #         queryset = SalaryAdvance.objects.all()

    #         if employee_id:
    #             queryset = queryset.filter(employee__employee_id=employee_id)

    #         if start_date:
    #             queryset = queryset.filter(advance_date__gte=start_date)

    #         if end_date:
    #             queryset = queryset.filter(advance_date__lte=end_date)

    #         # Calculate statistics
    #         total_advances = queryset.count()
    #         pending_advances = queryset.filter(status='PENDING').count()
    #         approved_advances = queryset.filter(status='APPROVED').count()
    #         paid_advances = queryset.filter(status='PAID').count()
    #         recovered_advances = queryset.filter(status='RECOVERED').count()
    #         rejected_advances = queryset.filter(status='REJECTED').count()

    #         total_advance_amount = queryset.aggregate(
    #             total=Sum('advance_amount')
    #         )['total'] or 0

    #         total_recovered_amount = queryset.aggregate(
    #             total=Sum('total_recovered')
    #         )['total'] or 0

    #         total_outstanding = queryset.filter(
    #             status__in=['PAID']
    #         ).aggregate(
    #             total=Sum('remaining_balance')
    #         )['total'] or 0

    #         statistics = {
    #             'total_advances': total_advances,
    #             'status_breakdown': {
    #                 'pending': pending_advances,
    #                 'approved': approved_advances,
    #                 'paid': paid_advances,
    #                 'recovered': recovered_advances,
    #                 'rejected': rejected_advances,
    #             },
    #             'financial_summary': {
    #                 'total_advance_amount': float(total_advance_amount),
    #                 'total_recovered_amount': float(total_recovered_amount),
    #                 'total_outstanding': float(total_outstanding),
    #             }
    #         }

    #         # Log the read action
    #         self.log_action(
    #             request=request,
    #             action='READ',
    #             model_name='SalaryAdvance',
    #             record_id='statistics'
    #         )

    #         return Response(statistics)
    #     except Exception as e:
    #         return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # @require_permission(['restricted'],['view'])
    # @action(detail=False, methods=['get'])
    # def pending_recoveries(self, request):
    #     """Get advances that have pending recoveries"""
    #     try:
    #         # Get advances that are paid but not fully recovered
    #         queryset = SalaryAdvance.objects.filter(
    #             status='PAID',
    #             remaining_balance__gt=0
    #         ).select_related('employee', 'recovery_start_period')

    #         # Apply filters
    #         employee_id = request.query_params.get('employee_id')
    #         if employee_id:
    #             queryset = queryset.filter(employee__employee_id=employee_id)

    #         serializer = SalaryAdvanceListSerializer(queryset, many=True)

    #         # Log the read action
    #         self.log_action(
    #             request=request,
    #             action='READ',
    #             model_name='SalaryAdvance',
    #             record_id='pending_recoveries'
    #         )

    #         return Response(serializer.data)
    #     except Exception as e:
    #         return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    # @require_permission(['salary-advance-management'],['view'])
    # @action(detail=False, methods=['get'])
    # def advance_salary_table(self, request):

    #     try:
    #         company_id = request.query_params.get('company_id')
    #         employee_id = request.query_params.get('employee_id')
            
    #         if not company_id:
    #             return Response(
    #                 {"error": "company_id parameter is required"},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )
            
    #         queryset = SalaryAdvance.objects.filter(
    #             employee__employee_company_id=company_id
    #         ).select_related('employee', 'recovery_start_period')
            
    #         # Apply employee filter if provided
    #         if employee_id:
    #             queryset = queryset.filter(employee__employee_id=employee_id)
            
    #         # Check if any data exists
    #         if not queryset.exists():
    #             return Response({
    #                 'message': 'No salary advance data found for the specified criteria',
    #                 'company_id': company_id,
    #                 'employee_id': employee_id,
    #                 'advance_data': []
    #             })
            
    #         # Build tabular data
    #         advance_data = []
            
    #         for advance in queryset.order_by('-advance_date'):
    #             # Determine repayment status based on amounts and status
    #             if advance.status == 'RECOVERED':
    #                 repayment_status = 'Fully Recovered'
    #             elif advance.status == 'PAID' and advance.remaining_balance > 0:
    #                 repayment_status = f'Partially Recovered ({advance.total_recovered}/{advance.advance_amount})'
    #             elif advance.status == 'PAID' and advance.remaining_balance == 0:
    #                 repayment_status = 'Fully Recovered'
    #             elif advance.status == 'APPROVED':
    #                 repayment_status = 'Approved - Not Paid'
    #             elif advance.status == 'PENDING':
    #                 repayment_status = 'Pending Approval'
    #             elif advance.status == 'REJECTED':
    #                 repayment_status = 'Rejected'
    #             elif advance.status == 'CANCELLED':
    #                 repayment_status = 'Cancelled'
    #             else:
    #                 repayment_status = advance.status
                
    #             # Calculate recovery percentage
    #             recovery_percentage = (advance.total_recovered / advance.advance_amount * 100) if advance.advance_amount > 0 else 0
                
    #             advance_data.append({
    #                 'advance_id': advance.id,
    #                 'employee_id': advance.employee.employee_id,
    #                 'employee_name': advance.employee.employee_full_name(),
    #                 'department': advance.employee.employee_department.name if advance.employee.employee_department else None,
    #                 'amount_taken': advance.advance_amount,
    #                 'advance_date': advance.advance_date,
    #                 'repayment_status': repayment_status,
    #                 'status': advance.status,
    #                 'status_display': advance.get_status_display(),
    #                 'total_recovered': advance.total_recovered,
    #                 'remaining_balance': advance.remaining_balance,
    #                 'recovery_percentage': round(recovery_percentage, 2),
    #                 'recovery_installments': advance.recovery_installments,
    #                 'installment_amount': advance.installment_amount,
    #                 'recovery_start_period': advance.recovery_start_period.period_name if advance.recovery_start_period else None,
    #                 'approved_by': advance.approved_by.employee_full_name() if advance.approved_by else None,
    #                 'approved_at': advance.approved_at,
    #                 'reason': advance.reason
    #             })
            
    #         # Calculate summary statistics
    #         total_advances = queryset.count()
    #         total_amount_taken = queryset.aggregate(Sum('advance_amount'))['advance_amount__sum'] or 0
    #         total_recovered = queryset.aggregate(Sum('total_recovered'))['total_recovered__sum'] or 0
    #         total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
    #         # Status breakdown
    #         status_breakdown = {}
    #         for status_choice in SalaryAdvance.STATUS_CHOICES:
    #             status_code = status_choice[0]
    #             status_name = status_choice[1]
    #             count = queryset.filter(status=status_code).count()
    #             status_breakdown[status_code] = {
    #                 'name': status_name,
    #                 'count': count
    #             }
            
    #         response_data = {
    #             'filters': {
    #                 'company_id': company_id,
    #                 'company_name':Company.objects.get(pk=company_id).name,
    #                 'employee_id': employee_id,
    #                 'employee_name': EmployeeBasicInformation.objects.filter(employee_id=employee_id).first().employee_full_name() if EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists() else ''
    #             },
    #             'summary': {
    #                 'total_advances': total_advances,
    #                 'total_amount_taken': total_amount_taken,
    #                 'total_recovered': total_recovered,
    #                 'total_outstanding': total_outstanding,
    #                 'recovery_rate': round((total_recovered / total_amount_taken * 100), 2) if total_amount_taken > 0 else 0,
    #                 'status_breakdown': status_breakdown
    #             },
    #             'advance_data': advance_data
    #         }
            
    #         # Log the read action
    #         self.log_action(
    #             request=request,
    #             action='READ',
    #             model_name='SalaryAdvance',
    #             record_id=f'table_company_{company_id}_employee_{employee_id or "all"}'
    #         )
            
    #         return Response(response_data)
            
    #     except Exception as e:
    #         return Response(
    #             {"error": str(e)},
    #             status=status.HTTP_500_INTERNAL_SERVER_ERROR
    #         )
        
    # @require_permission(['salary-advance-management'],['export'])
    # @action(detail=False, methods=['get'], url_path='export-pdf')
    # def export_advances_pdf(self, request):
    #     """Export salary advances as PDF report"""
    #     try:
    #         company_id = request.query_params.get('company_id')
    #         employee_id = request.query_params.get('employee_id')
    #         status_filter = request.query_params.get('status')
    #         start_date = request.query_params.get('start_date')
    #         end_date = request.query_params.get('end_date')
    #         location_id = request.query_params.get('location_id')
    #         detailed_breakdown = request.query_params.get('detailed_breakdown', False)

    #         if detailed_breakdown == 'false':
    #             detailed_breakdown = False
    #         else:
    #             detailed_breakdown = True
            
    #         if not company_id:
    #             return Response(
    #                 {"error": "company_id parameter is required"},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )
            
    #         try:
    #             company = Company.objects.get(id=company_id)
    #         except Company.DoesNotExist:
    #             return Response(
    #                 {"error": f"Company with ID {company_id} not found"},
    #                 status=status.HTTP_404_NOT_FOUND
    #             )
            
    #         # Build queryset
    #         queryset = SalaryAdvance.objects.filter(
    #             employee__employee_company_id=company_id
    #         ).select_related(
    #             'employee__employee_department',
    #             'employee__employee_designation',
    #             'employee__employee_working_location',
    #             'recovery_start_period',
    #             'approved_by'
    #         ).prefetch_related(
    #             Prefetch(
    #                 'recoveries',
    #                 queryset=AdvanceRecovery.objects.select_related('pay_period').order_by('recovery_date')
    #             )
    #         )
            
    #         # Apply filters
    #         if employee_id:
    #             queryset = queryset.filter(employee__employee_id=employee_id)
    #         if status_filter:
    #             queryset = queryset.filter(status=status_filter)
    #         if start_date:
    #             queryset = queryset.filter(advance_date__gte=start_date)
    #         if end_date:
    #             queryset = queryset.filter(advance_date__lte=start_date)
    #         if location_id:
    #             queryset = queryset.filter(employee__employee_working_location__id=location_id)
            
    #         queryset = queryset.order_by('-advance_date')
            
    #         if not queryset.exists():
    #             return Response(
    #                 {"error": "No salary advance data found for the specified criteria"},
    #                 status=status.HTTP_404_NOT_FOUND
    #             )
            
    #         # Create PDF
    #         buffer = io.BytesIO()
    #         doc = SimpleDocTemplate(
    #             buffer, 
    #             pagesize=landscape(A4),
    #             rightMargin=0.5*inch,
    #             leftMargin=0.5*inch,
    #             topMargin=0.3*inch,
    #             bottomMargin=0.7*inch
    #         )
            
    #         styles = getSampleStyleSheet()
    #         story = []
            
    #         # Title styles
    #         title_style = ParagraphStyle(
    #             'CustomTitle',
    #             parent=styles['Heading1'],
    #             fontSize=15,
    #             spaceAfter=10,
    #             alignment=1  # Center
    #         )
            
    #         subtitle_style = ParagraphStyle(
    #             'CustomSubtitle',
    #             parent=styles['Heading2'],
    #             fontSize=12,
    #             spaceAfter=10,
    #             alignment=1
    #         )
            
    #         # Prepare company logo
    #         if company.logo and os.path.exists(company.logo.path):
    #             logo = Image(company.logo.path, width=90, height=90)
    #             logo.hAlign = 'LEFT'
    #         else:
    #             logo = Spacer(1, 90)
            
    #         # Title text
    #         title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            
    #         # Subtitle with filter info
    #         filter_text = "Salary Advance Report"
    #         if employee_id:
    #             emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
    #             if emp:
    #                 filter_text += f"<br/>Employee: {emp.employee_full_name()} ({employee_id})"
    #         if status_filter:
    #             filter_text += f"<br/>Status: {status_filter}"
    #         if start_date or end_date:
    #             date_range = f"<br/>Period: {start_date or 'Start'} to {end_date or 'Present'}"
    #             filter_text += date_range
            
    #         sub_heading = Paragraph(filter_text, subtitle_style)
            
    #         # Nexora logo
    #         nexora_logo = NumberedCanvas.get_nexora_logo()
            
    #         # Header table
    #         header_table = Table(
    #             [[logo, title, nexora_logo]],
    #             colWidths=[90, doc.width - 180, 90],
    #             rowHeights=90
    #         )
            
    #         header_table.setStyle(TableStyle([
    #             ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #             ('ALIGN', (0, 0), (0, 0), 'LEFT'),
    #             ('ALIGN', (1, 0), (1, 0), 'CENTER'),
    #             ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
    #             ('LEFTPADDING', (0, 0), (-1, -1), 0),
    #             ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    #             ('TOPPADDING', (0, 0), (-1, -1), 0),
    #             ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    #         ]))
            
    #         story.append(header_table)
    #         story.append(Spacer(1, 5))
    #         story.append(sub_heading)
    #         story.append(Spacer(1, 15))
            
    #         # Summary statistics
    #         total_advances = queryset.count()
    #         total_amount = queryset.aggregate(Sum('advance_amount'))['advance_amount__sum'] or 0
    #         total_recovered = queryset.aggregate(Sum('total_recovered'))['total_recovered__sum'] or 0
    #         total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
    #         summary_style = ParagraphStyle(
    #             'Summary',
    #             parent=styles['Normal'],
    #             fontSize=10,
    #             spaceAfter=5
    #         )
            
    #         summary_text = f"""
    #         <b>Summary:</b> Total Advances: {total_advances} | 
    #         Total Amount: {total_amount:,.2f} | 
    #         Total Recovered: {total_recovered:,.2f} | 
    #         Outstanding: {total_outstanding:,.2f}
    #         """
    #         story.append(Paragraph(summary_text, summary_style))
    #         story.append(Spacer(1, 10))

    #         cell_style = ParagraphStyle(
    #             'CellStyle',
    #             parent=styles['Normal'],
    #             fontSize=7,
    #             leading=9,  # Line height
    #             alignment=0  # Left alignment
    #         )

    #         cell_style_center = ParagraphStyle(
    #             'CellStyleCenter',
    #             parent=styles['Normal'],
    #             fontSize=7,
    #             leading=9,
    #             alignment=1  # Center alignment
    #         )

    #         header_style_center = ParagraphStyle(
    #             'CellStyleCenter',
    #             parent=styles['Normal'],
    #             fontSize=8,
    #             leading=9,
    #             alignment=1,  # Center alignment
    #             textColor=colors.white
    #         )

    #         cell_style_right = ParagraphStyle(
    #             'CellStyleRight',
    #             parent=styles['Normal'],
    #             fontSize=7,
    #             leading=9,
    #             alignment=2  # Right alignment
    #         )

    #         advance_header_style = ParagraphStyle(
    #             'AdvanceHeader',
    #             parent=styles['Normal'],
    #             fontSize=9,
    #             spaceAfter=5,
    #             spaceBefore=10,
    #             textColor=colors.darkblue
    #         )
            
    #         # Data table with updated column order
    #         table_data = [[
    #             Paragraph('<b>S/N</b>', header_style_center),
    #             Paragraph('<b>Employee ID</b>', header_style_center),
    #             Paragraph('<b>Employee Name</b>', header_style_center),
    #             Paragraph('<b>Department</b>', header_style_center),
    #             Paragraph('<b>Designation</b>', header_style_center),
    #             Paragraph('<b>Location</b>', header_style_center),
    #             Paragraph('<b>Advance Date</b>', header_style_center),
    #             Paragraph('<b>Amount</b>', header_style_center),
    #             Paragraph('<b>Recovered</b>', header_style_center),
    #             Paragraph('<b>Balance</b>', header_style_center),
    #             Paragraph('<b>Installments</b>', header_style_center),
    #             Paragraph('<b>Status</b>', header_style_center),
    #             Paragraph('<b>Approved By</b>', header_style_center)
    #         ]]
            
    #         for idx, advance in enumerate(queryset, start=1):
    #             table_data.append([
    #                 Paragraph(str(idx), cell_style_center),
    #                 Paragraph(advance.employee.employee_id, cell_style),
    #                 Paragraph(advance.employee.employee_full_name(), cell_style),
    #                 Paragraph(advance.employee.employee_department.name if advance.employee.employee_department else 'N/A', cell_style),
    #                 Paragraph(advance.employee.employee_designation.title if advance.employee.employee_designation else 'N/A', cell_style),
    #                 Paragraph(advance.employee.employee_working_location.name if advance.employee.employee_working_location else 'N/A', cell_style),
    #                 Paragraph(advance.advance_date.strftime('%Y-%m-%d'), cell_style_center),
    #                 Paragraph(f"{advance.advance_amount:,.2f}", cell_style_right),
    #                 Paragraph(f"{advance.total_recovered:,.2f}", cell_style_right),
    #                 Paragraph(f"{advance.remaining_balance:,.2f}", cell_style_right),
    #                 Paragraph(str(advance.recovery_installments), cell_style_center),
    #                 Paragraph(advance.get_status_display(), cell_style_center),
    #                 Paragraph(advance.approved_by.employee_full_name() if advance.approved_by else 'N/A', cell_style)
    #             ])
    #         totals_row = [
    #             Paragraph('<b>TOTAL</b>', header_style_center),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style),
    #             Paragraph(f"<b>{total_amount:,.2f}</b>", cell_style_right),
    #             Paragraph(f"<b>{total_recovered:,.2f}</b>", cell_style_right),
    #             Paragraph(f"<b>{total_outstanding:,.2f}</b>", cell_style_right),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style),
    #             Paragraph('', cell_style)
    #         ]
    #         table_data.append(totals_row)
            
    #         # Calculate column widths for landscape A4 (11.69 inches total width minus margins)
    #         col_widths = [0.4*inch, 0.8*inch, 1.2*inch, 0.9*inch, 0.9*inch, 0.9*inch,
    #                     0.8*inch, 0.7*inch, 0.7*inch, 0.7*inch, 0.6*inch, 0.8*inch, 1*inch]
            
    #         data_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    #         data_table.setStyle(TableStyle([
    #             # Header styling
    #             ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
    #             ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
    #             ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
    #             ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
    #             ('FONTSIZE', (0, 0), (-1, 0), 8),
    #             ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                
    #             # Data styling
    #             ('ALIGN', (0, 1), (0, -1), 'CENTER'),  # S/N center aligned
    #             ('ALIGN', (1, 1), (5, -1), 'LEFT'),    # ID, Name, Dept, Designation, Location left-aligned
    #             ('ALIGN', (6, 1), (6, -1), 'CENTER'),  # Date center aligned
    #             ('ALIGN', (7, 1), (9, -1), 'RIGHT'),   # Amount columns right-aligned
    #             ('ALIGN', (10, 1), (-1, -1), 'CENTER'), # Rest center aligned
    #             ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
    #             ('FONTSIZE', (0, 1), (-1, -1), 7),
    #             ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
    #             ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    #             ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #             ('LEFTPADDING', (0, 0), (-1, -1), 3),
    #             ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    #             ('TOPPADDING', (0, 0), (-1, -1), 4),
    #             ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    #         ]))
            
    #         story.append(data_table)

    #         if detailed_breakdown:
    #             story.append(Spacer(1, 30))

    #             breakdown_title_style = ParagraphStyle(
    #                 'BreakdownTitle',
    #                 parent=styles['Heading2'],
    #                 fontSize=12,
    #                 spaceAfter=10,
    #                 spaceBefore=15,
    #                 alignment=1
    #             )

    #             story.append(Paragraph("<b>DETAILED RECOVERY BREAKDOWN</b>", breakdown_title_style))
    #             story.append(Spacer(1, 15))

    #             for advance in queryset:
    #                 recoveries = advance.recoveries.all()
    #                 advance_info = (
    #                     f"<b>Employee:</b> {advance.employee.employee_full_name()} ({advance.employee.employee_id}) | "
    #                     f"{advance.employee.employee_department.name if advance.employee.employee_department else 'N/A'}, "
    #                     f"{advance.employee.employee_designation.title if advance.employee.employee_designation else 'N/A'}"
    #                 )
    #                 story.append(Paragraph(advance_info, advance_header_style))
                    
    #                 # Advance info header table
    #                 advance_info_data = [[
    #                     Paragraph('<b>Employee ID</b>', header_style_center),
    #                     Paragraph('<b>Employee Name</b>', header_style_center),
    #                     Paragraph('<b>Advance Date</b>', header_style_center),
    #                     Paragraph('<b>Advance Amount</b>', header_style_center),
    #                     Paragraph('<b>Installments</b>', header_style_center),
    #                     Paragraph('<b>Installment Amt</b>', header_style_center),
    #                     Paragraph('<b>Total Recovered</b>', header_style_center),
    #                     Paragraph('<b>Remaining Balance</b>', header_style_center),
    #                     Paragraph('<b>Status</b>', header_style_center),
    #                 ]]
                    
    #                 advance_info_data.append([
    #                     Paragraph(advance.employee.employee_id, cell_style),
    #                     Paragraph(advance.employee.employee_full_name(), cell_style),
    #                     Paragraph(advance.advance_date.strftime('%Y-%m-%d'), cell_style_center),
    #                     Paragraph(f"{advance.advance_amount:,.2f}", cell_style_right),
    #                     Paragraph(str(advance.recovery_installments), cell_style_center),
    #                     Paragraph(f"{advance.installment_amount:,.2f}", cell_style_right),
    #                     Paragraph(f"{advance.total_recovered:,.2f}", cell_style_right),
    #                     Paragraph(f"{advance.remaining_balance:,.2f}", cell_style_right),
    #                     Paragraph(advance.get_status_display(), cell_style_center),
    #                 ])
                    
    #                 advance_info_col_widths = [
    #                     1.1*inch,    # Employee ID
    #                     1.6*inch,    # Employee Name
    #                     1.0*inch,    # Advance Date
    #                     1.2*inch,    # Advance Amount
    #                     0.9*inch,    # Installments
    #                     1.1*inch,    # Installment Amt
    #                     1.2*inch,    # Total Recovered
    #                     1.3*inch,    # Remaining Balance
    #                     1.0*inch,    # Status
    #                 ]
                    
    #                 advance_info_table = Table(advance_info_data, colWidths=advance_info_col_widths, repeatRows=1)
    #                 advance_info_table.setStyle(TableStyle([
    #                     ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
    #                     ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
    #                     ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
    #                     ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
    #                     ('FONTSIZE', (0, 0), (-1, 0), 8),
    #                     ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
    #                     ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
    #                     ('FONTSIZE', (0, 1), (-1, -1), 7),
    #                     ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
    #                     ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    #                     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #                     ('LEFTPADDING', (0, 0), (-1, -1), 3),
    #                     ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    #                     ('TOPPADDING', (0, 0), (-1, -1), 4),
    #                     ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    #                 ]))
                    
    #                 story.append(advance_info_table)
    #                 story.append(Spacer(1, 5))
                    
    #                 recovery_data = [[
    #                     Paragraph('<b>S/N</b>', header_style_center),
    #                     Paragraph('<b>Pay Period</b>', header_style_center),
    #                     Paragraph('<b>Recovery Date</b>', header_style_center),
    #                     Paragraph('<b>Amount Recovered</b>', header_style_center),
    #                     Paragraph('<b>Balance After</b>', header_style_center),
    #                     Paragraph('<b>Remarks</b>', header_style_center),
    #                     Paragraph('', header_style_center),
    #                     Paragraph('', header_style_center),
    #                     Paragraph('', header_style_center),
    #                 ]]

    #                 if recoveries.exists():
    #                     running_balance = advance.advance_amount
    #                     for idx, recovery in enumerate(recoveries, start=1):
    #                         running_balance -= recovery.amount_recovered
    #                         recovery_data.append([
    #                             Paragraph(str(idx), cell_style_center),
    #                             Paragraph(
    #                                 recovery.pay_period.period_name if recovery.pay_period else 'N/A', 
    #                                 cell_style
    #                             ),
    #                             Paragraph(recovery.recovery_date.strftime('%Y-%m-%d'), cell_style_center),
    #                             Paragraph(f"{recovery.amount_recovered:,.2f}", cell_style_right),
    #                             Paragraph(f"{max(running_balance, 0):,.2f}", cell_style_right),
    #                             Paragraph(recovery.remarks[:80] + '...' if len(recovery.remarks) > 80 else recovery.remarks, cell_style),
    #                             Paragraph('', cell_style),
    #                             Paragraph('', cell_style),
    #                             Paragraph('', cell_style),
    #                         ])
                        
    #                     # Totals row for recoveries
    #                     total_amount_recovered = sum(r.amount_recovered for r in recoveries)
                        
    #                     recovery_data.append([
    #                         Paragraph('<b>TOTAL</b>', header_style_center),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                         Paragraph(f"<b>{total_amount_recovered:,.2f}</b>", cell_style_right),
    #                         Paragraph(f"<b>{advance.remaining_balance:,.2f}</b>", cell_style_right),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                     ])
    #                 else:
    #                     # No recoveries row
    #                     recovery_data.append([
    #                         Paragraph('-', cell_style_center),
    #                         Paragraph('No recoveries recorded', cell_style),
    #                         Paragraph('-', cell_style_center),
    #                         Paragraph('0.00', cell_style_right),
    #                         Paragraph(f"{advance.remaining_balance:,.2f}", cell_style_right),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                         Paragraph('', cell_style),
    #                     ])

    #                 # Use same column widths as advance info table
    #                 recovery_col_widths = [
    #                     1.1*inch,    # S/N (matches Employee ID)
    #                     1.6*inch,    # Pay Period (matches Employee Name)
    #                     1.0*inch,    # Recovery Date (matches Advance Date)
    #                     1.2*inch,    # Amount Recovered (matches Advance Amount)
    #                     0.9*inch,    # Balance After (matches Installments)
    #                     1.1*inch,    # Remarks span start (matches Installment Amt)
    #                     1.2*inch,    # Remarks span (matches Total Recovered)
    #                     1.3*inch,    # Remarks span (matches Remaining Balance)
    #                     1.0*inch,    # Remarks span end (matches Status)
    #                 ]

    #                 recovery_table = Table(recovery_data, colWidths=recovery_col_widths, repeatRows=1)

    #                 # Add SPAN for Remarks column (columns 5-8) for all rows
    #                 span_styles = [('SPAN', (5, row), (8, row)) for row in range(len(recovery_data))]
                    
    #                 table_style_list = span_styles + [
    #                     ('BACKGROUND', (0, 0), (-1, 0), colors.gray),
    #                     ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
    #                     ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
    #                     ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
    #                     ('FONTSIZE', (0, 0), (-1, 0), 8),
    #                     ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
    #                     ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
    #                     ('FONTSIZE', (0, 1), (-1, -1), 7),
    #                     ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
    #                     ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    #                     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #                     ('LEFTPADDING', (0, 0), (-1, -1), 3),
    #                     ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    #                     ('TOPPADDING', (0, 0), (-1, -1), 4),
    #                     ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    #                 ]
                    
    #                 # Add totals row styling only if there are recoveries
    #                 if recoveries.exists():
    #                     table_style_list.append(('BACKGROUND', (0, -1), (-1, -1), colors.lightgrey))
                    
    #                 recovery_table.setStyle(TableStyle(table_style_list))
                    
    #                 story.append(recovery_table)
    #                 story.append(Spacer(1, 10))
                    
    #                 # Separator line
    #                 separator_style = ParagraphStyle(
    #                     'Separator',
    #                     parent=styles['Normal'],
    #                     fontSize=8,
    #                     alignment=1,
    #                     textColor=colors.grey
    #                 )
    #                 story.append(Paragraph('-' * 150, separator_style))
    #                 story.append(Spacer(1, 15))

    #         # Build PDF
    #         doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
            
    #         # Log the export action
    #         self.log_action(
    #             request=request,
    #             action='EXPORT',
    #             model_name='SalaryAdvance',
    #             record_id=f'pdf_export_company_{company_id}',
    #             changes={'filters': request.query_params.dict()}
    #         )
            
    #         buffer.seek(0)
    #         response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    #         filename = f'{company.name}_Salary_advances_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
    #         response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
    #         return response
            
    #     except Exception as e:
    #         return Response(
    #             {"error": str(e)},
    #             status=status.HTTP_500_INTERNAL_SERVER_ERROR
    #         )
        
    # @require_permission(['salary-advance-management'],['excel_export'])
    # @action(detail=False, methods=['get'], url_path='export-excel')
    # def export_advances_excel(self, request):
    #     """Export salary advances as Excel spreadsheet"""
    #     try:
    #         company_id = request.query_params.get('company_id')
    #         employee_id = request.query_params.get('employee_id')
    #         status_filter = request.query_params.get('status')
    #         start_date = request.query_params.get('start_date')
    #         end_date = request.query_params.get('end_date')
    #         location_id = request.query_params.get('location_id')
    #         detailed_breakdown = request.query_params.get('detailed_breakdown', True)

    #         if detailed_breakdown == 'false':
    #             detailed_breakdown = False
    #         else:
    #             detailed_breakdown = True
            
    #         if not company_id:
    #             return Response(
    #                 {"error": "company_id parameter is required"},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )
            
    #         try:
    #             company = Company.objects.get(id=company_id)
    #         except Company.DoesNotExist:
    #             return Response(
    #                 {"error": f"Company with ID {company_id} not found"},
    #                 status=status.HTTP_404_NOT_FOUND
    #             )
            
    #         # Build queryset
    #         queryset = SalaryAdvance.objects.filter(
    #             employee__employee_company_id=company_id
    #         ).select_related(
    #             'employee__employee_department',
    #             'employee__employee_designation',
    #             'employee__employee_working_location',
    #             'recovery_start_period',
    #             'approved_by'
    #         ).prefetch_related(
    #             Prefetch(
    #                 'recoveries',
    #                 queryset=AdvanceRecovery.objects.select_related('pay_period').order_by('recovery_date')
    #             )
    #         )
            
    #         # Apply filters
    #         if employee_id:
    #             queryset = queryset.filter(employee__employee_id=employee_id)
    #         if status_filter:
    #             queryset = queryset.filter(status=status_filter)
    #         if start_date:
    #             queryset = queryset.filter(advance_date__gte=start_date)
    #         if end_date:
    #             queryset = queryset.filter(advance_date__lte=start_date)
    #         if location_id:
    #             queryset = queryset.filter(employee__employee_working_location__id=location_id)
            
    #         queryset = queryset.order_by('-advance_date')
            
            
    #         # Create workbook
    #         wb = Workbook()
    #         ws = wb.active
    #         ws.title = "Salary Advances"
            
    #         # Define styles
    #         header_font = Font(bold=True, color="FFFFFF", size=11)
    #         header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
    #         header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            
    #         title_font = Font(bold=True, size=14)
    #         title_alignment = Alignment(horizontal="center", vertical="center")
            
    #         border = Border(
    #             left=Side(style='thin'),
    #             right=Side(style='thin'),
    #             top=Side(style='thin'),
    #             bottom=Side(style='thin')
    #         )
            
    #         # Title section
    #         ws.merge_cells('A1:N1')
    #         ws['A1'] = f"{company.name.upper()} - Salary Advance Report"
    #         ws['A1'].font = title_font
    #         ws['A1'].alignment = title_alignment
            
    #         # Filter info
    #         filter_info = f"Generated: {localtime(now()).strftime('%Y-%m-%d %H:%M:%S')}"
    #         if employee_id:
    #             emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
    #             if emp:
    #                 filter_info += f" | Employee: {emp.employee_full_name()} ({employee_id})"
    #         if status_filter:
    #             filter_info += f" | Status: {status_filter}"
    #         if start_date or end_date:
    #             filter_info += f" | Period: {start_date or 'Start'} to {end_date or 'Present'}"
            
    #         ws.merge_cells('A2:N2')
    #         ws['A2'] = filter_info
    #         ws['A2'].alignment = Alignment(horizontal="center")
            
    #         # Summary section
    #         total_advances = queryset.count()
    #         total_amount = queryset.aggregate(Sum('advance_amount'))['advance_amount__sum'] or 0
    #         total_recovered = queryset.aggregate(Sum('total_recovered'))['total_recovered__sum'] or 0
    #         total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
    #         ws.merge_cells('A4:N4')
    #         summary_text = (f"Summary: Total Advances: {total_advances} | "
    #                     f"Total Amount: {total_amount:,.2f} | "
    #                     f"Total Recovered: {total_recovered:,.2f} | "
    #                     f"Outstanding: {total_outstanding:,.2f}")
    #         ws['A4'] = summary_text
    #         ws['A4'].font = Font(bold=True)
    #         ws['A4'].alignment = Alignment(horizontal="center")
            
    #         # Headers with updated column order
    #         headers = [
    #             'S/N',
    #             'Employee ID',
    #             'Employee Name',
    #             'Department',
    #             'Designation',
    #             'Location',
    #             'Advance Date',
    #             'Amount',
    #             'Recovery Start',
    #             'Installments',
    #             'Installment Amount',
    #             'Recovered',
    #             'Balance',
    #             'Status',
    #             'Approved By',
    #             'Approved Date',
    #             'Reason'
    #         ]
            
    #         row = 6
    #         for col, header in enumerate(headers, start=1):
    #             cell = ws.cell(row=row, column=col, value=header)
    #             cell.font = header_font
    #             cell.fill = header_fill
    #             cell.alignment = header_alignment
    #             cell.border = border
            
    #         # Data rows
    #         row = 7
    #         for idx, advance in enumerate(queryset, start=1):
    #             ws.cell(row=row, column=1, value=idx)
    #             ws.cell(row=row, column=2, value=advance.employee.employee_id)
    #             ws.cell(row=row, column=3, value=advance.employee.employee_full_name())
    #             ws.cell(row=row, column=4, value=advance.employee.employee_department.name if advance.employee.employee_department else 'N/A')
    #             ws.cell(row=row, column=5, value=advance.employee.employee_designation.title if advance.employee.employee_designation else 'N/A')
    #             ws.cell(row=row, column=6, value=advance.employee.employee_working_location.name if advance.employee.employee_working_location else 'N/A')
    #             ws.cell(row=row, column=7, value=advance.advance_date.strftime('%Y-%m-%d'))
    #             ws.cell(row=row, column=8, value=float(advance.advance_amount))
    #             ws.cell(row=row, column=9, value=advance.recovery_start_period.period_name if advance.recovery_start_period else 'N/A')
    #             ws.cell(row=row, column=10, value=advance.recovery_installments)
    #             ws.cell(row=row, column=11, value=float(advance.installment_amount))
    #             ws.cell(row=row, column=12, value=float(advance.total_recovered))
    #             ws.cell(row=row, column=13, value=float(advance.remaining_balance))
    #             ws.cell(row=row, column=14, value=advance.get_status_display())
    #             ws.cell(row=row, column=15, value=advance.approved_by.employee_full_name() if advance.approved_by else 'N/A')
    #             ws.cell(row=row, column=16, value=advance.approved_at.strftime('%Y-%m-%d %H:%M') if advance.approved_at else 'N/A')
    #             ws.cell(row=row, column=17, value=advance.reason or '')
                
    #             # Apply borders and alignment
    #             for col in range(1, 18):
    #                 cell = ws.cell(row=row, column=col)
    #                 cell.border = border
    #                 if col == 1:  # S/N
    #                     cell.alignment = Alignment(horizontal="center")
    #                 elif col in [8, 11, 12, 13]:  # Amount columns
    #                     cell.alignment = Alignment(horizontal="right")
    #                     cell.number_format = '#,##0.00'
    #                 elif col == 10:  # Installments
    #                     cell.alignment = Alignment(horizontal="center")
                
    #             row += 1

    #         totals_row = row
    #         ws.cell(row=totals_row, column=1, value='TOTAL').font = Font(bold=True)
    #         ws.cell(row=totals_row, column=8, value=float(total_amount)).font = Font(bold=True)
    #         ws.cell(row=totals_row, column=8).number_format = '#,##0.00'
    #         ws.cell(row=totals_row, column=12, value=float(total_recovered)).font = Font(bold=True)
    #         ws.cell(row=totals_row, column=12).number_format = '#,##0.00'
    #         ws.cell(row=totals_row, column=13, value=float(total_outstanding)).font = Font(bold=True)
    #         ws.cell(row=totals_row, column=13).number_format = '#,##0.00'
    #         totals_fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
    #         for col in range(1, 18):
    #             cell = ws.cell(row=totals_row, column=col)
    #             cell.fill = totals_fill
    #             cell.border = border
    #             if col in [8, 12, 13]:
    #                 cell.alignment = Alignment(horizontal="right")
    #             elif col == 1:
    #                 cell.alignment = Alignment(horizontal="center")
            
    #         # Auto-adjust column widths
    #         column_widths = {
    #             'A': 6,   # S/N
    #             'B': 12,  # Employee ID
    #             'C': 20,  # Employee Name
    #             'D': 15,  # Department
    #             'E': 15,  # Designation
    #             'F': 15,  # Location
    #             'G': 12,  # Advance Date
    #             'H': 12,  # Amount
    #             'I': 15,  # Recovery Start
    #             'J': 12,  # Installments
    #             'K': 15,  # Installment Amount
    #             'L': 12,  # Recovered
    #             'M': 12,  # Balance
    #             'N': 15,  # Status
    #             'O': 20,  # Approved By
    #             'P': 18,  # Approved Date
    #             'Q': 30   # Reason
    #         }
            
    #         for col_letter, width in column_widths.items():
    #             ws.column_dimensions[col_letter].width = width
            
    #         # Freeze panes (freeze first row and first column)
    #         ws.freeze_panes = 'B7'

    #         # Detailed breakdown sheets for each employee
    #         if detailed_breakdown:
    #             # Group advances by employee
    #             employee_advances = {}
    #             for advance in queryset:
    #                 emp_key = advance.employee.employee_id
    #                 if emp_key not in employee_advances:
    #                     employee_advances[emp_key] = {
    #                         'employee': advance.employee,
    #                         'advances': []
    #                     }
    #                 employee_advances[emp_key]['advances'].append(advance)
                
    #             for emp_id, data in employee_advances.items():
    #                 employee = data['employee']
    #                 advances = data['advances']
                    
    #                 # Create sheet name (max 31 characters for Excel)
    #                 emp_name = employee.employee_full_name()[:15]
    #                 sheet_name = f"{emp_name} ({emp_id})"[:31]
                    
    #                 # Create new sheet
    #                 ws_emp = wb.create_sheet(title=sheet_name)
                    
    #                 # Employee header info
    #                 ws_emp.merge_cells('A1:F1')
    #                 ws_emp['A1'] = f"{employee.employee_full_name()} ({employee.employee_id})"
    #                 ws_emp['A1'].font = Font(bold=True, size=14)
    #                 ws_emp['A1'].alignment = Alignment(horizontal="center")
                    
    #                 ws_emp.merge_cells('A2:F2')
    #                 dept_name = employee.employee_department.name if employee.employee_department else 'N/A'
    #                 desig_name = employee.employee_designation.title if employee.employee_designation else 'N/A'
    #                 ws_emp['A2'] = f"{dept_name} | {desig_name}"
    #                 ws_emp['A2'].font = Font(bold=True, size=11)
    #                 ws_emp['A2'].alignment = Alignment(horizontal="center")
                    
    #                 current_row = 4
                    
    #                 for advance in advances:
    #                     recoveries = advance.recoveries.all()
                        
    #                     # Advance info header
    #                     ws_emp.merge_cells(f'A{current_row}:F{current_row}')
    #                     ws_emp[f'A{current_row}'] = f"Advance Date: {advance.advance_date.strftime('%Y-%m-%d')} | Amount: {advance.advance_amount:,.2f} | Status: {advance.get_status_display()}"
    #                     ws_emp[f'A{current_row}'].font = Font(bold=True, color="FFFFFF")
    #                     ws_emp[f'A{current_row}'].fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
    #                     ws_emp[f'A{current_row}'].alignment = Alignment(horizontal="center")
    #                     current_row += 1
                        
    #                     # Advance summary table headers
    #                     advance_headers = ['Advance Amount', 'Installments', 'Installment Amt', 'Total Recovered', 'Remaining Balance', 'Approved By']
    #                     for col, header in enumerate(advance_headers, start=1):
    #                         cell = ws_emp.cell(row=current_row, column=col, value=header)
    #                         cell.font = Font(bold=True, color="FFFFFF")
    #                         cell.fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    #                         cell.alignment = Alignment(horizontal="center")
    #                         cell.border = border
    #                     current_row += 1
                        
    #                     # Advance summary data
    #                     advance_data = [
    #                         float(advance.advance_amount),
    #                         advance.recovery_installments,
    #                         float(advance.installment_amount),
    #                         float(advance.total_recovered),
    #                         float(advance.remaining_balance),
    #                         advance.approved_by.employee_full_name() if advance.approved_by else 'N/A'
    #                     ]
    #                     for col, value in enumerate(advance_data, start=1):
    #                         cell = ws_emp.cell(row=current_row, column=col, value=value)
    #                         cell.border = border
    #                         if col in [1, 3, 4, 5]:
    #                             cell.number_format = '#,##0.00'
    #                             cell.alignment = Alignment(horizontal="right")
    #                         else:
    #                             cell.alignment = Alignment(horizontal="center")
    #                     current_row += 2
                        
    #                     # Recovery details header
    #                     ws_emp[f'A{current_row}'] = "Recovery Details"
    #                     ws_emp[f'A{current_row}'].font = Font(bold=True, size=11)
    #                     current_row += 1
                        
    #                     # Recovery table headers
    #                     recovery_headers = ['S/N', 'Pay Period', 'Recovery Date', 'Amount Recovered', 'Balance After', 'Remarks']
    #                     for col, header in enumerate(recovery_headers, start=1):
    #                         cell = ws_emp.cell(row=current_row, column=col, value=header)
    #                         cell.font = Font(bold=True, color="FFFFFF")
    #                         cell.fill = PatternFill(start_color="808080", end_color="808080", fill_type="solid")
    #                         cell.alignment = Alignment(horizontal="center")
    #                         cell.border = border
    #                     current_row += 1
                        
    #                     if recoveries.exists():
    #                         running_balance = advance.advance_amount
    #                         total_amount_recovered = 0
                            
    #                         for idx, recovery in enumerate(recoveries, start=1):
    #                             running_balance -= recovery.amount_recovered
    #                             total_amount_recovered += recovery.amount_recovered
                                
    #                             recovery_data = [
    #                                 idx,
    #                                 recovery.pay_period.period_name if recovery.pay_period else 'N/A',
    #                                 recovery.recovery_date.strftime('%Y-%m-%d'),
    #                                 float(recovery.amount_recovered),
    #                                 float(max(running_balance, 0)),
    #                                 recovery.remarks[:50] if recovery.remarks else ''
    #                             ]
                                
    #                             for col, value in enumerate(recovery_data, start=1):
    #                                 cell = ws_emp.cell(row=current_row, column=col, value=value)
    #                                 cell.border = border
    #                                 if col in [4, 5]:
    #                                     cell.number_format = '#,##0.00'
    #                                     cell.alignment = Alignment(horizontal="right")
    #                                 elif col in [1, 3]:
    #                                     cell.alignment = Alignment(horizontal="center")
    #                             current_row += 1
                            
    #                         # Totals row
    #                         totals_data = ['TOTAL', '', '', float(total_amount_recovered), float(advance.remaining_balance), '']
    #                         for col, value in enumerate(totals_data, start=1):
    #                             cell = ws_emp.cell(row=current_row, column=col, value=value)
    #                             cell.font = Font(bold=True)
    #                             cell.fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
    #                             cell.border = border
    #                             if col in [4, 5]:
    #                                 cell.number_format = '#,##0.00'
    #                                 cell.alignment = Alignment(horizontal="right")
    #                             elif col == 1:
    #                                 cell.alignment = Alignment(horizontal="center")
    #                         current_row += 1
    #                     else:
    #                         # No recoveries row
    #                         ws_emp.cell(row=current_row, column=1, value='-').alignment = Alignment(horizontal="center")
    #                         ws_emp.cell(row=current_row, column=2, value='No recoveries recorded')
    #                         ws_emp.cell(row=current_row, column=3, value='-').alignment = Alignment(horizontal="center")
    #                         ws_emp.cell(row=current_row, column=4, value=0).number_format = '#,##0.00'
    #                         ws_emp.cell(row=current_row, column=5, value=float(advance.remaining_balance)).number_format = '#,##0.00'
    #                         ws_emp.cell(row=current_row, column=6, value='')
    #                         for col in range(1, 7):
    #                             ws_emp.cell(row=current_row, column=col).border = border
    #                         current_row += 1
                        
    #                     current_row += 2  # Space between advances
                    
    #                 # Set column widths for employee sheet
    #                 emp_col_widths = {'A': 18, 'B': 25, 'C': 15, 'D': 18, 'E': 18, 'F': 30}
    #                 for col_letter, width in emp_col_widths.items():
    #                     ws_emp.column_dimensions[col_letter].width = width

    #         # Save to buffer
    #         buffer = io.BytesIO()
    #         wb.save(buffer)
            
    #         # Log the export action
    #         self.log_action(
    #             request=request,
    #             action='EXPORT',
    #             model_name='SalaryAdvance',
    #             record_id=f'excel_export_company_{company_id}',
    #             changes={'filters': request.query_params.dict()}
    #         )
            
    #         buffer.seek(0)
    #         response = HttpResponse(
    #             buffer.getvalue(),
    #             content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    #         )
    #         filename = f'{company.name}_Salary_Advances_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.xlsx'
    #         response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
    #         return response
            
    #     except Exception as e:
    #         return Response(
    #             {"error": str(e)},
    #             status=status.HTTP_500_INTERNAL_SERVER_ERROR
    #         )

    # @require_permission(['salary-advance-management'], ['export'])
    # @action(detail=False, methods=['get'], url_path='export-employee-advance-periods')
    # def export_employee_advance_period_details(self, request):
    #     try:
    #         # Extract query parameters
    #         export_type = request.query_params.get('export_type', 'PDF').upper()
    #         company_id = request.query_params.get('company_id')
    #         employee_id = request.query_params.get('employee_id')
    #         status_filter = request.query_params.get('status')
    #         location_id = request.query_params.get('location_id')
    #         pay_period_id = request.query_params.get('pay_period_id')

    #         advance_analytics = AdvanceAnalytics(request)

    #         if not company_id:
    #             return Response(
    #                 {"error": "company_id parameter is required"},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )
    #         try:
    #             company = Company.objects.get(id=company_id)
    #         except Company.DoesNotExist:
    #             return Response(
    #                 {"error": f"Company with ID {company_id} not found"},
    #                 status=status.HTTP_404_NOT_FOUND
    #             )
            
    #         valid_statuses = ['PENDING', 'APPROVED', 'PAID', 'RECOVERED', 'REJECTED', 'CANCELLED']
    #         if status_filter and status_filter.upper() not in valid_statuses:
    #             return Response(
    #                 {"error": f"Invalid status. Must be one of: {', '.join(valid_statuses)}"},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )
            
    #         if pay_period_id:
    #             try:
    #                 PayPeriod.objects.get(id=pay_period_id, company=company)
    #             except PayPeriod.DoesNotExist:
    #                 return Response(
    #                     {"error": f"Pay period with ID {pay_period_id} not found for this company"},
    #                     status=status.HTTP_404_NOT_FOUND
    #                 )
            
    #         if export_type == 'PDF':
    #             response = advance_analytics.export_employee_advance_period_details_pdf(
    #                 company=company,
    #                 employee_id=employee_id,
    #                 status_filter=status_filter.upper() if status_filter else None,
    #                 location_id=location_id,
    #                 pay_period_id=pay_period_id
    #             )
    #         elif export_type == 'EXCEL':
    #             response = advance_analytics.export_employee_advance_period_details_excel(
    #                 company=company,
    #                 employee_id=employee_id,
    #                 status_filter=status_filter.upper() if status_filter else None,
    #                 location_id=location_id,
    #                 pay_period_id=pay_period_id
    #             )
    #         else:
    #             return Response(
    #                 {"error": "export_type must be 'PDF' or 'EXCEL'"},
    #                 status=status.HTTP_400_BAD_REQUEST
    #             )
            
    #         # Log the action
    #         self.log_action(
    #             request=request,
    #             action='EXPORT',
    #             model_name='AdvanceAnalytics',
    #             record_id=f'period_details_export_{export_type.lower()}_company_{company_id}',
    #             changes={'filters': request.query_params.dict()}
    #         )
            
    #         return response
            
    #     except Exception as e:
    #         return Response(
    #             {"error": str(e)},
    #             status=status.HTTP_500_INTERNAL_SERVER_ERROR
    #         )
        
    # @require_permission(['salary-advance-management'],['export'])
    # @action(detail=True,methods=['get'])
    # def export_salary_advance_signatory_details(self,request,pk=None):
    #     try:
    #         salary_advance_utils = SalaryAdvanceUtils(request)
    #         return salary_advance_utils.export_advance_signatory_details(pk)
    #     except Exception as e:
    #         return Response({'error': f'Error exporting salary advance signatory details: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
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