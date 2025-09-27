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
from django.http import HttpResponse
import pandas as pd
from reportlab.lib import colors
from django.utils import timezone
from reportlab.platypus import Image
import os,ast,re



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

            company_id = request.query_params.get('company_id',None)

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

            if company_id:
                company = Company.objects.get(pk=company_id)
                queryset = queryset.filter(company=company)
                
            if start_date and end_date:
                # Get all payroll runs that overlap the given range
                queryset = queryset.filter(
                    Q(fiscal_start_year__lte=end_date) & Q(fiscal_end_year__gte=start_date)
                ).distinct()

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
                Q(fiscal_start_year__lte=end_date) & Q(fiscal_end_year__gte=start_date)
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

            payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run).order_by('employee__employee_id')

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
            payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run).order_by('employee__employee_id')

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
                detailed_tax_info = tax_details_obj.tax_details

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

    @action(detail=False, methods=['GET'])
    def export_fiscal_year_summary(self, request):
        """Export fiscal year tax summary to Excel or PDF"""
        try:
            fiscal_start_year = request.query_params.get('fiscal_start_year')
            fiscal_end_year = request.query_params.get('fiscal_end_year')
            export_format = request.query_params.get('export_format', 'excel').lower()
            company_id = request.query_params.get('company_id','')

            try:
                company = Company.objects.get(pk=company_id)
            except:
                return Response({'error':'No company found with the given company ID'})

            if not fiscal_start_year or not fiscal_end_year:
                return Response(
                    {'error': "Both fiscal_start_year and fiscal_end_year are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate format
            if export_format not in ['excel', 'pdf']:
                return Response(
                    {'error': "Format must be 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get fiscal year summary data
            fiscal_response = self.fiscal_year_summary(request)
            if fiscal_response.status_code != 200:
                return fiscal_response

            fiscal_data = fiscal_response.data

            # Prepare export data
            export_data = []
            for payroll_run in fiscal_data['payroll_runs']:
                export_data.append({
                    'Payroll Run ID': payroll_run['id'],
                    'Payroll Run Name': payroll_run['run_name'],
                    'Pay Period': payroll_run['pay_period'] or 'N/A',
                    'Employee Count': payroll_run['employees_count'],
                    'Total Net Salary': float(payroll_run['total_net_salary']),
                    'Total Tax Deducted': float(payroll_run['total_tax_deducted'])
                })
            # Prepare totals data
            totals_data = {
                'fiscal_period': f"{fiscal_data['fiscal_year']['start_date']} to {fiscal_data['fiscal_year']['end_date']}",
                'total_payroll_runs': fiscal_data['payroll_runs_count'],
                'total_net_salary': float(fiscal_data['total_net_salary']),
                'total_tax_deducted': float(fiscal_data['total_tax_deducted']),
                'export_date': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'company_obj':company
            }

            filename_base = f"Tax_Summary_FY_{fiscal_start_year}_to_{fiscal_end_year}_{timezone.now().strftime('%Y%m%d_%H%M%S')}"

            if export_format == 'excel':
                return self._export_tax_excel(export_data, filename_base, totals_data, export_type='fiscal_year')
            else:
                return self._export_tax_pdf(export_data, filename_base, totals_data, export_type='fiscal_year')

        except Exception as e:
            return Response(
                {'error': f'Failed to export fiscal year summary: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['GET'])
    def export_payroll_run_summary(self, request, pk=None):
        """Export payroll run tax summary to Excel or PDF"""
        try:
            export_format = request.query_params.get('export_format', 'excel').lower()
            include_employee_details = request.query_params.get('include_employees', 'false')
            company_id = request.query_params.get('company_id','')

            if include_employee_details == 'true':
                include_employee_details = True
            else:
                include_employee_details = False

            try:
                company = Company.objects.get(pk=company_id)
            except:
                return Response({'error':'No company found with the given company ID'})

            if export_format not in ['excel', 'pdf']:
                return Response(
                    {'error': "Format must be 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get payroll run summary
            summary_response = self.payroll_run_summary(request, pk)
            if summary_response.status_code != 200:
                return summary_response

            summary_data = summary_response.data

            # Get employees with tax if requested
            employees_data = []
            if include_employee_details:
                # Create a modified request with payroll_run_id parameter
                from django.http import QueryDict
                modified_params = request.GET.copy()
                modified_params['payroll_run_id'] = str(pk)
                
                # Create a new request object with the modified query parameters
                class ModifiedRequest:
                    def __init__(self, original_request, new_params):
                        self.query_params = new_params
                        # Copy other necessary attributes
                        for attr in ['user', 'method', 'META']:
                            if hasattr(original_request, attr):
                                setattr(self, attr, getattr(original_request, attr))
                
                modified_request = ModifiedRequest(request, modified_params)
                
                employees_response = self.employees_with_tax(modified_request)
                if employees_response.status_code == 200:
                    employees_data = employees_response.data.get('employees', [])
                else:
                    # Log the error but continue with empty employees_data
                    print(f"Failed to fetch employees: {employees_response.data}")

            # Prepare export data
            export_data = []
            if include_employee_details and employees_data:
                for emp in employees_data:
                    tax_breakdown_str = ', '.join([f"{k}: {v}" for k, v in emp['tax_breakdown'].items()])
                    export_data.append({
                        'Employee ID': emp['employee_id'],
                        'Employee Name': emp['employee_name'],
                        'Net Salary': float(emp['net_salary']),
                        'Total Tax Deducted': float(emp['total_tax_deducted']),
                        'Tax Breakdown': tax_breakdown_str
                    })
            else:
                # Summary only
                export_data.append({
                    'Payroll Run': summary_data['payroll_run']['run_name'],
                    'Company': summary_data['payroll_run']['company'],
                    'Pay Period': summary_data['payroll_run']['pay_period'] or 'N/A',
                    'Employee Count': summary_data['employees_count'],
                    'Total Net Salary': float(summary_data['total_net_salary']),
                    'Total Tax Deducted': float(summary_data['total_tax_deducted'])
                })

            # Prepare totals data
            totals_data = {
                'payroll_run_name': summary_data['payroll_run']['run_name'],
                'company': summary_data['payroll_run']['company'],
                'company_obj':company,
                'pay_period': summary_data['payroll_run']['pay_period'] or 'N/A',
                'fiscal_start': summary_data['payroll_run']['fiscal_start_year'],
                'fiscal_end': summary_data['payroll_run']['fiscal_end_year'],
                'employees_count': summary_data['employees_count'],
                'total_net_salary': float(summary_data['total_net_salary']),
                'total_tax_deducted': float(summary_data['total_tax_deducted']),
                'include_employee_details': include_employee_details,
                'export_date': timezone.now().strftime('%Y-%m-%d %H:%M:%S')
            }

            filename_base = f"Tax_Payroll_Run_{pk}_{timezone.now().strftime('%Y%m%d_%H%M%S')}"

            if export_format == 'excel':
                return self._export_tax_excel(export_data, filename_base, totals_data, export_type='payroll_run')
            else:
                return self._export_tax_pdf(export_data, filename_base, totals_data, export_type='payroll_run')

        except Exception as e:
            return Response(
                {'error': f'Failed to export payroll run summary: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['GET'])
    def export_employee_tax_details(self, request):
        """Export detailed employee tax information"""
        try:
            payroll_run_id = request.query_params.get('payroll_run_id')
            employee_id = request.query_params.get('employee_id')
            export_format = request.query_params.get('export_format', 'excel').lower()
            company_id = request.query_params.get('company_id','')

            try:
                company = Company.objects.get(pk=company_id)
            except:
                return Response({'error':'No company found with the given company ID'})

            if not payroll_run_id or not employee_id:
                return Response(
                    {'error': "Both payroll_run_id and employee_id are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if export_format not in ['excel', 'pdf']:
                return Response(
                    {'error': "Format must be 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get employee tax details
            details_response = self.employee_tax_details(request)
            if details_response.status_code != 200:
                return details_response

            details_data = details_response.data

            # Prepare export data for tax breakdown
            tax_breakdown_data = []
            for tax_type, amount in details_data['tax_summary']['tax_breakdown'].items():
                tax_breakdown_data.append({
                    'Tax Type': tax_type,
                    'Amount': float(amount)
                })

            # Prepare detailed tax information if available
            detailed_tax_data = []
            if details_data.get('detailed_tax_information'):
                for i, detail in enumerate(details_data['detailed_tax_information']):
                    detailed_tax_data.append({
                        'Step': i + 1,
                        'Description': detail.get('description', ''),
                        'Calculation': detail.get('calculation', ''),
                        'Amount': detail.get('amount', 0)
                    })

            # Prepare totals data
            totals_data = {
                'employee_id': details_data['employee']['employee_id'],
                'employee_name': details_data['employee']['name'],
                'company_obj':company,
                'payroll_run_name': details_data['payroll_run']['run_name'],
                'pay_period': details_data['payroll_run']['pay_period'] or 'N/A',
                'net_salary': float(details_data['net_salary']),
                'total_tax_deducted': float(details_data['tax_summary']['total_tax_deducted']),
                'tax_breakdown': details_data['tax_summary']['tax_breakdown'],
                'has_detailed_info': bool(details_data.get('detailed_tax_information')),
                'export_date': timezone.now().strftime('%Y-%m-%d %H:%M:%S')
            }

            filename_base = f"Tax_Employee_{employee_id}_PayrollRun_{payroll_run_id}_{timezone.now().strftime('%Y%m%d_%H%M%S')}"

            export_data = {
                'tax_breakdown': tax_breakdown_data,
                'detailed_tax': detailed_tax_data
            }

            if export_format == 'excel':
                return self._export_tax_excel(export_data, filename_base, totals_data, export_type='employee_details')
            else:
                return self._export_tax_pdf(export_data, filename_base, totals_data, export_type='employee_details')

        except Exception as e:
            return Response(
                {'error': f'Failed to export employee tax details: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @staticmethod
    def _export_tax_excel(data, filename_base, totals_data=None, export_type='fiscal_year'):
        """Export tax data to Excel format"""
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # Header styling
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True)
            
            if export_type == 'employee_details':
                # Employee Details - Multiple sheets
                
                # Tax Breakdown Sheet
                if data.get('tax_breakdown'):
                    tax_df = pd.DataFrame(data['tax_breakdown'])
                    tax_df.to_excel(writer, sheet_name='Tax Breakdown', index=False)
                    tax_worksheet = writer.sheets['Tax Breakdown']
                    
                    # Apply header styling
                    for cell in tax_worksheet[1]:
                        cell.fill = header_fill
                        cell.font = header_font
                    
                    # Add summary at top
                    tax_worksheet.insert_rows(1, 5)
                    tax_worksheet['A1'] = 'EMPLOYEE TAX DETAILS'
                    tax_worksheet['A1'].font = Font(bold=True, size=14)
                    tax_worksheet['A2'] = f'Employee: {totals_data["employee_name"]} ({totals_data["employee_id"]})'
                    tax_worksheet['A3'] = f'Payroll Run: {totals_data["payroll_run_name"]}'
                    tax_worksheet['A4'] = f'Pay Period: {totals_data["pay_period"]}'
                    
                    # Move data down and reapply header styling
                    for cell in tax_worksheet[6]:
                        cell.fill = header_fill
                        cell.font = header_font
                
                # Detailed Tax Sheet
                if data.get('detailed_tax'):
                    detailed_df = pd.DataFrame(data['detailed_tax'])
                    detailed_df.to_excel(writer, sheet_name='Detailed Calculation', index=False)
                    detailed_worksheet = writer.sheets['Detailed Calculation']
                    
                    for cell in detailed_worksheet[1]:
                        cell.fill = header_fill
                        cell.font = header_font
                
                # Summary Sheet
                summary_data = [
                    ['Employee ID', totals_data['employee_id']],
                    ['Employee Name', totals_data['employee_name']],
                    ['Payroll Run', totals_data['payroll_run_name']],
                    ['Pay Period', totals_data['pay_period']],
                    ['Net Salary', totals_data['net_salary']],
                    ['Total Tax Deducted', totals_data['total_tax_deducted']],
                    ['Export Date', totals_data['export_date']]
                ]
                summary_df = pd.DataFrame(summary_data, columns=['Particulars', 'Value'])
                summary_df.to_excel(writer, sheet_name='Summary', index=False)
                summary_worksheet = writer.sheets['Summary']
                
                for cell in summary_worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
            
            else:
                # Fiscal Year or Payroll Run - Single sheet with summary
                if isinstance(data, list):
                    df = pd.DataFrame(data)
                else:
                    df = pd.DataFrame([data])
                
                sheet_name = 'Tax Summary' if export_type == 'fiscal_year' else 'Payroll Tax Summary'
                df.to_excel(writer, sheet_name=sheet_name, index=False)
                worksheet = writer.sheets[sheet_name]
                
                # Apply header styling
                for cell in worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                
                # Add summary section
                start_row = len(df) + 3
                
                if export_type == 'fiscal_year':
                    worksheet[f'A{start_row}'] = 'FISCAL YEAR TAX SUMMARY'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    summary_rows = [
                        ('Fiscal Period:', totals_data['fiscal_period']),
                        ('Total Payroll Runs:', totals_data['total_payroll_runs']),
                        ('Total Net Salary:', totals_data['total_net_salary']),
                        ('Total Tax Deducted:', totals_data['total_tax_deducted']),
                        ('Export Date:', totals_data['export_date'])
                    ]
                else:
                    worksheet[f'A{start_row}'] = 'PAYROLL RUN TAX SUMMARY'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    summary_rows = [
                        ('Payroll Run:', totals_data['payroll_run_name']),
                        ('Company:', totals_data['company']),
                        ('Pay Period:', totals_data['pay_period']),
                        ('Fiscal Period:', f"{totals_data['fiscal_start']} to {totals_data['fiscal_end']}"),
                        ('Employee Count:', totals_data['employees_count']),
                        ('Total Net Salary:', totals_data['total_net_salary']),
                        ('Total Tax Deducted:', totals_data['total_tax_deducted']),
                        ('Export Date:', totals_data['export_date'])
                    ]
                
                for label, value in summary_rows:
                    worksheet[f'A{start_row}'] = label
                    worksheet[f'B{start_row}'] = value
                    worksheet[f'A{start_row}'].font = Font(bold=True)
                    if isinstance(value, (int, float)):
                        worksheet[f'B{start_row}'].number_format = '#,##0'
                    start_row += 1
            
            # Auto-adjust column widths for all sheets
            for sheet_name in writer.sheets:
                worksheet = writer.sheets[sheet_name]
                for column in worksheet.columns:
                    max_length = 0
                    column_letter = column[0].column_letter
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 50)
                    worksheet.column_dimensions[column_letter].width = adjusted_width
        
        return response

    @staticmethod
    def _export_tax_pdf(data, filename_base, totals_data=None, export_type='fiscal_year'):
        """Export tax data to PDF format"""
        import io
        from reportlab.lib.pagesizes import letter, landscape, A4
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        
        buffer = io.BytesIO()
        
        # Use A4 landscape for better space utilization
        page_size = landscape(A4) if export_type != 'employee_details' else A4
        
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=page_size, 
            rightMargin=20,
            leftMargin=20, 
            topMargin=30, 
            bottomMargin=30
        )
        
        elements = []
        styles = getSampleStyleSheet()

        company = totals_data['company_obj']

        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=120, height=120)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 80)
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=12,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=14,
            spaceAfter=10,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )

        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )

        company_name = title = Paragraph(f"{company.name.upper()}<br/>",title_style)
        header_table = Table(
                [[logo, company_name, '']],
                colWidths=[90, doc.width - 180, 90] 
            )
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=14,
            spaceAfter=12,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )

        header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),  # center title
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
        elements.append(header_table)
        elements.append(Spacer(1,5))

        # Title and metadata
        if export_type == 'fiscal_year':
            title = Paragraph("FISCAL YEAR TAX SUMMARY REPORT", title_style)
            subtitle = Paragraph(f"Period: {totals_data['fiscal_period']}", subtitle_style)
        elif export_type == 'payroll_run':
            title = Paragraph("PAYROLL RUN TAX SUMMARY REPORT", title_style)
            subtitle = Paragraph(f"Payroll Run: {totals_data['payroll_run_name']}", subtitle_style)
        else:
            title = Paragraph("EMPLOYEE TAX DETAILS REPORT", title_style)
            subtitle = Paragraph(f"Employee: {totals_data['employee_name']} ({totals_data['employee_id']})", subtitle_style)
        
        info = Paragraph(f"Generated on: {totals_data['export_date']}", subtitle_style)
        
        elements.append(title)
        elements.append(subtitle)
        elements.append(info)
        elements.append(Spacer(1, 20))
        
        # Calculate available width
        available_width = page_size[0] - 40  # Account for margins
        
        if export_type == 'employee_details':
            # Employee details with multiple sections
            
            # Employee Information
            emp_info_data = [
                ['Employee Information', ''],
                ['Employee ID:', totals_data['employee_id']],
                ['Name:', totals_data['employee_name']],
                ['Payroll Run:', totals_data['payroll_run_name']],
                ['Pay Period:', totals_data['pay_period']],
                ['Net Salary:', f"{totals_data['net_salary']:,.2f}"],
                ['Total Tax Deducted:', f"{totals_data['total_tax_deducted']:,.2f}"]
            ]
            
            emp_table = Table(emp_info_data, colWidths=[available_width * 0.4, available_width * 0.6])
            emp_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (1, -1), 'LEFT'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            elements.append(emp_table)
            elements.append(Spacer(1, 20))
            
            # Tax Breakdown
            if data.get('tax_breakdown'):
                section_title = Paragraph("Tax Breakdown", section_header_style)
                elements.append(section_title)
                
                tax_data = [['Tax Type', 'Amount']]
                for item in data['tax_breakdown']:
                    tax_data.append([item['Tax Type'], f"{item['Amount']:,.2f}"])
                
                tax_table = Table(tax_data, colWidths=[available_width * 0.6, available_width * 0.4])
                tax_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                    ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(tax_table)
                elements.append(Spacer(1, 20))
            
            # Detailed Tax Calculation (if available)
            if data.get('detailed_tax') and totals_data['has_detailed_info']:
                section_title = Paragraph("Detailed Tax Calculation", section_header_style)
                elements.append(section_title)

                cell_style = ParagraphStyle(
                    'CellText',
                    parent=styles['Normal'],
                    fontSize=9,
                    leading=11,
                    alignment=TA_LEFT,
                    fontName='Helvetica'
                )
                
                detailed_data = [['Step', 'Description', 'Calculation', 'Amount']]
                for item in data['detailed_tax']:
                    # Get both description and calculation text
                    description_text = str(item.get('Description', ''))
                    calculation_text = str(item.get('Calculation', ''))
                    
                    # Check which field contains the detailed breakdown data
                    # Sometimes the calculation details are in the description field
                    text_to_process = calculation_text if calculation_text and calculation_text != 'nan' else description_text
                    
                    formatted_description = description_text
                    formatted_calculation = ""
                    
                    # Check if this contains tax breakdown data
                    if 'Total breakdown' in text_to_process and '[{' in text_to_process:
                        # Split the text to separate description from calculation
                        if 'Total breakdown :' in text_to_process:
                            parts = text_to_process.split('Total breakdown :', 1)
                            formatted_description = parts[0].strip()
                            bracket_data_text = 'Total breakdown : ' + parts[1] if len(parts) > 1 else text_to_process
                        else:
                            bracket_data_text = text_to_process
                            
                        # Parse the tax bracket data
                        try:
                            # Extract the list part from the string
                            list_match = re.search(r'\[(.*)\]', bracket_data_text, re.DOTALL)
                            if list_match:
                                # Clean and parse the data
                                list_str = '[' + list_match.group(1) + ']'
                                # Replace Decimal() with float for parsing
                                list_str = re.sub(r"Decimal\('([^']+)'\)", r'\1', list_str)
                                
                                try:
                                    brackets = ast.literal_eval(list_str)
                                    
                                    # Format as human-readable tax calculation
                                    formatted_calc = []
                                    total_tax = 0
                                    
                                    for bracket in brackets:
                                        bracket_name = bracket.get('bracket_name', 'Unknown Bracket')
                                        tax_rate = float(bracket.get('tax_rate', 0))
                                        taxable_amount = float(bracket.get('taxable_amount', 0))
                                        tax_amount = float(bracket.get('tax_amount', 0))
                                        
                                        if taxable_amount > 0:
                                            formatted_calc.append(
                                                f"{bracket_name}: {taxable_amount:,.2f} × {tax_rate}% = {tax_amount:,.2f}"
                                            )
                                            total_tax += tax_amount
                                    
                                    formatted_calc.append(f"<b>Total Tax: {total_tax:,.2f}</b>")
                                    formatted_calculation = "<br/>".join(formatted_calc)
                                    
                                except (ValueError, SyntaxError):
                                    # If parsing fails, show a simplified version
                                    formatted_calculation = "Tax calculated based on applicable brackets"
                                    
                        except Exception:
                            formatted_calculation = "Tax calculation details"
                    
                    # Handle other dictionary/list structures
                    elif ('{' in text_to_process and '}' in text_to_process) or ('[' in text_to_process and ']' in text_to_process):
                        # Keep original description, process the structured data for calculation
                        if text_to_process == description_text:
                            # If the structured data is in description, try to separate it
                            if ':' in description_text and ('{' in description_text or '[' in description_text):
                                parts = description_text.split(':', 1)
                                if len(parts) == 2:
                                    formatted_description = parts[0].strip()
                                    structured_data = parts[1].strip()
                                else:
                                    structured_data = description_text
                            else:
                                structured_data = description_text
                        else:
                            structured_data = text_to_process
                            
                        try:
                            # Handle dictionary-like structures
                            if '{' in structured_data and '}' in structured_data:
                                # Replace Decimal() with float for parsing
                                clean_text = re.sub(r"Decimal\('([^']+)'\)", r'\1', structured_data)
                                
                                try:
                                    data_dict = ast.literal_eval(clean_text)
                                    formatted_parts = []
                                    
                                    for key, value in data_dict.items():
                                        # Format key-value pairs nicely
                                        formatted_key = str(key).replace('_', ' ').title()
                                        if isinstance(value, (int, float)):
                                            formatted_value = f"{float(value):,.2f}"
                                        else:
                                            formatted_value = str(value)
                                        formatted_parts.append(f"{formatted_key}: {formatted_value}")
                                    
                                    formatted_calculation = "<br/>".join(formatted_parts)
                                    
                                except (ValueError, SyntaxError):
                                    # If parsing fails, clean up the text but keep all content
                                    formatted_calculation = re.sub(r"[{}'\"]", "", structured_data)
                                    formatted_calculation = formatted_calculation.replace(',', ',<br/>')
                            
                            # Handle list structures
                            elif '[' in structured_data and ']' in structured_data and structured_data != '[]':
                                # Replace Decimal() with float for parsing
                                clean_text = re.sub(r"Decimal\('([^']+)'\)", r'\1', structured_data)
                                
                                try:
                                    data_list = ast.literal_eval(clean_text)
                                    
                                    if isinstance(data_list, list) and len(data_list) > 0:
                                        formatted_parts = []
                                        
                                        for i, list_item in enumerate(data_list, 1):
                                            if isinstance(list_item, dict):
                                                # Format dictionary items
                                                item_parts = []
                                                for key, value in list_item.items():
                                                    formatted_key = str(key).replace('_', ' ').title()
                                                    if isinstance(value, (int, float)):
                                                        formatted_value = f"{float(value):,.2f}"
                                                    else:
                                                        formatted_value = str(value)
                                                    item_parts.append(f"{formatted_key}: {formatted_value}")
                                                formatted_parts.append(f"<b>Item {i}:</b><br/>{('<br/>').join(item_parts)}")
                                            else:
                                                # Format simple items
                                                if isinstance(list_item, (int, float)):
                                                    formatted_parts.append(f"<b>Item {i}:</b> {float(list_item):,.2f}")
                                                else:
                                                    formatted_parts.append(f"<b>Item {i}:</b> {str(list_item)}")
                                        
                                        formatted_calculation = "<br/><br/>".join(formatted_parts)
                                        
                                except (ValueError, SyntaxError):
                                    # Clean up the raw text but keep all content
                                    formatted_calculation = structured_data.replace('[', '').replace(']', '')
                                    formatted_calculation = formatted_calculation.replace("'", "")
                                    formatted_calculation = formatted_calculation.replace(',', ',<br/>')
                                    
                        except Exception:
                            # Fallback: use the original text
                            formatted_calculation = text_to_process if text_to_process != description_text else ""
                    
                    # Handle Decimal() values
                    elif 'Decimal(' in text_to_process:
                        # Replace Decimal('value') with just the value, formatted
                        def replace_decimal(match):
                            value = match.group(1)
                            try:
                                return f"{float(value):,.2f}"
                            except ValueError:
                                return value
                        
                        formatted_calculation = re.sub(r"Decimal\('([^']+)'\)", replace_decimal, text_to_process)
                        if formatted_calculation == description_text:
                            formatted_calculation = ""
                    
                    # For very long plain text in calculation
                    elif calculation_text and len(calculation_text) > 100:
                        # Add line breaks at commas and logical separators to improve readability
                        formatted_calculation = calculation_text.replace(', ', ',<br/>')
                        formatted_calculation = formatted_calculation.replace('; ', ';<br/>')
                        formatted_calculation = formatted_calculation.replace(' and ', '<br/>and ')
                        formatted_calculation = formatted_calculation.replace(' or ', '<br/>or ')
                    else:
                        # Use the calculation text as-is if it exists and is different from description
                        formatted_calculation = calculation_text if calculation_text != description_text and calculation_text != 'nan' else ""
                    
                    # Final cleanup - remove excessive whitespace but preserve line breaks
                    if formatted_calculation:
                        formatted_calculation = re.sub(r'[ \t]+', ' ', formatted_calculation).strip()
                        formatted_calculation = re.sub(r'<br/>\s+', '<br/>', formatted_calculation)
                        formatted_calculation = re.sub(r'\s+<br/>', '<br/>', formatted_calculation)
                    
                    # Create paragraphs for wrapping
                    description = Paragraph(formatted_description, cell_style)
                    calculation = Paragraph(formatted_calculation if formatted_calculation else " ", cell_style)
                    
                    detailed_data.append([
                        str(item['Step']),
                        description,
                        calculation,
                        f"{item['Amount']}"
                    ])

                col_widths = [
                    available_width * 0.08,  # Step - narrow
                    available_width * 0.35,  # Description - wider 
                    available_width * 0.42,  # Calculation - widest for formatted content
                    available_width * 0.15   # Amount
                ]

                detailed_table = Table(detailed_data, colWidths=col_widths)
                detailed_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 9),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('ALIGN', (0, 1), (0, -1), 'CENTER'),
                    ('ALIGN', (1, 1), (2, -1), 'LEFT'),
                    ('ALIGN', (3, 1), (3, -1), 'RIGHT'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(detailed_table)
        
        else:
            # Fiscal Year or Payroll Run summary
            
            # Summary Information
            summary_title = Paragraph("Summary Information", section_header_style)
            elements.append(summary_title)
            
            if export_type == 'fiscal_year':
                summary_data = [
                    ['Summary Information', ''],
                    ['Fiscal Period:', totals_data['fiscal_period']],
                    ['Total Payroll Runs:', str(totals_data['total_payroll_runs'])],
                    ['Total Net Salary:', f"{totals_data['total_net_salary']:,.2f}"],
                    ['Total Tax Deducted:', f"{totals_data['total_tax_deducted']:,.2f}"]
                ]
            else:
                summary_data = [
                    ['Summary Information', ''],
                    ['Company:', totals_data['company']],
                    ['Payroll Run:', totals_data['payroll_run_name']],
                    ['Pay Period:', totals_data['pay_period']],
                    ['Employee Count:', str(totals_data['employees_count'])],
                    ['Total Net Salary:', f"{totals_data['total_net_salary']:,.2f}"],
                    ['Total Tax Deducted:', f"{totals_data['total_tax_deducted']:,.2f}"]
                ]
            
            summary_table = Table(summary_data, colWidths=[available_width * 0.4, available_width * 0.6])
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (1, -1), 'LEFT'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            elements.append(summary_table)
            elements.append(Spacer(1, 20))
            
            # Detailed Data Table
            if isinstance(data, list) and len(data) > 1:
                detail_title = Paragraph("Detailed Information", section_header_style)
                elements.append(detail_title)
                
                # Convert data to table format
                if data:
                    headers = list(data[0].keys())
                    table_data = [headers]
                    
                    for row in data:
                        table_row = []
                        for header in headers:
                            value = row[header]
                            if isinstance(value, float):
                                table_row.append(f"{value:,.2f}")
                            else:
                                table_row.append(str(value))
                        table_data.append(table_row)
                    
                    # Calculate column widths
                    num_cols = len(headers)
                    col_width = available_width / num_cols
                    col_widths = [col_width] * num_cols
                    
                    detail_table = Table(table_data, colWidths=col_widths)
                    detail_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('FONTSIZE', (0, 0), (-1, -1), 8),
                        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                        ('ALIGN', (0, 1), (-1, -1), 'CENTER'),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(detail_table)
        
        # Footer
        elements.append(Spacer(1, 20))
        footer_text = f"<i>Report generated on {totals_data['export_date']}</i>"
        footer = Paragraph(footer_text, ParagraphStyle(
            'Footer',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            textColor=colors.Color(0.5, 0.5, 0.5)
        ))
        elements.append(footer)
        
        # Build PDF
        try:
            doc.build(elements)
        except Exception as e:
            print(f"PDF build failed: {e}")
            return None
        
        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
        