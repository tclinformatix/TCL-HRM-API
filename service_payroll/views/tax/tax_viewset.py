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
from django.http import HttpResponse
from collections import OrderedDict
import pandas as pd
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib import colors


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
        

    @action(detail=False, methods=['GET'])
    def export_tax_report(self, request):
        """
        Export tax data in Excel or PDF format
        
        Query Parameters:
        - type: excel or pdf (default: excel)
        - company: Company ID (required)
        - locations: Comma-separated location IDs (optional)
        - fiscal_start_year: Start date of fiscal year (YYYY-MM-DD, optional)
        - fiscal_end_year: End date of fiscal year (YYYY-MM-DD, optional)
        - payroll_run: Payroll run ID (optional)
        - employee_id: Employee ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD, optional)
        - end_date: End date for filtering (YYYY-MM-DD, optional)
        """
        
        try:
            # Get query parameters
            export_format = request.query_params.get('type', 'excel').lower()
            company_id = request.query_params.get('company')
            location_ids = request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else []
            fiscal_start_year = request.query_params.get('fiscal_start_year')
            fiscal_end_year = request.query_params.get('fiscal_end_year')
            payroll_run_id = request.query_params.get('payroll_run')
            employee_id = request.query_params.get('employee_id')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')

            if not company_id:
                return Response({'error': 'Company ID is required'}, status=status.HTTP_400_BAD_REQUEST)
            
            # Log the export attempt
            self.log_action(
                request=request,
                action='EXPORT_TAX',
                model_name='TaxDetails',
                record_id='bulk_export',
                changes={
                    'export_format': export_format,
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'fiscal_start_year': fiscal_start_year,
                    'fiscal_end_year': fiscal_end_year,
                    'payroll_run_id': payroll_run_id,
                    'employee_id': employee_id,
                }
            )
            
            # Validate format
            if export_format not in ['excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Build query
            query = Q()
            
            # Filter by user's accessible companies
            query &= Q(employee__employee_company__in=companies)
            
            # Filter by specific company if provided
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    if company not in companies:
                        return Response(
                            {"error": "You don't have access to this company"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    query &= Q(employee__employee_company=company)
                except Company.DoesNotExist:
                    return Response(
                        {"error": "Company not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by specific locations if provided
            if location_ids and location_ids[0]:
                try:
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    locations = CompanyLocation.objects.filter(id__in=location_ids)
                    
                    accessible_location_ids = [loc.id for loc in user_locations]
                    for location in locations:
                        if location.id not in accessible_location_ids:
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    
                    query &= Q(employee__employee_working_location__in=locations)
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Filter by fiscal year if provided
            if fiscal_start_year and fiscal_end_year:
                try:
                    start_date_obj = datetime.strptime(fiscal_start_year, '%Y-%m-%d').date()
                    end_date_obj = datetime.strptime(fiscal_end_year, '%Y-%m-%d').date()
                    query &= Q(payroll_run__fiscal_start_year__gte=start_date_obj, 
                             payroll_run__fiscal_end_year__lte=end_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid fiscal year format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Filter by specific payroll run if provided
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

            # Filter by employee ID if provided
            if employee_id:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                    query &= Q(employee=employee)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"error": "Employee not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

            # Filter by date range if provided
            if start_date:
                try:
                    start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__start_date__gte=start_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid start_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if end_date:
                try:
                    end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__end_date__lte=end_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid end_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get payroll records with tax data
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'employee__employee_company',
                'employee__employee_working_location',
                'employee__employee_department',
                'employee__employee_designation',
                'payroll_run',
                'payroll_run__pay_period'
            ).order_by(
                'payroll_run__pay_period__start_date',
                'employee__employee_id'
            )

            # Filter only records with tax deductions
            records_with_tax = []
            for record in payroll_records:
                if record.tax_deductions:
                    has_tax = any(
                        Decimal(str(value)) > 0 
                        for value in record.tax_deductions.values() 
                        if value
                    )
                    if has_tax:
                        records_with_tax.append(record)
            
            if not records_with_tax:
                return Response(
                    {"error": "No tax records found with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # Prepare export data
            export_data = []
            total_tax_by_type = {}
            total_net_salary = Decimal('0.00')
            total_tax_deducted = Decimal('0.00')
            location_wise_tax = {}
            
            for record in records_with_tax:
                employee_tax_total = Decimal('0.00')
                tax_breakdown = {}
                
                # Calculate tax breakdown
                if record.tax_deductions:
                    for tax_type, amount in record.tax_deductions.items():
                        try:
                            tax_amount = Decimal(str(amount))
                            employee_tax_total += tax_amount
                            tax_breakdown[tax_type] = float(tax_amount)
                            
                            # Accumulate totals by tax type
                            if tax_type not in total_tax_by_type:
                                total_tax_by_type[tax_type] = Decimal('0.00')
                            total_tax_by_type[tax_type] += tax_amount
                        except (ValueError, TypeError):
                            continue

                total_net_salary += record.net_salary or Decimal('0.00')
                total_tax_deducted += employee_tax_total

                # Location-wise breakdown
                location_name = record.employee.employee_working_location.name if record.employee.employee_working_location else 'Unknown'
                if location_name not in location_wise_tax:
                    location_wise_tax[location_name] = {
                        'total_tax': Decimal('0.00'),
                        'total_net': Decimal('0.00'),
                        'employee_count': 0,
                        'tax_types': {}
                    }
                
                location_wise_tax[location_name]['total_tax'] += employee_tax_total
                location_wise_tax[location_name]['total_net'] += record.net_salary or Decimal('0.00')
                location_wise_tax[location_name]['employee_count'] += 1
                
                for tax_type, amount in tax_breakdown.items():
                    if tax_type not in location_wise_tax[location_name]['tax_types']:
                        location_wise_tax[location_name]['tax_types'][tax_type] = Decimal('0.00')
                    location_wise_tax[location_name]['tax_types'][tax_type] += Decimal(str(amount))

                # Get detailed tax information
                tax_details_obj = TaxDetails.objects.filter(
                    payroll_run=record.payroll_run,
                    employee=record.employee
                ).first()
                
                detailed_tax_info = []
                if tax_details_obj and tax_details_obj.tax_details:
                    detailed_tax_info = tax_details_obj.tax_details

                # Prepare row data
                row_data = OrderedDict({
                    'Employee ID': record.employee.employee_id,
                    'Employee Name': record.employee.employee_full_name(),
                    'Company': record.employee.employee_company.name if record.employee.employee_company else '',
                    'Location': location_name,
                    'Department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'Designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'Pay Period': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                    'Payroll Run': record.payroll_run.run_name,
                    'Gross Salary': float(record.gross_salary or 0),
                    'Total Tax Deducted': float(employee_tax_total),
                    'Net Salary': float(record.net_salary or 0),
                })
                
                # Add individual tax types as columns
                row_data.update(tax_breakdown)
                
                # Add detailed tax information
                if detailed_tax_info:
                    row_data['Detailed Tax Info'] = str(detailed_tax_info)[:200]  # Truncate for display
                
                row_data.update({
                    'Created At': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                })
                
                export_data.append(row_data)

            # Prepare summary data
            summary_data = {
                'company': company.name,
                'total_employees_with_tax': len(export_data),
                'total_net_salary': total_net_salary,
                'total_tax_deducted': total_tax_deducted,
                'total_tax_by_type': {k: float(v) for k, v in total_tax_by_type.items()},
                'location_wise_tax': {
                    k: {
                        'total_tax': float(v['total_tax']),
                        'total_net': float(v['total_net']),
                        'employee_count': v['employee_count'],
                        'tax_types': {tk: float(tv) for tk, tv in v['tax_types'].items()}
                    } for k, v in location_wise_tax.items()
                },
                'fiscal_year': f"{fiscal_start_year} to {fiscal_end_year}" if fiscal_start_year and fiscal_end_year else 'All Periods',
                'payroll_run_name': payroll_run.run_name if payroll_run_id else 'Multiple Runs'
            }

            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            if employee_id:
                filename_base = f"{company.name.replace(' ', '_')}_Tax_Report_Employee_{employee_id}_{timestamp}"
            elif payroll_run_id:
                filename_base = f"{company.name.replace(' ', '_')}_Tax_Report_PayrollRun_{payroll_run_id}_{timestamp}"
            elif fiscal_start_year and fiscal_end_year:
                filename_base = f"{company.name.replace(' ', '_')}_Tax_Report_FiscalYear_{fiscal_start_year}_to_{fiscal_end_year}_{timestamp}"
            else:
                filename_base = f"{company.name.replace(' ', '_')}_Tax_Report_All_{timestamp}"
            
            # Log successful export
            self.log_action(
                request=request,
                action='EXPORT_TAX',
                model_name='TaxDetails',
                record_id='bulk_export_success',
                changes={
                    'export_format': export_format,
                    'records_exported': len(export_data),
                    'filename': filename_base,
                }
            )
            
            # Export based on format
            if export_format == 'excel':
                return self._export_tax_excel(export_data, filename_base, summary_data)
            elif export_format == 'pdf':
                return self._export_tax_pdf(export_data, filename_base, summary_data)
            
        except Exception as e:
            # Log export failure
            self.log_action(
                request=request,
                action='EXPORT_TAX',
                model_name='TaxDetails',
                record_id='bulk_export_failed',
                changes={'error': str(e)}
            )
            
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @staticmethod
    def _export_tax_excel(data, filename_base, summary_data):
        """Export tax data to Excel format"""
        df = pd.DataFrame(data)
        
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment
            from openpyxl.utils import get_column_letter
            
            # Main data sheet
            df.to_excel(writer, sheet_name='Tax Report', index=False)
            worksheet = writer.sheets['Tax Report']
            
            # Header styling
            header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True)
            
            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal='center')
            
            # Add summary section
            start_row = len(df) + 3
            
            # Summary title
            worksheet[f'A{start_row}'] = 'TAX SUMMARY'
            worksheet[f'A{start_row}'].font = Font(bold=True, size=14)
            start_row += 2
            
            # Basic summary
            summary_items = [
                ('Company:', summary_data['company']),
                ('Period:', summary_data['fiscal_year']),
                ('Total Employees with Tax:', summary_data['total_employees_with_tax']),
                ('Total Net Salary:', f"{summary_data['total_net_salary']:,.2f}"),
                ('Total Tax Deducted:', f"{summary_data['total_tax_deducted']:,.2f}"),
            ]
            
            for label, value in summary_items:
                worksheet[f'A{start_row}'] = label
                worksheet[f'B{start_row}'] = value
                worksheet[f'A{start_row}'].font = Font(bold=True)
                if isinstance(value, str) and ',' in value:
                    worksheet[f'B{start_row}'].number_format = '#,##0.00'
                start_row += 1
            
            start_row += 2
            
            # Tax type breakdown
            worksheet[f'A{start_row}'] = 'TAX TYPE BREAKDOWN'
            worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
            start_row += 1
            
            for tax_type, amount in summary_data['total_tax_by_type'].items():
                worksheet[f'A{start_row}'] = f'{tax_type}:'
                worksheet[f'B{start_row}'] = amount
                worksheet[f'A{start_row}'].font = Font(bold=True)
                worksheet[f'B{start_row}'].number_format = '#,##0.00'
                start_row += 1
            
            start_row += 2
            
            # Location-wise breakdown
            worksheet[f'A{start_row}'] = 'LOCATION-WISE TAX BREAKDOWN'
            worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
            start_row += 1
            
            for location, location_data in summary_data['location_wise_tax'].items():
                worksheet[f'A{start_row}'] = location
                worksheet[f'B{start_row}'] = f"Employees: {location_data['employee_count']}"
                worksheet[f'C{start_row}'] = f"Tax: {location_data['total_tax']:,.2f}"
                worksheet[f'A{start_row}'].font = Font(bold=True)
                start_row += 1
                
                # Individual tax types for this location
                for tax_type, amount in location_data['tax_types'].items():
                    worksheet[f'B{start_row}'] = f'  {tax_type}'
                    worksheet[f'C{start_row}'] = amount
                    worksheet[f'C{start_row}'].number_format = '#,##0.00'
                    start_row += 1
                
                start_row += 1
            
            # Auto-adjust column widths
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
    def _export_tax_pdf(data, filename_base, summary_data):
        """Export tax data to PDF format"""
        import io
        
        buffer = io.BytesIO()
        
        # Use landscape A4 for more space
        page_size = landscape(A4)
        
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
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=20,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=14,
            spaceAfter=10,
            alignment=TA_LEFT,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        # Title
        title = Paragraph(f"Tax Report - {summary_data['company']}", title_style)
        elements.append(title)
        
        # Summary info
        summary_text = f"""
        <b>Period:</b> {summary_data['fiscal_year']}<br/>
        <b>Generated:</b> {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}<br/>
        <b>Total Employees with Tax:</b> {summary_data['total_employees_with_tax']}<br/>
        <b>Total Tax Deducted:</b> {summary_data['total_tax_deducted']:,.2f}
        """
        
        summary_para = Paragraph(summary_text, styles['Normal'])
        elements.append(summary_para)
        elements.append(Spacer(1, 20))
        
        # Tax Type Summary
        section_title = Paragraph("Tax Type Breakdown", section_header_style)
        elements.append(section_title)
        
        tax_summary_data = [['Tax Type', 'Total Amount']]
        for tax_type, amount in summary_data['total_tax_by_type'].items():
            tax_summary_data.append([tax_type, f"{amount:,.2f}"])
        
        available_width = page_size[0] - 40
        tax_table = Table(tax_summary_data, colWidths=[available_width * 0.6, available_width * 0.4])
        tax_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.blue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 10),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(tax_table)
        elements.append(Spacer(1, 20))
        
        # Location-wise Summary
        if len(summary_data['location_wise_tax']) > 1:
            section_title = Paragraph("Location-wise Tax Summary", section_header_style)
            elements.append(section_title)
            
            location_data = [['Location', 'Employees', 'Total Tax', 'Average Tax']]
            for location, loc_data in summary_data['location_wise_tax'].items():
                avg_tax = loc_data['total_tax'] / loc_data['employee_count'] if loc_data['employee_count'] > 0 else 0
                location_data.append([
                    location,
                    str(loc_data['employee_count']),
                    f"{loc_data['total_tax']:,.2f}",
                    f"{avg_tax:,.2f}"
                ])
            
            location_table = Table(location_data, colWidths=[
                available_width * 0.4, 
                available_width * 0.2,
                available_width * 0.2,
                available_width * 0.2
            ])
            location_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.blue),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 12),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 10),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]))
            elements.append(location_table)
            elements.append(PageBreak())
        
        # Employee Details (limited to first 50 records for PDF)
        section_title = Paragraph("Employee Tax Details", section_header_style)
        elements.append(section_title)
        
        if data:
            df = pd.DataFrame(data[:50])  # Limit to first 50 records
            
            # Select key columns for PDF
            key_columns = ['Employee ID', 'Employee Name', 'Location', 'Gross Salary', 'Total Tax Deducted', 'Net Salary']
            available_columns = [col for col in key_columns if col in df.columns]
            
            # Calculate column widths
            num_cols = len(available_columns)
            col_width = available_width / num_cols
            col_widths = [col_width] * num_cols
            
            # Prepare table data
            table_data = [available_columns]
            
            for _, row in df.iterrows():
                row_data = []
                for col in available_columns:
                    value = row[col]
                    if pd.isna(value):
                        row_data.append('')
                    elif col in ['Gross Salary', 'Total Tax Deducted', 'Net Salary']:
                        row_data.append(f"{value:,.0f}")
                    else:
                        text = str(value)
                        if len(text) > 15:
                            text = text[:12] + "..."
                        row_data.append(text)
                table_data.append(row_data)
            
            # Create employee table
            employee_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            employee_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.blue),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
                ('ALIGN', (0, 1), (2, -1), 'LEFT'),
                ('ALIGN', (3, 1), (-1, -1), 'RIGHT'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ]))
            
            # Add alternating row colors
            for i in range(1, min(len(table_data), 51)):
                if i % 2 == 0:
                    employee_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, i), (-1, i), colors.Color(0.95, 0.95, 0.95))
                    ]))
            
            elements.append(employee_table)
            
            if len(data) > 50:
                note = Paragraph(f"<i>Note: Only first 50 records shown in PDF. Total records: {len(data)}. Use Excel export for complete data.</i>", styles['Normal'])
                elements.append(Spacer(1, 10))
                elements.append(note)
        
        # Build PDF
        doc.build(elements)
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        
        return response
    