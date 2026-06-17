from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission
from ....utils._utils_loan.utils_loan_creation_workflow import LoanUtils
from ....utils.utils_loan import LoanAnalytics
from system_manager.utils.pagination import Pagination


class LoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing loan  with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request,filter_status=''):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        if filter_status:
            return EmployeeLoan.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations,
                                                status=filter_status).select_related(
                'employee', 'loan_type', 'approved_by'
            ).all()
        else:
            return EmployeeLoan.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
                'employee', 'loan_type', 'approved_by'
            ).all()

    @require_permission(['loan-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all loan"""

        # Apply filters
        status_filter = request.query_params.get('status','')
        loan_type_id = request.query_params.get('loan_type_id')
        employee_id = request.query_params.get('employee_id')
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        company_id = request.query_params.get('company_id')
        search = request.query_params.get('search')

        queryset = self.get_queryset(request,status_filter)

        if company_id:
            queryset = queryset.filter(employee__employee_company__id=company_id)

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        if start_date:
            queryset = queryset.filter(loan_date__gte=start_date)

        if end_date:
            queryset = queryset.filter(loan_date__lte=end_date)

        if loan_type_id:
            queryset = queryset.filter(loan_type__id=loan_type_id)

        if search:
            queryset = queryset.filter(
                Q(employee__employee_id__icontains=search)|
                Q(loan_type__loan_name__icontains=search)|
                Q(loan_type__loan_code__icontains=search)|
                Q(employee__employee_first_name__icontains=search)|
                Q(employee__employee_middle_name__icontains=search)|
                Q(employee__employee_last_name__icontains=search)|
                Q(status__icontains=search)
            )

        # Order by most recent first
        queryset = queryset.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = EmployeeLoanSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='all'
        )

        return Response(data)
    
    @require_permission(['loan-management'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_loan_utils(self,request):
        try:
            utils = LoanUtils(request)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeLoan',
                record_id='all'
            )
            return Response(utils.fetch_utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':'Error fetching loan utils in loan management'},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_loan(self, request, pk=None):
        """Fetch a single loan by ID"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)
            serializer = EmployeeLoanSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['loan-management'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan(self, request):
        """Create a new loan"""
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                create_data = loan_util.create_loan_request()
                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeLoan',
                    record_id=str(create_data['id'])
                )

                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['update'])
    @action(detail=True, methods=['put'])
    def update_loan(self, request, pk=None):
        """Update a loan"""
        try:
            
            loan_util = LoanUtils(request)
            with transaction.atomic():
                update_data = loan_util.update_loan_request(pk)
                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=str(update_data['id']),  
                )


            return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['loan-management'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_loan(self, request, pk=None):
        """Delete a loan"""
        try:
            loan_util = LoanUtils(request)
            # Only allow deletion of pending loan
            with transaction.atomic():
                
                deleted_data = loan_util.delete_loan_request(pk)
                if 'error' in deleted_data or 'id' not in deleted_data:
                    return Response(deleted_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeLoan',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['loan-management'],['bulk_upload'])
    @action(detail=False, methods=['get'])
    def download_loan_template(self, request):
        """Download Excel template for bulk loan creation (FIXED loan types only)"""
        try:
            loan_util = LoanUtils(request)
            # Log the bulk upload action
            self.log_action(
                request=self.request,
                action='BULK_LOAN_TEMPLATE_DOWNLOAD',
                model_name='EmployeeLoan',
                record_id='bulk'
            )
            return loan_util.download_bulk_loan_template()         
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['loan-management'],['bulk_upload'])
    @action(detail=False, methods=['post'])
    def upload_bulk_loans(self, request):
        """Upload and create employee loans in bulk with auto-approval"""
        try:
            loan_util = LoanUtils(request)
            response = loan_util.upload_bulk_loan()
            self.log_action(
                request=self.request,
                action='BULK_LOAN_UPLOAD',
                model_name='EmployeeLoan',
                record_id='bulk'
            )
            return Response(response,status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['loan-management'],['export'])
    @action(detail=False, methods=['get'], url_path='export-pdf')
    def export_loans_pdf(self, request):
        """Export employee loans as PDF report"""
        try:
            loan_util = LoanUtils(request)
            response = loan_util.export_loan_pdf()
            self.log_action(
                request=self.request,
                action='EXPORT',
                model_name='EmployeeLoan',
                record_id=f"excel_export_company_{self.request.query_params.get('company_id')}",
                changes={'filters': self.request.query_params.dict()}
            )
            return response
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['loan-management'],['excel_export'])
    @action(detail=False, methods=['get'], url_path='export-excel')
    def export_loans_excel(self, request):
        """Export employee loans as Excel spreadsheet"""
        try:
            loan_util = LoanUtils(request)
            response = loan_util.export_loan_excel()
            self.log_action(
                request=self.request,
                action='EXPORT',
                model_name='EmployeeLoan',
                record_id=f"excel_export_company_{self.request.query_params.get('company_id')}",
                changes={'filters': self.request.query_params.dict()}
            )
            return response
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['loan-management'],['export'])
    @action(detail=False, methods=['get'], url_path='export-employee-loan-periods')
    def export_employee_loan_period_details(self, request):
        try:
            export_type = request.query_params.get('export_type', 'PDF').upper()
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            status_filter = request.query_params.get('status')
            location_id = request.query_params.get('location_id')
            pay_period_id = request.query_params.get('pay_period_id')
            
            loan_analytics = LoanAnalytics(request=request)

            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": f"Company with ID {company_id} not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            if export_type == 'PDF':
                response = loan_analytics.export_employee_loan_period_details_pdf(
                    company=company,
                    employee_id=employee_id,
                    status_filter=status_filter,
                    location_id=location_id,
                    pay_period_id=pay_period_id
                )
            elif export_type == 'EXCEL':
                response = loan_analytics.export_employee_loan_period_details_excel(
                    company=company,
                    employee_id=employee_id,
                    status_filter=status_filter,
                    location_id=location_id,
                    pay_period_id=pay_period_id
                )
            else:
                return Response(
                    {"error": "export_type must be 'PDF' or 'EXCEL'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='LoanAnalytics',
                record_id=f'period_details_export_{export_type.lower()}_company_{company_id}',
                changes={'filters': request.query_params.dict()}
            )
            
            return response
            
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['loan-management'],['export'])
    @action(detail=True,methods=['get'])
    def export_loan_signatory_details(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            return loan_utils.export_loan_signatory_details(pk)
        except Exception as e:
            return Response({'error': f'Error exporting loan signatory details: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-management'], ['view'])
    @action(detail=True, methods=['get'])
    def get_loan_periodic_breakdown(self, request, pk=None):
        try:
            pay_period_id = request.query_params.get('pay_period_id', None)
            if pay_period_id:
                pay_period_id = int(pay_period_id)

            loan_analytics = LoanAnalytics(request)
            data = loan_analytics.get_single_loan_periodic_breakdown(
                loan_id=pk,
                pay_period_id=pay_period_id
            )

            if data is None:
                return Response(
                    {'error': 'Loan or pay period not found.'},
                    status=status.HTTP_404_NOT_FOUND
                )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f'Error fetching loan periodic breakdown: {str(e)}'},
                status=status.HTTP_400_BAD_REQUEST
            )