from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData
from django.core.exceptions import ValidationError as DjangoValidationError
from decimal import InvalidOperation
import pandas as pd
from .payroll_run import PayrollRunViewSet
from attendance.models import AttendanceRecord

class PayrollRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing individual payroll records with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollRecord.objects.filter(employee__employee_company__in=companies).select_related(
            'payroll_run', 'employee'
        ).prefetch_related('line_items')

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll records"""
        try:
            queryset = self.get_queryset(request)

            # Filter by payroll run if provided
            payroll_run_id = request.query_params.get('payroll_run_id')
            if payroll_run_id:
                queryset = queryset.filter(payroll_run_id=payroll_run_id)

            # Filter by employee if provided
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            serializer = PayrollRecordSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll records: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'])
    def fetch_payroll_record(self, request, pk=None):
        """Fetch a single payroll record with full details"""
        try:
            payroll_record = get_object_or_404(PayrollRecord, pk=pk)
            serializer = PayrollRecordDetailSerializer(payroll_record)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Payroll record not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['put'])
    def update_payroll_record(self, request):
        try:
            payroll_records_data = request.data.get('payroll_records', [])
            updated_data = []

            with transaction.atomic():
                for record_data in payroll_records_data:
                    pk = record_data.get('id')
                    if not pk:
                        raise serializers.ValidationError(f"Missing 'id' in record: {record_data}")

                    payroll_record = get_object_or_404(PayrollRecord, pk=pk)

                    if payroll_record.payroll_run.status not in ['DRAFT','CALCULATED','FINALIZED']:
                        return Response({"error": "You cannot update payroll records as already approved"}, status=status.HTTP_400_BAD_REQUEST)

                    # Check if payroll record can be updated
                    if payroll_record.payroll_run.status in ['FINALIZED', 'PAID']:
                        raise serializers.ValidationError(
                            f"Cannot update record {pk}: Payroll run is finalized or paid."
                        )

                    old_data = PayrollRecordSerializer(payroll_record).data

                    # Check if attendance fields are being updated
                    attendance_fields = [
                        'days_worked', 'days_absent', 'days_on_leave', 
                        'total_working_days', 'total_days_in_the_month'
                    ]
                    attendance_fields_updated = any(field in record_data for field in attendance_fields)

                    # Store old attendance values if attendance is being updated
                    old_attendance_data = {}
                    if attendance_fields_updated:
                        for field in attendance_fields:
                            old_attendance_data[field] = getattr(payroll_record, field, 0)
                        old_attendance_data['salary_for_this_month'] = payroll_record.salary_for_this_month

                    serializer = PayrollRecordSerializer(
                        payroll_record,
                        data=record_data,
                        partial=True
                    )

                    if not serializer.is_valid():
                        raise serializers.ValidationError({
                            "record_id": pk,
                            "errors": serializer.errors
                        })

                    updated_record = serializer.save()

                    # If attendance fields were updated, recalculate salary
                    if attendance_fields_updated:
                        salary_recalc_result = self._recalculate_salary_based_on_attendance(updated_record)
                        if salary_recalc_result['success']:
                            # Recalculate gross and net salary with updated line items
                            updated_record.calculate_gross_salary()
                            updated_record.calculate_net_salary()
                            updated_record.save()
                            
                            # Log salary recalculation details
                            print(f"Salary recalculated for employee {updated_record.employee.employee_id}: "
                                f"Salary: {salary_recalc_result['old_salary']} -> {salary_recalc_result['new_salary']}, "
                                f"Deductions changed by: {salary_recalc_result['net_deduction_change']}")
                        else:
                            # Log the error but don't fail the entire operation
                            print(f"Warning: Could not recalculate salary for employee {updated_record.employee.employee_id}: "
                                f"{salary_recalc_result.get('error', 'Unknown error')}")

                    # Recalculate payroll run totals
                    self._recalculate_payroll_run_totals(updated_record.payroll_run)

                    new_data = PayrollRecordSerializer(updated_record).data
                    changes = self._get_changes(old_data, new_data) or {}

                    # Add salary recalculation info to changes if applicable
                    if attendance_fields_updated and salary_recalc_result.get('success'):
                        changes['salary_recalculation'] = {
                            'old_salary_for_month': float(salary_recalc_result['old_salary']) if salary_recalc_result['old_salary'] else 0,
                            'new_salary_for_month': float(salary_recalc_result['new_salary']),
                            'attendance_deductions': float(salary_recalc_result['deductions']),
                            'removed_deductions': float(salary_recalc_result['removed_deductions']),
                            'net_deduction_change': float(salary_recalc_result['net_deduction_change']),
                            'line_items_recreated': True,
                            'attendance_changes': {
                                field: {
                                    'old': old_attendance_data.get(field, 0),
                                    'new': getattr(updated_record, field, 0)
                                }
                                for field in attendance_fields
                                if field in record_data  # or row for Excel
                            }
                        }

                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRecord',
                        record_id=str(pk),
                        changes=changes
                    )

                    updated_data.append(new_data)

            return Response(updated_data, status=status.HTTP_200_OK)

        except serializers.ValidationError as ve:
            return Response({"error": str(ve)}, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            print(f"Exception occurred: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Failed to update payroll records: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['post'])
    def bulk_update_from_excel(self, request):
        """
        Bulk update payroll records from uploaded Excel file
        Only specific columns are allowed to be updated
        """
        try:
            if 'file' not in request.FILES:
                return Response({"error": "No file provided"}, status=status.HTTP_400_BAD_REQUEST)
            
            file = request.FILES['file']
            
            if not file.name.endswith(('.xlsx', '.xls')):
                return Response({"error": "File must be Excel format (.xlsx or .xls)"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Read Excel file
            try:
                df = pd.read_excel(file)
            except Exception as e:
                return Response({"error": f"Failed to read Excel file: {str(e)}"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Define allowed columns and their model field mappings
            allowed_columns = {
                'Total Allowances': 'total_allowances',
                'Total Overtime Amount': 'total_overtime',
                'Total Bonuses': 'total_bonuses',
                'Total Deductions (without Tax)': 'total_deductions',
                'Tax Deductions': 'tax_deductions',
                'Loan Deductions': 'loan_deductions',
                'Advance Deductions': 'advance_deductions',
                'Overtime Hours': 'overtime_hours',
                'Total Days in Month': 'total_days_in_the_month',
                'Total Working Days': 'total_working_days',
                'Days Worked': 'days_worked',
                'Days Absent': 'days_absent',
                'Days on Leave': 'days_on_leave',
                'Payment Date': 'payment_date'
            }
            
            # Validate required columns exist
            if 'Employee ID' not in df.columns:
                return Response({"error": "Employee ID column is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Remove empty rows
            df = df.dropna(subset=['Employee ID'])
            
            results = {
                'total_rows': len(df),
                'successful': 0,
                'failed': 0,
                'errors': [],
                'updated_fields': []
            }
            
            updated_records = []
            payroll_runs_to_recalculate = set()
            
            with transaction.atomic():
                for index, row in df.iterrows():
                    try:
                        employee_id = str(row['Employee ID']).strip()
                        
                        # Find payroll record by employee ID
                        # If multiple records exist, you may want to add additional filters
                        payroll_records = PayrollRecord.objects.filter(
                            employee__employee_id=employee_id
                        ).select_related('payroll_run', 'employee')
                        
                        # If you need to filter by specific payroll run or date range
                        # Add additional filters here based on your needs
                        
                        if not payroll_records.exists():
                            results['errors'].append(f"Row {index + 2}: No payroll record found for employee {employee_id}")
                            results['failed'] += 1
                            continue
                        
                        # If multiple records, take the most recent one or add logic to specify which one
                        payroll_record = payroll_records.first()
                        
                        if payroll_record.payroll_run.status not in ['DRAFT','CALCULATED','FINALIZED']:
                            return Response({"error": "You cannot update payroll records as already approved"}, status=status.HTTP_400_BAD_REQUEST)

                        # Check if payroll record can be updated
                        if payroll_record.payroll_run.status in ['FINALIZED', 'PAID']:
                            results['errors'].append(f"Row {index + 2}: Cannot update employee {employee_id} - payroll run is finalized or paid")
                            results['failed'] += 1
                            continue
                        
                        # Store old data for change tracking
                        old_data = {}
                        updated_fields = []
                        
                        # Process only allowed columns
                        attendance_fields_updated = False
                        attendance_field_names = ['Days Worked', 'Days Absent', 'Days on Leave', 'Total Working Days', 'Total Days in Month']

                        # Process only allowed columns
                        for excel_column, model_field in allowed_columns.items():
                            if excel_column in df.columns and pd.notna(row[excel_column]):
                                try:
                                    # Get old value
                                    old_value = getattr(payroll_record, model_field)
                                    old_data[model_field] = old_value
                                    
                                    # Convert value based on field type
                                    new_value = row[excel_column]
                                    
                                    if model_field == 'payment_date':
                                        # Handle date field (existing code)
                                        if pd.notna(new_value):
                                            if isinstance(new_value, str):
                                                try:
                                                    from datetime import datetime
                                                    new_value = datetime.strptime(new_value, '%Y-%m-%d').date()
                                                except ValueError:
                                                    try:
                                                        new_value = datetime.strptime(new_value, '%m/%d/%Y').date()
                                                    except ValueError:
                                                        results['errors'].append(f"Row {index + 2}: Invalid date format for employee {employee_id} in {excel_column}")
                                                        continue
                                            elif hasattr(new_value, 'date'):
                                                new_value = new_value.date()
                                        else:
                                            new_value = None
                                    elif model_field in ['days_worked', 'days_absent', 'days_on_leave', 'total_working_days', 'total_days_in_the_month']:
                                        # Handle integer fields
                                        try:
                                            new_value = int(float(new_value)) if pd.notna(new_value) else 0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid integer value for employee {employee_id} in {excel_column}")
                                            continue
                                    else:
                                        # Handle decimal fields
                                        try:
                                            new_value = Decimal(str(new_value)) if pd.notna(new_value) else Decimal('0.00')
                                        except (ValueError, TypeError, InvalidOperation):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for employee {employee_id} in {excel_column}")
                                            continue
                                    
                                    # Update only if value changed
                                    if old_value != new_value:
                                        setattr(payroll_record, model_field, new_value)
                                        updated_fields.append({
                                            'field': excel_column,
                                            'old_value': float(old_value) if isinstance(old_value, Decimal) else old_value,
                                            'new_value': float(new_value) if isinstance(new_value, Decimal) else new_value
                                        })
                                        
                                        # Check if this is an attendance field
                                        if excel_column in attendance_field_names:
                                            attendance_fields_updated = True
                                
                                except Exception as e:
                                    results['errors'].append(f"Row {index + 2}: Error updating {excel_column} for employee {employee_id}: {str(e)}")
                                    continue
                        
                        # Only save if there were actual changes
                        if updated_fields:
                            try:
                                # If attendance was updated, recalculate salary first
                                if attendance_fields_updated:
                                    salary_recalc_result = self._recalculate_salary_based_on_attendance(payroll_record)
                                    if salary_recalc_result['success']:
                                        # Add salary recalculation info to updated fields for logging
                                        updated_fields.append({
                                            'field': 'Salary for This Month (Recalculated)',
                                            'old_value': float(salary_recalc_result['old_salary']) if salary_recalc_result['old_salary'] else 0,
                                            'new_value': float(salary_recalc_result['new_salary'])
                                        })
                                        updated_fields.append({
                                            'field': 'Attendance Deductions (New)',
                                            'old_value': float(salary_recalc_result['removed_deductions']),
                                            'new_value': float(salary_recalc_result['deductions'])
                                        })
                                        updated_fields.append({
                                            'field': 'Net Deduction Change',
                                            'old_value': 0,
                                            'new_value': float(salary_recalc_result['net_deduction_change'])
                                        })
                                    else:
                                        results['errors'].append(f"Row {index + 2}: Error recalculating salary for employee {employee_id}: {salary_recalc_result.get('error', 'Unknown error')}")
                                        continue

                                    if ((payroll_record.days_worked or 0)+ (payroll_record.days_absent or 0) + (payroll_record.days_on_leave or 0) != (payroll_record.total_working_days or 0)):
                                        results['errors'].append(
                                            f"Row {index + 2}: Attendance mismatch for employee {employee_id} - "
                                            f"(Worked {payroll_record.days_worked}, Absent {payroll_record.days_absent}, "
                                            f"Leave {payroll_record.days_on_leave}) != Total Working Days {payroll_record.total_working_days}"
                                        )
                                        results['failed'] += 1
                                        continue
                                
                                # Validate the record before saving
                                payroll_record.full_clean()
                                
                                # Recalculate gross and net salary (this will use the updated line items)
                                payroll_record.calculate_gross_salary()
                                payroll_record.calculate_net_salary()
                                
                                payroll_record.save()
                                
                                updated_records.append({
                                    'employee_id': employee_id,
                                    'employee_name': f"{payroll_record.employee.employee_first_name} {payroll_record.employee.employee_last_name}",
                                    'updated_fields': updated_fields
                                })
                                
                                payroll_runs_to_recalculate.add(payroll_record.payroll_run.id)
                                results['successful'] += 1
                                
                                # Log the update action
                                self.log_action(
                                    request=request,
                                    action='UPDATE',
                                    model_name='PayrollRecord',
                                    record_id=str(payroll_record.id),
                                    changes={
                                        'employee_id': employee_id,
                                        'updated_fields': updated_fields,
                                        'source': 'excel_bulk_update',
                                        'attendance_recalculated': attendance_fields_updated
                                    }
                                )
                                
                            except DjangoValidationError as ve:
                                results['errors'].append(f"Row {index + 2}: Validation error for employee {employee_id}: {str(ve)}")
                                results['failed'] += 1
                            except Exception as e:
                                results['errors'].append(f"Row {index + 2}: Error saving employee {employee_id}: {str(e)}")
                                results['failed'] += 1
                        else:
                            # No changes detected
                            pass
                    
                    except Exception as e:
                        results['errors'].append(f"Row {index + 2}: Unexpected error: {str(e)}")
                        results['failed'] += 1
                
                # Recalculate payroll run totals for affected runs
                for payroll_run_id in payroll_runs_to_recalculate:
                    try:
                        payroll_run = PayrollRun.objects.get(id=payroll_run_id)
                        self._recalculate_payroll_run_totals(payroll_run)
                    except Exception as e:
                        results['errors'].append(f"Error recalculating totals for payroll run {payroll_run_id}: {str(e)}")
            
            results['updated_records'] = updated_records
            
            # Log the bulk update action
            self.log_action(
                request=request,
                action='BULK_UPDATE',
                model_name='PayrollRecord',
                record_id='excel_bulk_update',
                changes={
                    'total_rows': results['total_rows'],
                    'successful': results['successful'],
                    'failed': results['failed'],
                    'file_name': file.name,
                    'updated_records_count': len(updated_records)
                }
            )
            
            return Response(results, status=status.HTTP_200_OK)
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            
            # Log the error
            self.log_action(
                request=request,
                action='BULK_UPDATE',
                model_name='PayrollRecord',
                record_id='excel_bulk_update_failed',
                changes={
                    'error': str(e),
                    'file_name': file.name if 'file' in locals() else 'unknown'
                }
            )
            
            return Response(
                {"error": f"Failed to process Excel file: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        
    def _recalculate_payroll_run_totals(self,payroll_run):
        records = payroll_run.payroll_records.all()
        payroll_run.total_employees = records.count()
        payroll_run.total_gross_pay = Decimal(sum(record.gross_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_deductions = Decimal(sum(record.total_deductions for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_net_pay = Decimal(sum(record.net_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.save()

    def _recalculate_salary_based_on_attendance(self, payroll_record):
        try:
            from service_payroll.utils.utils_workhours import get_employee_salary_for_the_month
            from service_payroll.models import PayrollSettings, PayrollLineItem
            
            employee = payroll_record.employee
            payroll_settings = PayrollSettings.objects.get(company=employee.employee_company)
            pay_period = payroll_record.payroll_run.pay_period

            # Create working data from payroll record
            working_data = {
                'total_working_days': payroll_record.total_working_days or 0,
                'total_days_in_the_month': payroll_record.total_days_in_the_month or 0,
                'days_worked': payroll_record.days_worked or 0,
                'days_absent': payroll_record.days_absent or 0,
                'days_on_leave': payroll_record.days_on_leave or 0,
                'days_late': AttendanceRecord.objects.filter(
                    employee=employee,
                    date__range=[pay_period.start_date, pay_period.end_date],
                    status='late'
                ).count(),
                'total_overtime_hours': payroll_record.overtime_hours or Decimal('0.00'),
            }
            
            # Store old values for comparison
            old_salary = payroll_record.salary_for_this_month
            old_total_deductions = payroll_record.total_deductions
            
            # Remove existing attendance-based deduction line items using description
            removed_deductions = PayrollLineItem.objects.filter(
                payroll_record=payroll_record,
                line_item_type='DEDUCTION'
            ).filter(
                Q(description='Salary Deduction for Absent Days') |
                Q(description='Salary Deduction for Late Days')
            )
            
            # Calculate total removed deductions
            total_removed_deductions = sum(item.amount for item in removed_deductions)
            removed_deductions.delete()
            
            # Recalculate monthly salary based on updated attendance
            monthly_salary_data = get_employee_salary_for_the_month(
                employee, working_data, payroll_settings.allow_late_penalty
            )
            
            # Update both salary fields
            payroll_record.salary_for_this_month = monthly_salary_data['salary_for_the_month']
            
            # Create new line items for attendance deductions
            new_line_items = monthly_salary_data['line_items']['line_items']
            total_new_deductions = monthly_salary_data['line_items']['total_salary_deduction_due_to_late_and_absent']
            
            # Create new PayrollLineItem records (exclude calculation_type)
            for item_data in new_line_items:
                # Remove calculation_type from item_data before creating
                filtered_item_data = {k: v for k, v in item_data.items() if k != 'calculation_type'}
                PayrollLineItem.objects.create(
                    payroll_record=payroll_record,
                    **filtered_item_data
                )
            
            # Update total deductions
            payroll_record.total_deductions = Decimal(
                old_total_deductions - total_removed_deductions + total_new_deductions
            ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            
            return {
                'success': True,
                'old_salary': old_salary,
                'new_salary': payroll_record.salary_for_this_month,
                'deductions': total_new_deductions,
                'removed_deductions': total_removed_deductions,
                'net_deduction_change': total_new_deductions - total_removed_deductions
            }
            
        except Exception as e:
            print(f"Error recalculating salary based on attendance: {str(e)}")
            return {'success': False, 'error': str(e)}

    @action(detail=False,methods=['get'])
    def export_template(self, request):
        """
        Export payroll data in CSV, Excel, or PDF format
        
        Query Parameters:
        - type: csv, excel, or pdf (default: excel)
        - company: Company ID (optional)
        - locations: Comma-separated location IDs (optional)
        - payroll_run: Payroll run ID (optional)
        - employee_id: Employee ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        """
        
        try:
            # Get query parameters
            export_format = request.query_params.get('type', 'excel').lower()
            company_id = request.query_params.get('company')
            location_ids = request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else []
            payroll_run_id = request.query_params.get('payroll_run')
            employee_id = request.query_params.get('employee_id')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            
            # Log the export attempt
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export',
                changes={
                    'export_format': export_format,
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                }
            )
            
            # Validate format
            if export_format not in ['csv', 'excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'csv', 'excel', or 'pdf'"},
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
            if location_ids and location_ids[0]:  # Check if not empty
                try:
                    # Convert to integers and filter
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    locations = CompanyLocation.objects.filter(id__in=location_ids)
                    
                    # Check if user has access to these locations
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
                    start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__start_date__gte=start_date)
                except ValueError:
                    return Response(
                        {"error": "Invalid start_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if end_date:
                try:
                    end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__end_date__lte=end_date)
                except ValueError:
                    return Response(
                        {"error": "Invalid end_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get payroll records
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
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Prepare data for export
            export_data = []
            for record in payroll_records:
                # Calculate additional fields
                total_days_in_month = record.total_days_in_the_month or 0
                total_working_days = record.total_working_days or 0
                days_worked = record.days_worked or 0
                days_absent = record.days_absent or 0
                days_on_leave = record.days_on_leave or 0
                
                # Employee info
                # employee_name = f"{record.employee.employee_first_name or ''} {record.employee.employee_last_name or ''}".strip()

                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                row_data = {
                    'Employee ID': record.employee.employee_id,
                    'Employee Name': record.employee.employee_full_name(),
                    'Company': record.employee.employee_company.name if record.employee.employee_company else '',
                    'Location': record.employee.employee_working_location.name if record.employee.employee_working_location else '',
                    'Department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'Designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'Pay Period': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                    'Payroll Run': record.payroll_run.run_name,
                    'Base Salary': float(record.base_salary or 0),
                    'Total Allowances': float(record.total_allowances or 0),
                    'Total Overtime Amount': float(record.total_overtime or 0),
                    'Total Bonuses': float(record.total_bonuses or 0),
                    'Gross Salary': float(record.gross_salary or 0),
                    'Total Deductions (without Tax)': float(record.total_deductions or 0),
                    'Tax Deductions': float(record.tax_deductions or 0),
                    'Loan Deductions': float(record.loan_deductions or 0),
                    'Advance Deductions': float(record.advance_deductions or 0),
                    'Net Salary': float(record.net_salary or 0),
                    'Total Days in Month': total_days_in_month,
                    'Total Working Days': total_working_days,
                    'Days Worked': days_worked,
                    'Days Absent': days_absent,
                    'Days on Leave': days_on_leave,
                    'Overtime Hours': float(record.overtime_hours or 0),
                    'Is Paid': 'Yes' if record.is_paid else 'No',
                    'Payment Date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else '',
                    'Created At': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                    'Bank Name': bank_name,
                    'Account Number': account_number,
                }
                export_data.append(row_data)
            
            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename_base = f"Payroll_{payroll_run.run_name}_export_{timestamp}"
            
            # Log successful export
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export_success',
                changes={
                    'export_format': export_format,
                    'records_exported': len(export_data),
                    'filename': filename_base,
                    'filters_applied': {
                        'company_id': company_id,
                        'location_ids': location_ids,
                        'payroll_run_id': payroll_run_id,
                        'start_date': start_date,
                        'end_date': end_date,
                    }
                }
            )
            
            # Export based on format
            if export_format == 'csv':
                return PayrollRunViewSet._export_csv(export_data, filename_base)
            elif export_format == 'excel':
                return PayrollRunViewSet._export_excel(export_data, filename_base)
            elif export_format == 'pdf':
                return PayrollRunViewSet._export_pdf(export_data, filename_base)

        except Exception as e:
            # Log export failure
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export_failed',
                changes={
                    'error': str(e),
                    'export_format': export_format,
                    'filters_applied': {
                        'company_id': company_id,
                        'location_ids': location_ids,
                        'payroll_run_id': payroll_run_id,
                        'start_date': start_date,
                        'end_date': end_date,
                    }
                }
            )
            
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )