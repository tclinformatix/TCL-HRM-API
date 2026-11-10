from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import (
    SalaryAdvance, SalaryAdvanceListSerializer, SalaryAdvanceSerializer,
    with_advance_disbursed_total,
)
from employee.models import EmployeeBasicInformation
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission
from ....utils.utils_salary_advance.utils_salary_advance_creation_workflow import SalaryAdvanceUtils
from ....utils.utils_salary_advance.utils_salary_advance_statistics import SalaryAdvanceStatistics
from system_manager.utils.pagination import Pagination
from system_manager.utils.error_handler import flatten_error

class EmployeeSalaryAdvanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Guarded by ``employee-salary-advance-request`` OR ``my-advances`` — see
    EmployeeLoanViewSet for the reasoning.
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

    @require_permission(['employee-salary-advance-request', 'my-advances'], ['view'])
    @action(detail=False, methods=['get'])
    def my_portfolio(self, request):
        """Every advance the caller holds, with the recovery schedule and what
        comes out of the next payslip. Mirrors EmployeeLoanViewSet.my_portfolio."""
        try:
            employee = self._current_employee(request)
        except EmployeeBasicInformation.DoesNotExist:
            return Response(
                {'error': f'No employee found with the ID: {request.user.username}'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            data = SalaryAdvanceStatistics(request).employee_portfolio(employee)

            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'my_portfolio_{employee.employee_id}',
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-salary-advance-request', 'my-advances'], ['create', 'update'])
    @action(detail=False, methods=['get'])
    def advance_headroom(self, request):
        """How much the caller may advance against ``?recovery_start_period=``, and the
        projected salary for that period it is measured against."""
        from ....utils.utils_salary_advance.utils_advance_headroom import headroom_for

        try:
            employee = self._current_employee(request)
        except EmployeeBasicInformation.DoesNotExist:
            return Response(
                {'error': f'No employee found with the ID: {request.user.username}'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            data = headroom_for(
                employee,
                request.query_params.get('recovery_start_period'),
                request.query_params.get('exclude_advance'),
            )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-salary-advance-request', 'my-advances'],['create','update'])
    @action(detail=False, methods=['get'])
    def fetch_employee_utils(self, request):
        try:
            utils = SalaryAdvanceUtils(request)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayPeriod',
                record_id='all'
            )
            return Response(utils.fetch_employee_utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error fetching employee utils in employee salary advance {str(e)}'},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-salary-advance-request', 'my-advances'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_advance(self, request, pk=None):
        """Fetch a single salary advance by ID"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)
            PrivateUserData.can_action(self.request,advance.employee.employee_company.pk)
            if advance.employee.employee_id != request.user.username:
                return Response({'error':'Permission Denied'},status=status.HTTP_401_UNAUTHORIZED)
                
            serializer = SalaryAdvanceSerializer(advance,context={'request': self.request,'all_false':True})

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

    @require_permission(['employee-salary-advance-request', 'my-advances'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_employee_salary_advance(self, request):
        """Fetch salary advances of employee"""
        
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id = request.user.username)
        except:
            return Response({'error':f'No employee found with the ID: {request.user.username}'},status=status.HTTP_400_BAD_REQUEST)
        try:
            PrivateUserData.can_action(self.request,employee.employee_company.pk)
            queryset = SalaryAdvance.objects.filter(employee=employee).order_by('-pk')

            status_filter = request.query_params.get('status')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            pay_period_id = request.query_params.get('pay_period_id')

            if status_filter:
                queryset = queryset.filter(status=status_filter)

            if start_date:
                queryset = queryset.filter(advance_date__gte=start_date)

            if end_date:
                queryset = queryset.filter(advance_date__lte=end_date)

            if pay_period_id:
                queryset = queryset.filter(recovery_start_period_id=pay_period_id)

            # Order by most recent first
            queryset = with_advance_disbursed_total(queryset).order_by('-created_at')

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer =SalaryAdvanceListSerializer(page,many=True)
            data = paginator.get_paginated_response(serializer.data)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'employee_{employee.employee_id}'
            )

            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-salary-advance-request', 'my-advances'],['create'])
    @action(detail=False, methods=['post'])
    def create_advance(self, request):
        """Create a new salary advance"""
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                create_data = salary_advance_util.create_employee_salary_advance_request()
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryAdvance',
                    record_id=str(create_data['id'])
                )

                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-salary-advance-request', 'my-advances'],['update'])
    @action(detail=True, methods=['put'])
    def update_advance(self, request, pk=None):
        """Update a salary advance"""
        try:
            
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                update_data = salary_advance_util.update_employee_salary_advance_request(pk)                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(update_data['id']),  
                )
            return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-salary-advance-request', 'my-advances'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_advance(self, request, pk=None):
        """Delete a salary advance"""
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                deleted_data = salary_advance_util.delete_salary_advance_request(pk)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAdvance',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-salary-advance-request', 'my-advances'],['submit'])
    @action(detail=True, methods=['post'])
    def submit_advance(self, request,pk=None):
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                data = salary_advance_util.submit(salary_advance_id=pk,all_false=True)
                # Log the create action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(data['id'])
                )
                return Response(data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)