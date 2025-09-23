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
import pandas as pd
from .payroll_run import PayrollRunViewSet
from service_leave_management.models import EmployeeLeaveBalance
from collections import OrderedDict
from service_payroll.utils.utils_tax import TaxCalculationService
from service_payroll.utils.utils_payroll import PayrollUtils
import copy
from service_leave_management.models import CompanyLeavePolicy,LeaveRequest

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
            queryset = self.get_queryset(request).order_by('employee__employee_id')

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
            payroll_run = None
            failed_updates = []

            with transaction.atomic():
                for record in payroll_records_data:
                    try:
                        print(f"Processing update for employee: {record.get('employee_id_display', 'Unknown')}")
                        
                        p_r = PayrollRecordViewSet.update_payroll_record_calculation(record)
                        payroll_run = p_r.payroll_run
                        
                        # Verify the calculation is correct
                        calculated_net = p_r.gross_salary - p_r.total_deductions
                        if abs(calculated_net - p_r.net_salary) > Decimal('0.01'):
                            raise serializers.ValidationError(
                                f"Calculation validation failed for {p_r.employee.employee_id}: "
                                f"Gross ({p_r.gross_salary}) - Deductions ({p_r.total_deductions}) = {calculated_net} "
                                f"but Net Salary is {p_r.net_salary}"
                            )
                        
                        serializer = PayrollRecordSerializer(p_r)
                        updated_data.append(serializer.data)
                        
                        print(f"Successfully updated {p_r.employee.employee_id}: "
                            f"Gross={p_r.gross_salary}, Deductions={p_r.total_deductions}, Net={p_r.net_salary}")
                        
                    except Exception as e:
                        employee_info = record.get('employee_id_display', 'Unknown')
                        employee_name = record.get('employee_name', 'Unknown')
                        error_msg = f'Error updating payroll record for employee {employee_info} - {employee_name}: {str(e)}'
                        
                        print(f"Failed to update {employee_info}: {str(e)}")
                        failed_updates.append({
                            'employee_id': employee_info,
                            'employee_name': employee_name,
                            'error': str(e)
                        })
                        
                        # For debugging, continue with other records instead of failing completely
                        continue
                
                if failed_updates:
                    # If there were failures, return them for debugging
                    return Response({
                        'error': 'Some payroll records failed to update',
                        'failed_updates': failed_updates,
                        'successful_updates': len(updated_data)
                    }, status=status.HTTP_400_BAD_REQUEST)
                
            # Recalculate payroll run totals
            if payroll_run:
                self._recalculate_payroll_run_totals(payroll_run)
                
                # Validate payroll run totals as well
                print(f"Payroll Run Totals - Employees: {payroll_run.total_employees}, "
                    f"Gross: {payroll_run.total_gross_pay}, "
                    f"Deductions: {payroll_run.total_deductions}, "
                    f"Net: {payroll_run.total_net_pay}")
            
            return Response(updated_data, status=status.HTTP_200_OK)

        except serializers.ValidationError as ve:
            print(f"Validation error: {str(ve)}")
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
            
            # Validate required columns exist
            if 'PayRoll Record ID (!Do Not Delete This Column!)' not in df.columns:
                return Response({"error": "PayRoll Record ID column is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Remove empty rows
            df = df.dropna(subset=['PayRoll Record ID (!Do Not Delete This Column!)'])
            
            # Define columns to ignore during update (read-only columns)
            ignored_columns = {
                'PayRoll Record ID (!Do Not Delete This Column!)',
                'S/N',
                'EMP.ID',
                'Name', 
                'Designation',
                'J.Date',
                'Gross Salary',
                'Holidays',
                'Benefits',
                'Gross Pay',
                'Total Income',
                'Adjust'

            }
            
            results = {
                'total_rows': len(df),
                'successful': 0,
                'failed': 0,
                'errors': [],
                'updated_records': []
            }
            
            
            with transaction.atomic():
                # Pre-fetch column category mapping for efficiency
                column_category_cache = {}
                try:
                    # Get all unique payroll runs from the Excel data
                    payroll_run_ids = set()
                    for _, row in df.iterrows():
                        try:
                            record_id = str(row['PayRoll Record ID (!Do Not Delete This Column!)']).strip()
                            temp_record = PayrollRecord.objects.get(id=record_id)
                            payroll_run_ids.add(temp_record.payroll_run.id)
                        except:
                            continue
                    
                    # Fetch sample records from these payroll runs to build category mapping
                    sample_records = PayrollRecord.objects.select_related('payroll_run','employee').filter(
                        payroll_run_id__in=payroll_run_ids
                    )
                    
                    # Build the category mapping once
                    for sample_record in sample_records:
                        # Check allowances
                        if sample_record.allowances:
                            for col in sample_record.allowances.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'allowances'
                        
                        # Check regular_deductions  
                        if sample_record.regular_deductions:
                            for col in sample_record.regular_deductions.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'regular_deductions'
                        
                        # Check bonuses
                        if sample_record.bonuses:
                            for col in sample_record.bonuses.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'bonuses'
                        
                        # Check overtime
                        if sample_record.overtime:
                            for col in sample_record.overtime.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'overtime'
                        
                        # Check tax_deductions
                        if sample_record.tax_deductions:
                            for col in sample_record.tax_deductions.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'tax_deductions'
                        
                        # Check loan_deductions
                        if sample_record.loan_deductions:
                            for col in sample_record.loan_deductions.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'loan_deductions'
                        
                        # Check advance_deductions
                        if sample_record.advance_deductions:
                            for col in sample_record.advance_deductions.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'advance_deductions'
                        
                        # Check remaining_amount_after_company_tax_policy
                        if sample_record.remaining_amount_after_company_tax_policy:
                            for col in sample_record.remaining_amount_after_company_tax_policy.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'remaining_amount_after_company_tax_policy'
                        
                        # Check outstanding_deductions
                        if sample_record.outstanding_deductions:
                            for col in sample_record.outstanding_deductions.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'outstanding_deductions'

                        if sample_record.outstanding_deductions_for_current_month:
                            for col in sample_record.outstanding_deductions_for_current_month.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'outstanding_deductions_for_current_month'
                        
                        # Check attendance_deductions
                        if sample_record.attendance_deductions:
                            for col in sample_record.attendance_deductions.keys():
                                if col not in column_category_cache:
                                    column_category_cache[col] = 'attendance_deductions'

                except Exception as e:
                    print(f"Error building column category cache: {str(e)}")
                
                for index, row in df.iterrows():
                    try:
                        payroll_record_id = str(row['PayRoll Record ID (!Do Not Delete This Column!)']).strip()
                        
                        # Find payroll record by ID
                        try:
                            payroll_record = PayrollRecord.objects.get(id=payroll_record_id)
                        except PayrollRecord.DoesNotExist:
                            results['errors'].append(f"Row {index + 2}: No payroll record found with ID {payroll_record_id}")
                            results['failed'] += 1
                            continue
                        
                        if payroll_record.payroll_run.status not in ['DRAFT','CALCULATED','FINALIZED']:
                            results['errors'].append(f"Row {index + 2}: Cannot update payroll record - status is {payroll_record.payroll_run.status}")
                            results['failed'] += 1
                            continue

                        # Get current record data structure for mapping
                        current_allowances = payroll_record.allowances or {}
                        current_overtime = payroll_record.overtime or {}
                        current_bonuses = payroll_record.bonuses or {}
                        current_regular_deductions = payroll_record.regular_deductions or {}
                        current_tax_deductions = payroll_record.tax_deductions or {}
                        current_remaining_tax = payroll_record.remaining_amount_after_company_tax_policy or {}
                        current_loan_deductions = payroll_record.loan_deductions or {}
                        current_advance_deductions = payroll_record.advance_deductions or {}
                        current_outstanding_deductions = payroll_record.outstanding_deductions or {}
                        current_outstanding_deductions_for_current_month = payroll_record.outstanding_deductions_for_current_month or {}
                        current_attendance_deductions = payroll_record.attendance_deductions or {}
                        
                        # Prepare record data structure
                        record_data = {
                            'id': payroll_record_id,
                            'allowances': current_allowances.copy(),
                            'overtime': current_overtime.copy(),
                            'bonuses': current_bonuses.copy(),
                            'regular_deductions': current_regular_deductions.copy(),
                            'tax_deductions': current_tax_deductions.copy(),
                            'remaining_amount_after_company_tax_policy': current_remaining_tax.copy(),
                            'loan_deductions': current_loan_deductions.copy(),
                            'advance_deductions': current_advance_deductions.copy(),
                            'outstanding_deductions': current_outstanding_deductions.copy(),
                            'current_outstanding_deductions_for_current_month':current_outstanding_deductions_for_current_month.copy(),
                            'attendance_deductions': current_attendance_deductions.copy(),
                            'total_days_in_the_month': payroll_record.total_days_in_the_month or 0,
                            'total_working_days': payroll_record.total_working_days or 0,
                            'weekly_holidays': payroll_record.weekly_holidays or 0,
                            'special_holidays': payroll_record.special_holidays or 0,
                            'holidays': (payroll_record.weekly_holidays or 0) + (payroll_record.special_holidays or 0),
                            'days_worked': payroll_record.days_worked or 0,
                            'days_absent': payroll_record.days_absent or 0,
                            'days_on_leave': payroll_record.days_on_leave or 0,
                            'days_present': payroll_record.days_present or 0,
                            'days_late': payroll_record.days_late or 0,
                            'days_half_day': payroll_record.days_half_day or 0,
                        }
                        
                        updated_fields = []
                        
                        # Process all columns except ignored ones
                        for column in df.columns:
                            if (column in ignored_columns or 
                                column.startswith('Paid Outstanding')):
                                continue
                                
                            try:
                                new_value = row[column]
                                old_value = None
                                
                                # Handle working days fields
                                if column in ['Work Days','Absent Days','Late Days']:
                                    field_map = {
                                        'Work Days': 'days_worked',
                                        'Absent Days': 'days_absent',
                                        'Late Days': 'days_late'
                                    }
                                    field_name = field_map[column]
                                    old_value = record_data[field_name]
                                    try:
                                        new_value = int(float(new_value)) if pd.notna(new_value) else 0
                                    except (ValueError, TypeError):
                                        results['errors'].append(f"Row {index + 2}: Invalid integer value for {column}")
                                        continue
                                    
                                    if old_value != new_value:
                                        record_data[field_name] = new_value
                                        updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                
                                # Map to appropriate dictionary based on existing structure
                                else:
                                    # Check which dictionary this column belongs to
                                    dict_found = False
                                    
                                    # Check allowances
                                    if column in current_allowances:
                                        old_value = current_allowances[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['allowances'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check overtime
                                    elif column in current_overtime:
                                        old_value = current_overtime[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['overtime'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True

                                    # Check overtime
                                    elif column in current_outstanding_deductions_for_current_month:
                                        old_value = current_overtime[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['current_outstanding_deductions_for_current_month'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check bonuses
                                    elif column in current_bonuses:
                                        old_value = current_bonuses[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['bonuses'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check regular deductions
                                    elif column in current_regular_deductions:
                                        old_value = current_regular_deductions[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['regular_deductions'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check tax deductions
                                    elif column in current_tax_deductions:
                                        old_value = current_tax_deductions[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['tax_deductions'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check remaining tax
                                    elif column in current_remaining_tax:
                                        old_value = current_remaining_tax[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['remaining_amount_after_company_tax_policy'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check loan deductions
                                    elif column in current_loan_deductions:
                                        old_value = current_loan_deductions[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['loan_deductions'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Check advance deductions
                                    elif column in current_advance_deductions:
                                        old_value = current_advance_deductions[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['advance_deductions'][column] = new_value
                                            updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})
                                        dict_found = True
                                    
                                    # Handle new columns using cached category discovery
                                    else:
                                        # Use cached category or default to allowances
                                        target_category = column_category_cache.get(column, 'allowances')
                                        
                                        # Process the column with discovered/default category
                                        old_value = 0.0  # New columns default to 0
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        
                                        if old_value != new_value:
                                            record_data[target_category][column] = new_value
                                            updated_fields.append({
                                                'field': column, 
                                                'old_value': old_value, 
                                                'new_value': new_value,
                                                'discovered_category': target_category
                                            })
                                        
                                        dict_found = True
                            
                            except Exception as e:
                                results['errors'].append(f"Row {index + 2}: Error processing {column}: {str(e)}")
                                continue
                        
                        # Only update if there were changes
                        if updated_fields:
                            try:
                                # Validate attendance days sum
                                if ((record_data.get('days_present', 0) + record_data.get('days_late', 0) + record_data.get('days_half_day', 0))> record_data.get('total_working_days', 0)):
                                    results['errors'].append(
                                        f"Row {index + 2}: Attendance mismatch - sum of Present, Late and Half-day exceeds total working days"
                                    )
                                    results['failed'] += 1
                                    continue
                                
                                # Use the helper function to update the record
                                #updated_record = PayrollRecordViewSet.update_payroll_record_calculation(record_data)
                                
                                results['updated_records'].append({
                                    'payroll_record_id': payroll_record_id,
                                    'employee_id': payroll_record.employee.employee_id,
                                    'employee_name': payroll_record.employee.employee_full_name(),
                                    'updated_fields': updated_fields
                                })
                                
                                #payroll_runs_to_recalculate.add(updated_record.payroll_run.id)
                                results['successful'] += 1
                                
                                # Log the update action
                                self.log_action(
                                    request=request,
                                    action='UPDATE',
                                    model_name='PayrollRecord',
                                    record_id=str(payroll_record_id),
                                    changes={
                                        'employee_id': payroll_record.employee.employee_id,
                                        'updated_fields': updated_fields,
                                        'source': 'excel_bulk_update'
                                    }
                                )
                                
                            except Exception as e:
                                results['errors'].append(f"Row {index + 2}: Error updating record: {str(e)}")
                                results['failed'] += 1
                        
                    except Exception as e:
                        results['errors'].append(f"Row {index + 2}: Unexpected error: {str(e)}")
                        results['failed'] += 1
            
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
                    'updated_records_count': len(results['updated_records'])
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
        
    def _recalculate_payroll_run_totals(self, payroll_run):

        records = payroll_run.payroll_records.all()
        
        payroll_run.total_employees = records.count()
        payroll_run.total_gross_pay = Decimal(sum(record.gross_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_deductions = Decimal(sum(record.total_deductions for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        payroll_run.total_net_pay = Decimal(sum(record.net_salary for record in records)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        # Validate payroll run totals
        calculated_net_total = payroll_run.total_gross_pay - payroll_run.total_deductions
        if abs(calculated_net_total - payroll_run.total_net_pay) > Decimal('0.50'):  # Allow small rounding differences
            print(f"WARNING: Payroll run total mismatch - "
                f"Gross ({payroll_run.total_gross_pay}) - Deductions ({payroll_run.total_deductions}) = {calculated_net_total} "
                f"but Total Net Pay is {payroll_run.total_net_pay}")
        
        payroll_run.save()
        
        print(f"Payroll run totals recalculated: {payroll_run.total_employees} employees, "
            f"Gross: {payroll_run.total_gross_pay}, Net: {payroll_run.total_net_pay}")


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
            
            payroll_settings = PayrollSettings.objects.filter(company=company).first()
            export_settings = {
                'include_overtime': payroll_run.include_overtime,
                'include_bonuses': payroll_run.include_bonuses,
                'include_loans': payroll_run.include_loans,
                'include_advances': payroll_run.include_advances,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled
            }
            
            export_data = []
            pdf_export_data = []
            excel_export_data = []
            s_n=1
            for record in payroll_records:
                # Calculate additional fields
                total_days_in_month = record.total_days_in_the_month or 0
                total_working_days = record.total_working_days or 0
                days_worked = record.days_worked or 0
                days_present = record.days_present
                days_late = record.days_late
                days_half_day = record.days_half_day
                days_absent = record.days_absent or 0
                days_on_leave = record.days_on_leave or 0
                
                employee_obj = record.employee
                payment_method = PaymentMethod.objects.filter(employee=employee_obj).first()

                employee_joining_date = employee_obj.employee_joining_date
                
                leave_categories = {}
                all_leave_categories = CompanyLeavePolicy.objects.filter(company=company)
                for _ in all_leave_categories:
                    if _.leave_type not in leave_categories:
                        leave_categories[_.leave_type] = 0
                employee_leaves = LeaveRequest.objects.select_related('leave_policy').filter(employee=employee_obj,leave_start_date__gte=record.payroll_run.pay_period.start_date,leave_end_date__lte=record.payroll_run.pay_period.end_date,
                                                              status='Approved')
                for _ in employee_leaves:
                    leave_categories[_.leave_policy.leave_type] += _.leave_days

                deduction_categories = {}
                deduction_total = Decimal('0.00')
                for _,k in record.regular_deductions.items():
                    deduction_categories[_] = Decimal(k)
                    deduction_total += Decimal(k)

                try:
                    if payment_method:
                        if payment_method.method_type == 'BANK':
                            bank_info = record.employee.employeebankinformation
                            bank_name = payment_method.credentials.get('bank_name') or bank_info.bank_name or "Not Available"
                            account_number = payment_method.credentials.get('account_number') or bank_info.account_number or "Not Available"
                            payment_method_type = 'BANK'
                        else:
                            bank_name = 'Cash'
                            account_number = '-'
                            payment_method_type = 'CASH'
                    else:
                        bank_info = record.employee.employeebankinformation
                        bank_name = bank_info.bank_name or "Not Available"
                        account_number = bank_info.account_number or "Not Available"
                        payment_method_type = 'BANK'
                except:
                    bank_name = "Cash"
                    account_number = "-"
                    payment_method_type = 'CASH'

                row_data = OrderedDict()
                row_data_pdf = {}
                row_data_excel = {}
                row_data.update({
                    'Employee ID': record.employee.employee_id,
                    'Employee Name': record.employee.employee_full_name(),
                    'Company': record.employee.employee_company.name if record.employee.employee_company else '',
                    'Location': record.employee.employee_working_location.name if record.employee.employee_working_location else '',
                    'Department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'Designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'Pay Period': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                    'Payroll Run': record.payroll_run.run_name,
                    'Base Salary': float(record.base_salary or 0)
                })
                row_data.update(record.allowances)
                if export_settings['include_overtime']:
                    row_data.update(record.overtime)
                if export_settings['include_bonuses']:
                    row_data.update(record.bonuses)
                row_data.update(record.remaining_amount_after_company_tax_policy)
                row_data.update({'Total Allowances': float(record.total_allowances or 0)})
                row_data.update({'Gross Salary': float(record.gross_salary or 0)})
                row_data.update(record.regular_deductions)
                if export_settings['tax_calculation_enabled']:
                    row_data.update(record.tax_deductions)
                if export_settings['include_loans']:
                    row_data.update(record.loan_deductions)
                if export_settings['include_advances']:
                    row_data.update(record.advance_deductions)
                row_data.update(record.outstanding_deductions)
                row_data.update(record.attendance_deductions)
                row_data.update({'Total Deductions': float(record.total_deductions or 0) })
                row_data.update({
                    'Net Salary': max(0,float(record.net_salary or 0)),
                    'Total Days in Month': total_days_in_month,
                    'Total Working Days': total_working_days,
                    'Weekly Holidays': record.weekly_holidays,
                    'Special Holidays': record.special_holidays,
                    'Days Worked': days_worked,
                    'Days Present':days_present,
                    'Days Late':days_late,
                    'Days Half Day':days_half_day,
                    'Days Absent': days_absent,
                    'Days on Leave': days_on_leave,
                    'Is Paid': 'Yes' if record.is_paid else 'No',
                    'Payment Date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else '',
                    'Created At': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                    'Payment Method': payment_method_type,
                    'Bank Name': bank_name,
                    'Account Number': account_number
                })
                if export_settings['include_overtime']:
                    row_data.update({'Overtime Hours': float(record.overtime_hours or 0)})
                if export_settings['include_overtime']:
                    row_data.update({'Overtime Amount Dictionary': record.overtime or {}})
                if export_settings['tax_calculation_enabled']:
                    row_data.update({'Tax Deduction Dictionary': record.tax_deductions or {}})

                row_data_pdf = {
                    'S/N':s_n,
                    'EMP.ID':record.employee.employee_id,
                    'Location':record.employee.employee_working_location.name if record.employee.employee_working_location else '',
                    'Name':record.employee.employee_full_name(),
                    'Designation':record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'J.Date': employee_joining_date,
                    'Gross Salary':record.base_salary,
                    'Work Days':record.total_working_days,
                    'Absent Days':record.days_absent,
                    'Holidays': record.weekly_holidays + record.special_holidays,
                    'Late Days':record.days_late,
                    'Leave Types':leave_categories,
                }
                row_data_pdf.update(record.allowances)

                if export_settings['include_bonuses']:
                    row_data_pdf.update(record.bonuses)
                if export_settings['include_bonuses']:
                    row_data_pdf.update(record.bonuses)
                row_data_pdf['Benefits'] = record.total_allowances
                row_data_pdf['Gross Pay'] = record.gross_salary

                row_data_pdf['Absent'] = record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first().amount if record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first() else 0
                row_data_pdf['Late'] = record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first().amount if record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first() else 0
                row_data_pdf['Total Income'] = max(0,record.gross_salary - (PayrollRunViewSet.generate_total(record.attendance_deductions) if PayrollRunViewSet.generate_total(record.attendance_deductions) > 0 else 0))
                row_data_pdf['Adv'] = PayrollRunViewSet.generate_total(record.advance_deductions) if PayrollRunViewSet.generate_total(record.advance_deductions) > 0 else 0
                row_data_pdf['Loan']=PayrollRunViewSet.generate_total(record.loan_deductions) if PayrollRunViewSet.generate_total(record.loan_deductions) >0 else 0
                row_data_pdf['AIT'] = PayrollRunViewSet.generate_total(record.tax_deductions) if PayrollRunViewSet.generate_total(record.tax_deductions) >0 else 0
                row_data_pdf.update(deduction_categories)
                row_data_pdf['Adjust'] = PayrollRunViewSet.generate_total(record.outstanding_deductions) if PayrollRunViewSet.generate_total(record.outstanding_deductions) >0 else 0
                row_data_pdf['Total Deductions'] =  row_data_pdf['Adv'] + row_data_pdf['Loan'] + deduction_total + row_data_pdf['Adjust'] + row_data_pdf['AIT']
                row_data_pdf['Net Wages'] = max(0,((record.gross_salary) - record.total_deductions))
                row_data_pdf['Outstanding'] = record.outstanding_deductions_for_current_month
                row_data_pdf['Remarks'] = record.remarks if record.remarks else ''
                row_data_pdf['PayRoll Record ID (!Do Not Delete This Column!)'] = record.pk

                row_data_excel = row_data_pdf

                s_n += 1
                pdf_export_data.append(row_data_pdf)
                excel_export_data.append(row_data_excel)
                export_data.append(row_data)
            
            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename_base = f"Payroll_{payroll_run.run_name.replace(' ', '_')}_export_{timestamp}"
            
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
            
            if export_format == 'excel':
                return PayrollRunViewSet._export_excel(excel_export_data,export_data, filename_base,edit=True)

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
    @staticmethod 
    def update_payroll_record_calculation(record_data):
        from service_payroll.utils.utils_workhours import get_employee_salary_for_the_month
        try:
            with transaction.atomic():
                pk = record_data.get('id')
                if not pk:
                    raise serializers.ValidationError(f"Missing 'id' in record: {record_data}")
                    
                payroll_record = get_object_or_404(PayrollRecord, pk=pk)
                base_salary = payroll_record.base_salary

                if payroll_record.payroll_run.status not in ['DRAFT','CALCULATED','FINALIZED']:
                    return Response({"error": "You cannot update payroll records as already approved"}, status=status.HTTP_400_BAD_REQUEST)
                
                # Get payroll run and employee
                payroll_run = payroll_record.payroll_run
                employee = payroll_record.employee
                payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()

                # Delete existing line items and outstanding deductions for this record
                PayrollLineItem.objects.filter(payroll_record=payroll_record).delete()
                OutstandingDeductions.objects.filter(payroll_record=payroll_record).delete()

                # Restore previously paid outstanding amounts
                previously_paid_outstanding = OutstandingDeductions.objects.filter(
                    employee=employee, 
                    total_outstanding__gte=0
                ).exclude(payroll_run=payroll_run)

                for outstanding_record in previously_paid_outstanding:
                    updated_payment_history = []
                    amount_to_restore = Decimal('0.00')
                    
                    for payment in outstanding_record.payment_history:
                        if payment.get('payroll_run_id') == payroll_run.pk:
                            # Restore the amount that was paid in this payroll run
                            amount_paid = Decimal(str(payment.get('amount_paid', 0)))
                            amount_to_restore += amount_paid
                            
                            # Restore outstanding amounts for each item
                            for key, value in payment.items():
                                if key not in ['payroll_run_id', 'amount_paid', 'remaining_amount']:
                                    # Extract the outstanding key and restore amount
                                    if 'old amount:' in str(value) and 'new amount:' in str(value):
                                        old_amount = float(str(value).split('old amount: ')[1].split(',')[0])
                                        outstanding_record.outstanding[key] = old_amount 
                        else:
                            # Keep payment history for other payroll runs
                            updated_payment_history.append(payment)
                    
                    if amount_to_restore > 0:
                        outstanding_record.total_outstanding = Decimal(float(outstanding_record.total_outstanding) + float(amount_to_restore))
                        outstanding_record.payment_history = updated_payment_history
                        outstanding_record.save()

                # Extract working data from input
                working_data = {
                    'total_days_in_the_month': payroll_record.total_days_in_the_month,
                    'total_working_days': payroll_record.total_working_days,
                    'weekly_holidays': payroll_record.weekly_holidays,
                    'special_holidays': payroll_record.special_holidays,
                    'days_worked': payroll_record.days_worked,
                    'days_present': record_data.get('days_present', 0),
                    'days_absent': record_data.get('days_absent', 0),
                    'days_on_leave': record_data.get('days_on_leave', 0),
                    'days_late': record_data.get('days_late', 0),
                    'days_half_day': record_data.get('days_half_day', 0),
                }
                
                # Validate working days
                if (working_data['days_present'] + working_data['days_late'] + 
                    working_data['days_half_day']) > working_data['total_working_days']:
                    raise serializers.ValidationError(
                        "Sum of all present, late and half days cannot exceed total working days."
                    )

                # ============================================================================
                # STEP 1: RECALCULATE ORIGINAL DEDUCTION AMOUNTS FROM FRESH DATA
                # ============================================================================
                
                # Get fiscal year details
                fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(
                    payroll_run.company, base_salary, employee, payroll_run.pay_period)
                annual_salary = fiscal_year_details['fiscal_year_amount']
                fiscal_start_year = fiscal_year_details['fiscal_year_start']
                fiscal_end_year = fiscal_year_details['fiscal_year_end']
                months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']

                # Calculate original deductions (what should be deducted)
                original_deduction_data = PayrollUtils._calculate_deductions(
                    employee=employee, annual_salary=annual_salary, monthly_salary=base_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False)

                original_loan_data = PayrollUtils._calculate_loan_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if payroll_run.include_loans else {
                    'loan_deductions': Decimal('0.00'),
                    'line_items': []
                }

                original_advance_data = PayrollUtils._calculate_advance_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if payroll_run.include_advances else {
                    'advance_deductions': Decimal('0.00'),
                    'line_items': []
                }

                # Calculate attendance deductions
                absent_and_late_data = get_employee_salary_for_the_month(
                    employee, working_data, payroll_settings.allow_late_penalty, payroll_record.payroll_run
                )
                monthly_salary_line_items = absent_and_late_data['line_items']['line_items']

                # CAPTURE ORIGINAL DEDUCTION AMOUNTS
                original_regular_deduction_dict = {}
                for item in original_deduction_data['line_items']:
                    if item['description'] not in original_regular_deduction_dict:
                        original_regular_deduction_dict[item['description']] = float(0)
                    original_regular_deduction_dict[item['description']] += float(item['amount'])

                original_loan_dict = {}
                for item in original_loan_data['line_items']:
                    if item['description'] not in original_loan_dict:
                        original_loan_dict[item['description']] = float(0)
                    original_loan_dict[item['description']] += float(item['amount'])

                original_advance_dict = {}
                for item in original_advance_data['line_items']:
                    if 'Advance Recovery' not in original_advance_dict:
                        original_advance_dict['Advance Recovery'] = float(0)
                    original_advance_dict['Advance Recovery'] += float(item['amount'])

                original_attendance_dict = {}
                for item in monthly_salary_line_items:
                    if item['description'] == 'Attendance Deduction':
                        if 'Attendance Deduction' not in original_attendance_dict:
                            original_attendance_dict['Attendance Deduction'] = float(0)
                        original_attendance_dict['Attendance Deduction'] += float(item['amount'])

                print("ORIGINAL DEDUCTION AMOUNTS:")
                print(f"Regular: {original_regular_deduction_dict}")
                print(f"Loans: {original_loan_dict}")
                print(f"Advances: {original_advance_dict}")
                print(f"Attendance: {original_attendance_dict}")

                # ============================================================================
                # STEP 2: GET USER-MODIFIED AMOUNTS FROM REQUEST DATA
                # ============================================================================

                # Extract user-modified amounts
                allowances_dict = record_data.get('allowances', {})
                overtime_dict = record_data.get('overtime', {}) if payroll_run.include_overtime else {}
                bonuses_dict = record_data.get('bonuses', {}) if payroll_run.include_bonuses else {}
                
                # User-modified deduction amounts (these are the DESIRED amounts, not necessarily payable)
                user_regular_deductions = record_data.get('regular_deductions', {})
                user_loan_deductions = record_data.get('loan_deductions', {}) if payroll_run.include_loans else {}
                user_advance_deductions = record_data.get('advance_deductions', {}) if payroll_run.include_advances else {}
                user_outstanding_deduction_for_current_month = record_data.get('outstanding_deductions_for_current_month',{})
                
                tax_deductions_dict = record_data.get('tax_deductions', {}) if payroll_settings.tax_calculation_enabled else {}
                remaining_tax_dict = record_data.get('remaining_amount_after_company_tax_policy', {}) if payroll_settings.tax_calculation_enabled else {}
                overtime_hours = Decimal(str(record_data.get('overtime_hours', '0.00')))

                leave = record_data.get('leave', {})

                # ============================================================================
                # STEP 3: CALCULATE LEAVE CHANGES MADE. ONLY UPDATING LEAVE BALANCE
                # ============================================================================
                from service_leave_management.models import CompanyLeavePolicy,LeaveRequest

                leave_categories = {}
                all_leave_categories = CompanyLeavePolicy.objects.filter(company=payroll_record.payroll_run.company)
                for _ in all_leave_categories:
                    if _.leave_type not in leave_categories:
                        leave_categories[_.leave_type] = 0
                employee_leaves = LeaveRequest.objects.select_related('leave_policy').filter(employee=employee,leave_start_date__gte=payroll_run.pay_period.start_date,leave_end_date__lte=payroll_run.pay_period.end_date,
                                                              status='Approved')
                for _ in employee_leaves:
                    leave_categories[_.leave_policy.leave_type] += _.leave_days

                employee_leave_balance = EmployeeLeaveBalance.objects.select_related('leave_policy').filter(employee=employee,year=payroll_run.pay_period.start_date.year)
                for _ in employee_leave_balance:
                    leave_policy = _.leave_policy

                    modified_leave_days_used = int(leave[f'{leave_policy}'])
                    system_leave_days_used = int(leave_categories[leave_policy])

                    if modified_leave_days_used != system_leave_days_used:
                        _.total_used_days -= system_leave_days_used
                        _.total_used_days += modified_leave_days_used
                        _.leave_balance += system_leave_days_used
                        _.leave_balance -= modified_leave_days_used
                        _.save()

                # ============================================================================
                # STEP 4: CALCULATE ALLOWANCES AND GROSS SALARY
                # ============================================================================

                monthly_salary = Decimal(base_salary)
                total_allowances = Decimal('0.00')
                
                # Calculate total allowances
                for amount in allowances_dict.values():
                    total_allowances += Decimal(str(amount))
                
                for amount in overtime_dict.values():
                    total_allowances += Decimal(str(amount))
                    
                for amount in bonuses_dict.values():
                    total_allowances += Decimal(str(amount))

                # Tax components
                monthly_tax = Decimal(str(tax_deductions_dict.get('Monthly Tax', 0)))
                remaining_tax = Decimal(str(remaining_tax_dict.get('Remaining Tax After Company Policy', 0)))
                
                total_allowances += remaining_tax
                monthly_gross_salary = monthly_salary + total_allowances

                print(f"Monthly Gross Salary: {monthly_gross_salary}")

                # ============================================================================
                # STEP 5: APPLY DEDUCTION LOGIC WITH NET SALARY LIMITATIONS
                # ============================================================================

                # Start with gross minus tax
                net_salary = max(0, monthly_gross_salary - monthly_tax)
                total_deductions = monthly_tax
                carry_forward = False
                total_outstanding = Decimal('0.00')
                outstanding_dict = {}

                print(f"Net salary after tax: {net_salary}")

                # Convert user deduction amounts to line items format for processing
                def convert_dict_to_line_items(deduction_dict, line_item_type_prefix):
                    line_items = []
                    for desc, amount in deduction_dict.items():
                        if Decimal(str(amount)) > 0:
                            line_items.append({
                                'description': desc,
                                'amount': Decimal(str(amount)),
                                'line_item_type': f'{line_item_type_prefix}-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                'created_at':timezone.now()
                            })
                    return line_items

                # Process regular deductions
                deduction_line_items = convert_dict_to_line_items(user_regular_deductions, 'MONTHLY-DEDUCTION')
                items_to_remove = []
                for item in deduction_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)
                
                deduction_line_items = [i for i in deduction_line_items if i not in items_to_remove]

                # Process loan deductions
                loan_line_items = convert_dict_to_line_items(user_loan_deductions, 'MONTHLY-LOAN')
                items_to_remove = []
                for item in loan_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                loan_line_items = [i for i in loan_line_items if i not in items_to_remove]

                # Process advance deductions
                advance_line_items = convert_dict_to_line_items(user_advance_deductions, 'MONTHLY-ADVANCE')
                items_to_remove = []
                for item in advance_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            amount_paid = net_salary
                            item['amount'] = amount_paid
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary -= item['amount']
                            total_deductions += item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)

                advance_line_items = [i for i in advance_line_items if i not in items_to_remove]

                # Process attendance deductions
                attendance_line_items = monthly_salary_line_items
                items_to_remove = []
                for item in attendance_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if item['description'] == 'Attendance Deduction':
                            if net_salary - item['amount'] < Decimal('0.00'):
                                actual_amount = item['amount']
                                amount_paid = net_salary
                                item['amount'] = amount_paid
                                item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                                item['formula'] = None
                                carry_forward = True
                                total_deductions += amount_paid
                                net_salary -= amount_paid
                                
                                outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                                total_outstanding += Decimal(actual_amount - amount_paid)
                            else:
                                net_salary -= item['amount']
                                total_deductions += item['amount']
                    else:
                        if item['description'] == 'Attendance Deduction':
                            outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                            total_outstanding += item['amount']
                            items_to_remove.append(item)

                attendance_line_items = [i for i in attendance_line_items if i not in items_to_remove]

                # ============================================================================
                # STEP 6: BUILD PAID DEDUCTION DICTIONARIES
                # ============================================================================

                # Build actually paid deduction dictionaries
                paid_regular_deduction_dict = {}
                for item in deduction_line_items:
                    if item['description'] not in paid_regular_deduction_dict:
                        paid_regular_deduction_dict[item['description']] = float(0)
                    paid_regular_deduction_dict[item['description']] += float(item['amount'])

                paid_loan_dict = {}
                for item in loan_line_items:
                    if item['description'] not in paid_loan_dict:
                        paid_loan_dict[item['description']] = float(0)
                    paid_loan_dict[item['description']] += float(item['amount'])

                paid_advance_dict = {}
                for item in advance_line_items:
                    if 'Advance Recovery' not in paid_advance_dict:
                        paid_advance_dict['Advance Recovery'] = float(0)
                    paid_advance_dict['Advance Recovery'] += float(item['amount'])

                paid_attendance_dict = {}
                for item in attendance_line_items:
                    if item['description'] == 'Attendance Deduction':
                        if 'Attendance Deduction' not in paid_attendance_dict:
                            paid_attendance_dict['Attendance Deduction'] = float(0)
                        paid_attendance_dict['Attendance Deduction'] += float(item['amount'])

                # ============================================================================
                # STEP 7: HANDLE PREVIOUSLY OUTSTANDING DEDUCTIONS
                # ============================================================================

                line_items = []
                previously_outstanding_deductions = OutstandingDeductions.objects.filter(employee=employee, total_outstanding__gt=0)
                if previously_outstanding_deductions and net_salary > Decimal('0.00'):
                    flag = False
                    for outstanding_record in previously_outstanding_deductions:
                        outstanding_d = outstanding_record.outstanding
                        if not flag:
                            for key, value in outstanding_d.items():
                                if not flag and value > float(0):
                                    if net_salary - Decimal(value) < 0:
                                        flag = True
                                        amount_paid = net_salary
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary = max(0, net_salary - amount_paid)
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(value - float(amount_paid))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                                    else:
                                        amount_paid = Decimal(value)
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary -= amount_paid
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(float(value - float(amount_paid)))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                        outstanding_record.save()

                outstanding_deduction_dict = {}
                for item in line_items:
                    if item['description'] not in outstanding_deduction_dict:
                        outstanding_deduction_dict[f"Paid {item['description']}"] = float(0)
                    outstanding_deduction_dict[f"Paid {item['description']}"] += float(item['amount'])

                # ============================================================================
                # STEP 8: VALIDATE CALCULATION AND UPDATE RECORD
                # ============================================================================

                print(f"Final calculation check:")
                print(f"Monthly Gross Salary: {monthly_gross_salary}")
                print(f"Total Deductions: {total_deductions}")
                print(f"Net Salary: {net_salary}")
                print(f"Calculation: {monthly_gross_salary} - {total_deductions} = {monthly_gross_salary - total_deductions}")

                # Verify the equation holds
                calculated_net = monthly_gross_salary - total_deductions
                if abs(calculated_net - net_salary) > Decimal('0.01'):  # Allow for minor rounding differences
                    raise serializers.ValidationError(
                        f'Calculation error for employee {employee.employee_id}: '
                        f'Gross ({monthly_gross_salary}) - Deductions ({total_deductions}) = {calculated_net} '
                        f'but Net Salary is {net_salary}'
                    )

                # Convert allowance and other dictionaries for line items
                allowance_data = {'line_items': []}
                for desc, amount in allowances_dict.items():
                    if Decimal(str(amount)) > 0:
                        allowance_data['line_items'].append({
                            'description': desc,
                            'amount': Decimal(str(amount)),
                            'line_item_type': f'MONTHLY-ALLOWANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'created_at':timezone.now()
                        })

                overtime_data = {'line_items': [], 'overtime_hours': overtime_hours}
                for desc, amount in overtime_dict.items():
                    if Decimal(str(amount)) > 0:
                        overtime_data['line_items'].append({
                            'description': desc,
                            'amount': Decimal(str(amount)),
                            'line_item_type': f'MONTHLY-OVERTIME-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'created_at':timezone.now()
                        })

                bonus_data = {'line_items': []}
                for desc, amount in bonuses_dict.items():
                    if Decimal(str(amount)) > 0:
                        bonus_data['line_items'].append({
                            'description': desc,
                            'amount': Decimal(str(amount)),
                            'line_item_type': f'MONTHLY-BONUS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'created_at':timezone.now()
                        })


                if payroll_settings.tax_calculation_enabled:
                    # Delete existing tax details for this employee/payroll_run
                    TaxDetails.objects.filter(
                        payroll_run=payroll_run,
                        employee=employee
                    ).delete()

                    override_rebate=False
                    if payroll_run.apply_rebate_for_employees.filter(employee_id=employee).exists():
                        override_rebate=True
                    
                    # Recalculate full tax breakdown
                    tax_data = PayrollUtils._calculate_tax(
                        annual_salary=annual_salary, 
                        company=payroll_run.company, 
                        employee=employee,
                        monthly_salary=monthly_salary, 
                        payroll_run=payroll_run, 
                        taxable=True, 
                        fiscal_start_year=fiscal_start_year, 
                        fiscal_end_year=fiscal_end_year, 
                        months_in_fiscal_year=months_in_fiscal_year, 
                        annual=True,
                        override_rebate=override_rebate
                    )

                    original_tax_dict = {}
                    original_tax_dict['Monthly Tax'] = float(tax_data['monthly_tax'])
                    
                    # Override with user-specified amounts if provided
                    if tax_deductions_dict:
                        monthly_tax = Decimal(str(tax_deductions_dict.get('Monthly Tax')))
                        remaining_tax = Decimal(str(remaining_tax_dict.get('Remaining Tax After Company Policy', tax_data['monthly_remaining_tax'])))
                        
                        # Update the final tax line items with user amounts
                        for item in tax_data['line_items']:
                            if item['line_item_type'].startswith('MONTHLY-TAX-'):
                                item['amount'] = monthly_tax
                                item['explanation'] += ' (User Modified)'
                            elif item['line_item_type'].startswith('MONTHLY-REMAINING-TAX-'):
                                item['amount'] = remaining_tax  
                                item['explanation'] += ' (User Modified)'
                    else:
                        monthly_tax = tax_data['monthly_tax']
                        remaining_tax = tax_data['monthly_remaining_tax']

                    # Create new tax details record
                    temp_line_items = copy.deepcopy(tax_data['line_items'])
                    for item in temp_line_items:
                        item['amount'] = str(item['amount'])
                        item['created_at'] = str(item['created_at'])
                        if 'allowance_type' in item:
                            item['allowance_type'] = str(item['allowance_type'].allowance_name)
                        if 'deduction_type' in item:
                            item['deduction_type'] = str(item['deduction_type'].deduction_name)
                        if 'overtime_record' in item:
                            item['overtime_record'] = str(item['overtime_record'].overtime_type.overtime_name)
                        if 'bonus_record' in item and item['bonus_record']:
                            item['bonus_record'] = str(item['bonus_record'].bonus_type.bonus_name)
                        if 'loan' in item:
                            item['loan'] = str(item['loan'].loan_type.loan_name)
                        if 'advance' in item:
                            item['advance'] = str(f"Recovered advance for Advance Amount Taken: {item['advance'].advance_amount}")
                    TaxDetails.objects.create(
                        payroll_run=payroll_run,
                        employee=employee,
                        tax_details=temp_line_items
                    )
                else:
                    tax_data = {'monthly_tax': Decimal('0.00'), 'monthly_remaining_tax': Decimal('0.00'), 'line_items': []}

                # Update payroll record with both original and paid amounts
                payroll_record.allowances = allowances_dict
                if payroll_run.include_overtime:
                    payroll_record.overtime = overtime_dict
                if payroll_run.include_bonuses:
                    payroll_record.bonuses = bonuses_dict
                if payroll_settings.tax_calculation_enabled:
                    payroll_record.remaining_amount_after_company_tax_policy = remaining_tax_dict
                    payroll_record.tax_deductions = tax_deductions_dict
                
                payroll_record.total_allowances = Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                payroll_record.gross_salary = max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                
                # PAID amounts (what was actually deducted)
                payroll_record.regular_deductions = paid_regular_deduction_dict
                if payroll_run.include_loans:
                    payroll_record.loan_deductions = paid_loan_dict
                if payroll_run.include_advances:
                    payroll_record.advance_deductions = paid_advance_dict
                payroll_record.outstanding_deductions = outstanding_deduction_dict
                payroll_record.attendance_deductions = paid_attendance_dict
                
                # ORIGINAL amounts (what should have been deducted) - Add these fields to your model if not present
                payroll_record.original_regular_deductions = original_regular_deduction_dict
                payroll_record.original_loan_deductions = original_loan_dict
                payroll_record.original_advance_deductions = original_advance_dict
                payroll_record.original_attendance_deductions = original_attendance_dict
                payroll_record.original_tax_deductions = original_tax_dict
                payroll_record.original_outstanding_deductions_for_current_month = outstanding_dict
                
                #overriding with user_outstanding deductions for current month
                if user_outstanding_deduction_for_current_month:
                    total_outstanding = Decimal('0.00')
                    for _,v in user_outstanding_deduction_for_current_month.items():
                        total_outstanding += Decimal(v)
                        user_outstanding_deduction_for_current_month[_] = float(v)
                    outstanding_dict = user_outstanding_deduction_for_current_month

                    payroll_record.outstanding_deductions_for_current_month = outstanding_dict

                payroll_record.total_deductions = Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                payroll_record.net_salary = max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                
                # Working data
                payroll_record.total_days_in_the_month = working_data['total_days_in_the_month']
                payroll_record.total_working_days = working_data['total_working_days']
                payroll_record.days_worked = working_data['days_worked']
                payroll_record.days_absent = working_data['days_absent']
                payroll_record.days_on_leave = working_data['days_on_leave']
                payroll_record.days_present = working_data['days_present']
                payroll_record.days_late = working_data['days_late']
                payroll_record.days_half_day = working_data['days_half_day']
                payroll_record.overtime_hours = overtime_hours

                payroll_record.save(skip_recalculate=True)

        
                # Create new outstanding deductions record if needed
                if total_outstanding > Decimal('0.00'):
                    OutstandingDeductions.objects.create(
                        employee=employee,
                        payroll_run=payroll_run,
                        payroll_record=payroll_record,
                        total_outstanding=total_outstanding,
                        outstanding=outstanding_dict
                    )
                
                # Create all line items
                all_line_items = (attendance_line_items + allowance_data['line_items'] + overtime_data['line_items'] + 
                                bonus_data['line_items'] + deduction_line_items + 
                                tax_data['line_items'] + loan_line_items + 
                                advance_line_items + line_items)

                PayrollLineItem.objects.bulk_create([
                    PayrollLineItem(
                        payroll_record=payroll_record,
                        **{k: v for k, v in item_data.items() if k not in ['calculation_type', 'overtime_paid']}
                    )
                    for item_data in all_line_items
                ])

                print(f"UPDATED PAYROLL RECORD FOR {employee.employee_id}")
                print(f"Original Regular Deductions: {sum(original_regular_deduction_dict.values())}")
                print(f"Paid Regular Deductions: {sum(paid_regular_deduction_dict.values())}")
                print(f"Total Outstanding: {total_outstanding}")
                print(f"Final Net Salary: {payroll_record.net_salary}")

                return payroll_record

        except Exception as e:
            raise serializers.ValidationError(f"Error occurred when updating payroll record for employee - {record_data.get('employee_id_display', 'Unknown')} - {record_data.get('employee_name', 'Unknown')}: {str(e)}")
        