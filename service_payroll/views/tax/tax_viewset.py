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

            fiscal_start_year = request.query_params.get('fiscal_start_year', None)
            fiscal_end_year = request.query_params.get('fiscal_end_year', None)

            if fiscal_end_year and not fiscal_start_year:
                return Response(
                    {'error': "Must provide fiscal start year for a given end year"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate format YYYY-MM-DD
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

            # Convert to datetime
            start_date = datetime.strptime(fiscal_start_year, "%Y-%m-%d").date() if fiscal_start_year else None
            end_date = datetime.strptime(fiscal_end_year, "%Y-%m-%d").date() if fiscal_end_year else None

            if start_date and end_date:
                # Get all payroll runs that overlap the given range
                queryset = queryset.filter(
                    Q(fiscal_start_year__gte=start_date, fiscal_end_year__lte=end_date)
                )

            serializer = PayrollRunSerializer(queryset, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch payroll runs: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['GET'])
    def fiscal_year_summary(self, request):
        """Get net salary and total tax deducted for a selected fiscal year"""
        try:
            fiscal_start_year = request.query_params.get('fiscal_start_year')
            fiscal_end_year = request.query_params.get('fiscal_end_year')

            if not fiscal_start_year or not fiscal_end_year:
                return Response(
                    {'error': "Both fiscal_start_year and fiscal_end_year are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate format YYYY-MM-DD
            date_pattern = r"^\d{4}-\d{2}-\d{2}$"
            if not re.match(date_pattern, fiscal_start_year) or not re.match(date_pattern, fiscal_end_year):
                return Response(
                    {'error': "Invalid date format. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            start_date = datetime.strptime(fiscal_start_year, "%Y-%m-%d").date()
            end_date = datetime.strptime(fiscal_end_year, "%Y-%m-%d").date()

            queryset = self.get_queryset(request)
            payroll_runs = queryset.filter(
                fiscal_start_year__gte=start_date,
                fiscal_end_year__lte=end_date
            ).distinct()

            # Calculate totals from PayrollRecord
            total_net_salary = Decimal('0.00')
            total_tax_deducted = Decimal('0.00')
            
            for payroll_run in payroll_runs:
                # Get payroll records for this run
                payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run)
                
                for record in payroll_records:
                    total_net_salary += record.net_salary or Decimal('0.00')
                    
                    # Calculate total tax from tax_deductions JSON field
                    if record.tax_deductions:
                        for key, value in record.tax_deductions.items():
                            try:
                                total_tax_deducted += Decimal(str(value))
                            except (ValueError, TypeError):
                                continue

            response_data = {
                'fiscal_year': {
                    'start_date': start_date,
                    'end_date': end_date
                },
                'total_net_salary': total_net_salary,
                'total_tax_deducted': total_tax_deducted,
                'payroll_runs_count': payroll_runs.count(),
                'payroll_runs': []
            }

            # Add individual payroll run summaries
            for payroll_run in payroll_runs:
                run_net_salary = Decimal('0.00')
                run_tax_deducted = Decimal('0.00')
                
                payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run)
                
                for record in payroll_records:
                    run_net_salary += record.net_salary or Decimal('0.00')
                    
                    if record.tax_deductions:
                        for key, value in record.tax_deductions.items():
                            try:
                                run_tax_deducted += Decimal(str(value))
                            except (ValueError, TypeError):
                                continue
                
                response_data['payroll_runs'].append({
                    'id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'pay_period': payroll_run.pay_period.period_name if payroll_run.pay_period else None,
                    'total_net_salary': run_net_salary,
                    'total_tax_deducted': run_tax_deducted,
                    'employees_count': payroll_records.count()
                })

            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch fiscal year summary: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=True, methods=['GET'])
    def payroll_run_summary(self, request, pk=None):
        """Get total tax and net salary for a specific payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run)

            total_net_salary = Decimal('0.00')
            total_tax_deducted = Decimal('0.00')
            # employees_data = []

            for record in payroll_records:
                employee_net_salary = record.net_salary or Decimal('0.00')
                employee_tax_deducted = Decimal('0.00')

                # Calculate employee tax from tax_deductions JSON field
                tax_breakdown = {}
                if record.tax_deductions:
                    for key, value in record.tax_deductions.items():
                        try:
                            tax_amount = Decimal(str(value))
                            employee_tax_deducted += tax_amount
                            tax_breakdown[key] = tax_amount
                        except (ValueError, TypeError):
                            continue

                total_net_salary += employee_net_salary
                total_tax_deducted += employee_tax_deducted

                # employees_data.append({
                #     'employee_id': record.employee.employee_id,
                #     'employee_name': record.employee.employee_full_name(),
                #     'net_salary': employee_net_salary,
                #     'tax_deducted': employee_tax_deducted,
                #     'tax_breakdown': tax_breakdown
                # })

            response_data = {
                'payroll_run': {
                    'id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'company': payroll_run.company.name,
                    'pay_period': payroll_run.pay_period.period_name if payroll_run.pay_period else None,
                    'fiscal_start_year': payroll_run.fiscal_start_year,
                    'fiscal_end_year': payroll_run.fiscal_end_year,
                },
                'total_net_salary': total_net_salary,
                'total_tax_deducted': total_tax_deducted,
                'employees_count': payroll_records.count(),
                # 'employees': employees_data
            }

            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch payroll run summary: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['GET'])
    def employees_with_tax(self, request):
        """Get list of employees who have tax deductions in a specific payroll run"""
        try:
            payroll_run_id = request.query_params.get('payroll_run_id')

            if not payroll_run_id:
                return Response(
                    {'error': "payroll_run_id is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate payroll run access
            payroll_run = get_object_or_404(PayrollRun, pk=payroll_run_id)

            # Get all payroll records for this run
            payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run)

            employees_with_tax = []
            
            for record in payroll_records:
                # Check if employee has any tax deductions
                total_tax_deducted = Decimal('0.00')
                tax_breakdown = {}
                
                if record.tax_deductions:
                    has_tax = False
                    for key, value in record.tax_deductions.items():
                        try:
                            tax_amount = Decimal(str(value))
                            if tax_amount > 0:
                                has_tax = True
                                total_tax_deducted += tax_amount
                                tax_breakdown[key] = tax_amount
                        except (ValueError, TypeError):
                            continue
                    
                    # Only include employees who have tax deductions greater than 0
                    if has_tax:
                        employees_with_tax.append({
                            'employee_id': record.employee.employee_id,
                            'employee_name': record.employee.employee_full_name(),
                            'net_salary': record.net_salary,
                            'total_tax_deducted': total_tax_deducted,
                            'tax_breakdown': tax_breakdown
                        })

            response_data = {
                'payroll_run': {
                    'id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'pay_period': payroll_run.pay_period.period_name if payroll_run.pay_period else None
                },
                'total_employees_with_tax': len(employees_with_tax),
                'total_tax_deducted': sum(emp['total_tax_deducted'] for emp in employees_with_tax),
                'employees': employees_with_tax
            }

            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch employees with tax: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['GET'])
    def employee_tax_details(self, request):
        """Get employee tax details for a specific payroll run"""
        try:
            payroll_run_id = request.query_params.get('payroll_run_id')
            employee_id = request.query_params.get('employee_id')

            if not payroll_run_id:
                return Response(
                    {'error': "payroll_run_id is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if not employee_id:
                return Response(
                    {'error': "employee_id is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate payroll run access
            payroll_run = get_object_or_404(PayrollRun, pk=payroll_run_id)

            # Get employee
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {'error': "Employee not found"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # Get payroll record
            try:
                payroll_record = PayrollRecord.objects.get(
                    payroll_run=payroll_run,
                    employee=employee
                )
            except PayrollRecord.DoesNotExist:
                return Response(
                    {'error': "Payroll record not found for this employee in the specified payroll run"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # Calculate tax deducted
            total_tax_deducted = Decimal('0.00')
            tax_breakdown = {}
            
            if payroll_record.tax_deductions:
                for key, value in payroll_record.tax_deductions.items():
                    try:
                        tax_amount = Decimal(str(value))
                        total_tax_deducted += tax_amount
                        tax_breakdown[key] = tax_amount
                    except (ValueError, TypeError):
                        continue

            # Get detailed tax information from TaxDetails model
            tax_details_obj = TaxDetails.objects.filter(
                payroll_run=payroll_run,
                employee=employee
            ).first()

            detailed_tax_info = []
            if tax_details_obj and tax_details_obj.tax_details:
                detailed_tax_info = tax_details_obj.tax_details[::-1]

            response_data = {
                'payroll_run': {
                    'id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'pay_period': payroll_run.pay_period.period_name if payroll_run.pay_period else None
                },
                'employee': {
                    'employee_id': employee.employee_id,
                    'name': employee.employee_full_name(),
                },
                'net_salary': payroll_record.net_salary,
                'tax_summary': {
                    'total_tax_deducted': total_tax_deducted,
                    'tax_breakdown': tax_breakdown
                },
                'detailed_tax_information': detailed_tax_info,
            }

            return Response(response_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch employee tax details: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    