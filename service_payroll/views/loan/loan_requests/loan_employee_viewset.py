from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from manage_permissions.manage_permission_decorators import require_permission
from ....utils._utils_loan.utils_loan_creation_workflow import LoanUtils
from ....utils._utils_loan.utils_loan_statistics import EmployeeLoanStatistics
from ....utils._utils_loan.utils_loan_schedule import schedule_payload
from system_manager.utils.pagination import Pagination
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData


class EmployeeLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for employee loan.

    Guarded by ``employee-loan-request`` OR ``my-loans``: the self-service
    portal at /loan/my-loans drives these same endpoints, so holding either
    feature is enough. One create path means one set of validations — including
    the loan type's installment and amount ceilings — regardless of which page
    the applicant came from.
    """
    permission_classes = [IsAuthenticated]

    def _current_employee(self, request):
        """The caller's own employee record, within their company scope."""
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(
            employee_id=request.user.username,
            employee_company__in=companies,
            employee_working_location__in=locations,
        )

    @require_permission(['employee-loan-request', 'my-loans'], ['view'])
    @action(detail=False, methods=['get'])
    def my_portfolio(self, request):
        """Every loan the caller holds, with the schedule and the next deduction.

        The one call the self-service page needs: balances, what is still
        awaiting approval, the repayment schedule of each active loan, and how
        much comes out of the next payslip.
        """
        try:
            employee = self._current_employee(request)
        except EmployeeBasicInformation.DoesNotExist:
            return Response(
                {'error': f'No employee found with the ID: {request.user.username}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            data = EmployeeLoanStatistics(request).employee_portfolio(employee)

            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'my_portfolio_{employee.employee_id}',
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request', 'my-loans'], ['create','update'])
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
            return Response(utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':'Error fetching utils'},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request', 'my-loans'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_loan(self, request, pk=None):
        """Fetch a single loan by ID"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)
            PrivateUserData.can_action(self.request,loan.employee.employee_company.pk)
            if loan.employee.employee_id != request.user.username:
                return Response({'error':'Permission Denied'},status=status.HTTP_401_UNAUTHORIZED)
            serializer = EmployeeLoanSerializer(loan,context={'request': self.request,'all_false':True})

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

    @require_permission(['employee-loan-request', 'my-loans'], ['view'])
    @action(detail=True, methods=['get'], url_path='installment-schedule')
    def installment_schedule(self, request, pk=None):
        """The borrower's own amortization table for one of their loans.

        Same payload the management endpoint returns, behind the same ownership
        check ``fetch_loan`` applies — a borrower may read their own schedule and
        nobody else's.
        """
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)
            PrivateUserData.can_action(self.request, loan.employee.employee_company.pk)
            if loan.employee.employee_id != request.user.username:
                return Response({'error': 'Permission Denied'},
                                status=status.HTTP_401_UNAUTHORIZED)
            return Response(schedule_payload(loan), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request', 'my-loans'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_employee_loan(self, request):
        """Fetch loans of employee"""
        
        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id = request.user.username)
        except:
            return Response({'error':f'No employee found with the ID: {request.user.username}'},status=status.HTTP_400_BAD_REQUEST)

        try:
            PrivateUserData.can_action(self.request,employee.employee_company.pk)
            queryset = EmployeeLoan.objects.filter(employee=employee).order_by('-pk')

            queryset = queryset.order_by('-created_at')
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeLoanListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'employee_{employee.employee_id}'
            )

            return Response(data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-loan-request', 'my-loans'],['create','update'])
    @action(detail=False, methods=['get'])
    def suggestive_recovery_date(self, request):
        """Suggest a recovery start date for a new loan of the given loan type"""
        loan_type_id = request.query_params.get('loan_type')
        if not loan_type_id:
            return Response({'error': 'loan_type is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=request.user.username)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': f'No employee found with the ID: {request.user.username}'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            loan_util = LoanUtils(request)
            data = loan_util.suggestive_recovery_date(employee, loan_type_id)

            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'suggestive_recovery_date_{employee.employee_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request', 'my-loans'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan(self, request):
        """Create a new loan"""
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                create_data = loan_util.create_employee_loan_request()
                            # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeLoan',
                    record_id=str(create_data['id'])
                )

                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request', 'my-loans'],['update'])
    @action(detail=True, methods=['patch'])
    def update_loan(self, request, pk=None):
        """Update a loan"""
        try:
            
            loan_util = LoanUtils(request)
            with transaction.atomic():
                update_data = loan_util.update_employee_loan_request(pk)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=str(update_data['id']),  
                )


            return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-loan-request', 'my-loans'],['submit'])
    @action(detail=True, methods=['post'])
    def submit(self, request,pk=None):
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                data = loan_util.submit(loan_id=pk,all_false=True,own_only=True)
                # Log the create action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=str(data['id'])
                )

                return Response(data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-loan-request', 'my-loans'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_loan(self, request, pk=None):
        """Delete a loan"""
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                deleted_data = loan_util.delete_loan_request(pk,own_only=True)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeLoan',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)