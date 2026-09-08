import logging
import re
from datetime import datetime
from django.utils import timezone
from employee.models import EmployeeBasicInformation
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from business_company.models import Company
from service_payroll.models import PayrollRun,PayrollRecord,TaxDetails
from service_payroll.serializers import PayrollRunListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import ValidationError
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.pagination import Pagination
from django.db.models import Q
from system_manager.utils.audit_log import AuditLogMixin
from decimal import Decimal
from django.shortcuts import get_object_or_404
from service_payroll.utils.utils_tax import TaxDataExportService

logger = logging.getLogger(__name__)

class TaxSummaryUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get('static', 'false')
        employee = self.request.query_params.get('employee', 'false')
        payroll_run = self.request.query_params.get('payroll_run', 'false')
        location = self.request.query_params.get('location', 'false')

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee()
        if payroll_run == "true":
            builder.add_payroll_run()
        if location == "true":
            builder.add_location()

        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")
            location_id = self.request.query_params.get('location_id')

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            search = self.request.query_params.get("search",None)
            
            queryset = PayrollRun.objects.filter(company__id=company_id)
            if location_id:
                queryset = queryset.filter(location__id=location_id)

            fiscal_start_year = self.request.query_params.get('fiscal_start_year', None)
            fiscal_end_year = self.request.query_params.get('fiscal_end_year', None)
            if fiscal_end_year and not fiscal_start_year:
                raise ValidationError("Must provide fiscal start year for a given end year.")

            date_pattern = r"^\d{4}-\d{2}-\d{2}$"
            if fiscal_start_year and not re.match(date_pattern, fiscal_start_year):
                raise ValidationError("Invalid format for fiscal_start_year. Use YYYY-MM-DD")
            if fiscal_end_year and not re.match(date_pattern, fiscal_end_year):
                raise ValidationError("Invalid format for fiscal_end_year. Use YYYY-MM-DD")

            start_date = datetime.strptime(fiscal_start_year, "%Y-%m-%d").date() if fiscal_start_year else None
            end_date = datetime.strptime(fiscal_end_year, "%Y-%m-%d").date() if fiscal_end_year else None

            if company_id:
                company = Company.objects.get(pk=company_id)
                queryset = queryset.filter(company=company)
                
            if start_date and end_date:
                queryset = queryset.filter(
                    Q(fiscal_start_year__lte=end_date) & Q(fiscal_end_year__gte=start_date)
                ).distinct()

            if search:
                queryset = queryset.filter(
                    Q(run_name__icontains=search)|
                    Q(pay_period__period_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = PayrollRunListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise


    def fiscal_year_summary(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")
            fiscal_start_year = self.request.query_params.get('fiscal_start_year')
            fiscal_end_year = self.request.query_params.get('fiscal_end_year')
            location_id = self.request.query_params.get('location_id')

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            queryset = PayrollRun.objects.filter(company__id=company_id)
            if location_id:
                queryset = queryset.filter(location__id=location_id)

            if not fiscal_start_year or not fiscal_end_year:
                raise ValidationError("Both fiscal_start_year and fiscal_end_year are required.")

            date_pattern = r"^\d{4}-\d{2}-\d{2}$"
            if not re.match(date_pattern, fiscal_start_year) or not re.match(date_pattern, fiscal_end_year):
                raise ValidationError("Invalid date format. Use YYYY-MM-DD")

            start_date = datetime.strptime(fiscal_start_year, "%Y-%m-%d").date()
            end_date = datetime.strptime(fiscal_end_year, "%Y-%m-%d").date()

            payroll_runs = queryset.filter(
                Q(fiscal_start_year__lte=end_date) & Q(fiscal_end_year__gte=start_date)
            ).distinct()

            # Calculate totals from PayrollRecord
            total_net_salary = Decimal('0.00')
            total_tax_deducted = Decimal('0.00')
            
            for payroll_run in payroll_runs:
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
            data = {
                'fiscal_year': {
                    'start_date': start_date,
                    'end_date': end_date
                },
                'total_net_salary': total_net_salary,
                'total_tax_deducted': total_tax_deducted,
                'payroll_runs_count': payroll_runs.count(),
                'payroll_runs': []
            }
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
                
                data['payroll_runs'].append({
                    'id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'pay_period': payroll_run.pay_period.period_name if payroll_run.pay_period else None,
                    'total_net_salary': run_net_salary,
                    'total_tax_deducted': run_tax_deducted,
                    'employees_count': payroll_records.count()
                })
                return data
        except Exception:
            raise

    def payroll_run_summary(self,pk):
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run).order_by('employee__employee_id')

            total_net_salary = Decimal('0.00')
            total_tax_deducted = Decimal('0.00')

            for record in payroll_records:
                employee_net_salary = record.net_salary or Decimal('0.00')
                employee_tax_deducted = Decimal('0.00')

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


            data = {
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
            }
            return data
        except Exception:
            raise

    def employees_with_tax(self):
        try:
            payroll_run_id = self.request.query_params.get('payroll_run_id')
            if not payroll_run_id:
                raise ValidationError("payroll_run_id is required.")
            payroll_run = get_object_or_404(PayrollRun, pk=payroll_run_id)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run).order_by('employee__employee_id')
            employees_with_tax = []
            for record in payroll_records:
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

            data = {
                'payroll_run': {
                    'id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'pay_period': payroll_run.pay_period.period_name if payroll_run.pay_period else None
                },
                'total_employees_with_tax': len(employees_with_tax),
                'total_tax_deducted': sum(emp['total_tax_deducted'] for emp in employees_with_tax),
                'employees': employees_with_tax
            }
            return data
        except Exception:
            raise

    def employee_tax_details(self):
        try:
            payroll_run_id = self.request.query_params.get('payroll_run_id')
            employee_id = self.request.query_params.get('employee_id')

            if not payroll_run_id:
                raise ValidationError("payroll_run_id is required.")

            if not employee_id:
                raise ValidationError("employee_id is required.")

            payroll_run = get_object_or_404(PayrollRun, pk=payroll_run_id)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                raise ValidationError("Employee not found")

            try:
                payroll_record = PayrollRecord.objects.get(
                    payroll_run=payroll_run,
                    employee=employee
                )
            except PayrollRecord.DoesNotExist:
                raise ValidationError("Payroll record not found for this employee in the specified payroll run.")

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

            data = {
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
            return data
        except Exception:
            raise

    def export_fiscal_year_summary(self):
        try:
            fiscal_start_year = self.request.query_params.get('fiscal_start_year')
            fiscal_end_year = self.request.query_params.get('fiscal_end_year')
            export_format = self.request.query_params.get('export_format', 'pdf').lower()
            company_id = self.request.query_params.get('company_id','')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            try:
                company = Company.objects.get(pk=company_id)
            except:
                raise ValidationError("No company found with the given company ID")

            if not fiscal_start_year or not fiscal_end_year:
                raise ValidationError("Both fiscal_start_year and fiscal_end_year are required.")

            # Validate format
            if export_format not in ['excel', 'pdf']:
                raise ValidationError("Format must be 'excel' or 'pdf'")

            # Get fiscal year summary data
            fiscal_data = self.fiscal_year_summary()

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

            tax_data_export = TaxDataExportService()
            if export_format == 'excel':
                return tax_data_export._export_tax_excel(export_data, filename_base, totals_data, export_type='fiscal_year')
            else:
                return tax_data_export._export_tax_pdf(export_data, filename_base, totals_data, export_type='fiscal_year')
        except Exception:
            raise

    def export_payroll_run_summary(self,pk):
        try:
            export_format = self.request.query_params.get('export_format', 'pdf').lower()
            include_employee_details = self.request.query_params.get('include_employees', 'false')
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            if include_employee_details == 'true':
                include_employee_details = True
            else:
                include_employee_details = False

            try:
                company = Company.objects.get(pk=company_id)
            except:
                raise ValidationError("No company found with the given company ID")

            if export_format not in ['excel', 'pdf']:
                raise ValidationError("Format must be 'excel' or 'pdf'")

            # Get payroll run summary
            summary_response = self.payroll_run_summary(self.request, pk)
            if summary_response.status_code != 200:
                return summary_response

            summary_data = summary_response.data

            # Get employees with tax if requested
            employees_data = []
            if include_employee_details:
                # Create a modified request with payroll_run_id parameter
                from django.http import QueryDict
                modified_params = self.request.GET.copy()
                modified_params['payroll_run_id'] = str(pk)
                
                # Create a new request object with the modified query parameters
                class ModifiedRequest:
                    def __init__(self, original_request, new_params):
                        self.query_params = new_params
                        # Copy other necessary attributes
                        for attr in ['user', 'method', 'META']:
                            if hasattr(original_request, attr):
                                setattr(self, attr, getattr(original_request, attr))
                
                modified_request = ModifiedRequest(self.request, modified_params)
                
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

            tax_data_export = TaxDataExportService()
            if export_format == 'excel':
                return tax_data_export._export_tax_excel(export_data, filename_base, totals_data, export_type='payroll_run')
            else:
                return tax_data_export._export_tax_pdf(export_data, filename_base, totals_data, export_type='payroll_run')
        except Exception:
            raise

    def export_employee_tax_details(self):
        try:
            payroll_run_id = self.request.query_params.get('payroll_run_id')
            employee_id = self.request.query_params.get('employee_id')
            export_format = self.request.query_params.get('export_format', 'pdf').lower()
            company_id = self.request.query_params.get('company_id','')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            try:
                company = Company.objects.get(pk=company_id)
            except:
                raise ValidationError("No company found with the given company ID")

            if not payroll_run_id or not employee_id:
                raise ValidationError("Both payroll_run_id and employee_id are required.")

            if export_format not in ['excel', 'pdf']:
                raise ValidationError("Format must be 'excel' or 'pdf'")

            # Get employee tax details
            details_response = self.employee_tax_details(self.request)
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

            tax_data_export = TaxDataExportService()
            if export_format == 'excel':
                return tax_data_export._export_tax_excel(export_data, filename_base, totals_data, export_type='employee_details')
            else:
                return tax_data_export._export_tax_pdf(export_data, filename_base, totals_data, export_type='employee_details')
        except Exception:
            raise
