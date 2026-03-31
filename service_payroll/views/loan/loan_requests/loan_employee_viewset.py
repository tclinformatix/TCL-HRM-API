from django.db import transaction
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


class EmployeeLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for employee loan.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request,filter_status='PENDING'):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLoan.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations,
                                            status=filter_status).select_related(
            'employee', 'loan_type', 'approved_by'
        ).all()
    
    @require_permission(['employee-loan-request'],['create','update'])
    @action(detail=False, methods=['get'])
    def fetch_employee_utils(self, request):
        try:
            utils = LoanUtils(request)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='all'
            )
            return Response(utils.fetch_employee_utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':'Error fetching employee utils in employee loan requests'},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all loans"""

        # Apply filters
        status_filter = request.query_params.get('status','PENDING')
        employee_id = request.query_params.get('employee_id')
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')

        queryset = self.get_queryset(request,status_filter)

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        if start_date:
            queryset = queryset.filter(loan_date__gte=start_date)

        if end_date:
            queryset = queryset.filter(loan_date__lte=end_date)

        # Order by most recent first
        queryset = queryset.order_by('-created_at')

        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['employee-loan-request'],['view'])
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

    @require_permission(['employee-loan-request'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_employee_loan(self, request):
        """Fetch loans of employee"""
        
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id = request.user.username)
        except:
            return Response({'error':f'No employee found with the ID: {request.user.username}'},status=status.HTTP_400_BAD_REQUEST)

        try:
            request_id = request.query_params.get('request_id',None)
            queryset = EmployeeLoan.objects.filter(employee=employee).order_by('-pk')
            if request_id:
                queryset = queryset.filter(id=request_id)
            serializer = EmployeeLoanSerializer(queryset, many=True)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'employee_{employee.employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-loan-request'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan(self, request):
        """Create a new loan"""
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                create_data = loan_util.create_employee_loan_request()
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

    @require_permission(['employee-loan-request'],['update'])
    @action(detail=True, methods=['put'])
    def update_loan(self, request, pk=None):
        """Update a loan"""
        try:
            
            loan_util = LoanUtils(request)
            with transaction.atomic():
                update_data = loan_util.update_employee_loan_request(pk)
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

    @require_permission(['employee-loan-request'],['delete'])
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