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
from manage_permissions.manage_permission_decorators import require_permission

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

    @require_permission(['payroll-record-management','payroll-run-management'],['view'])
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

    @require_permission(['payroll-record-management'],['view'])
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

    @require_permission(['payroll-run-management'],['update'])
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
        
    @require_permission(['payroll-run-management'],['update'])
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
            
            # Validate required columns exist - FIXED column name to match export
            if 'Payroll Record ID (!Do Not Delete This Column!)' not in df.columns:
                return Response({"error": "Payroll Record ID column is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Remove empty rows - FIXED column name to match export
            df = df.dropna(subset=['Payroll Record ID (!Do Not Delete This Column!)'])
            
            # Define columns to ignore during update (read-only columns) - UPDATED to match export
            ignored_columns = {
                'Payroll Record ID (!Do Not Delete This Column!)',  # Fixed capitalization
                'S/N',
                'Employee ID',
                'Name', 
                'Designation',
                'Joining Date',
                'Gross Salary',
                'Total Days',
                'Holiday',
                'Total Benefits',
                'Overtime Hours',
                'Gross Pay',
                'Total Income',
                'Adjust',
                'Total Deductions',
                'Net Wages',
                'Total Leave',
                'Total Outstanding',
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
                    # Get all unique payroll runs from the Excel data - FIXED column name
                    payroll_run_ids = set()
                    for _, row in df.iterrows():
                        try:
                            record_id = str(row['Payroll Record ID (!Do Not Delete This Column!)']).strip()
                            temp_record = PayrollRecord.objects.get(id=record_id)
                            payroll_run_ids.add(temp_record.payroll_run.id)
                        except:
                            continue
                    
                    # Fetch sample records from these payroll runs to build category mapping
                    sample_records = PayrollRecord.objects.select_related('payroll_run','employee').filter(
                        payroll_run_id__in=payroll_run_ids
                    )
                    
                    first_record = sample_records.first()
                    if first_record:
                        all_leave_categories = CompanyLeavePolicy.objects.filter(company=first_record.employee.employee_company)
                        for _ in all_leave_categories:
                            if _.leave_type not in ignored_columns:
                                ignored_columns.add(_.leave_type)
                        ignored_columns.add('Total Leave')
                        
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
                        # FIXED column name to match export
                        payroll_record_id = str(row['Payroll Record ID (!Do Not Delete This Column!)']).strip()
                        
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
                            'outstanding_deductions_for_current_month':current_outstanding_deductions_for_current_month.copy(),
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
                            'remarks': payroll_record.remarks or '',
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
                                
                                # FIXED: Handle working days fields with correct column names from export
                                if column in ['Work Days', 'Late', 'Absent', 'Present', 'Half Day']:  # Updated to match export column names
                                    field_map = {
                                        'Work Days': 'total_working_days',
                                        'Late': 'days_late',      # Fixed to match export
                                        'Absent': 'days_absent',  # Fixed to match export
                                        'Present': 'days_present',  # Add mapping for Present
                                        'Half Day': 'days_half_day',  # Add mapping for Half Day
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
                                
                                # Handle Remarks field specifically
                                elif column == 'Remarks':
                                    old_value = record_data['remarks']
                                    new_value = str(new_value) if pd.notna(new_value) else ''
                                    if old_value != new_value:
                                        record_data['remarks'] = new_value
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

                                    # Check outstanding deductions for current month
                                    elif column in current_outstanding_deductions_for_current_month:
                                        old_value = current_outstanding_deductions_for_current_month[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['outstanding_deductions_for_current_month'][column] = new_value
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
                                    
                                    # Check attendance deductions
                                    elif column in current_attendance_deductions:
                                        old_value = current_attendance_deductions[column]
                                        try:
                                            new_value = float(new_value) if pd.notna(new_value) else 0.0
                                        except (ValueError, TypeError):
                                            results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                            continue
                                        if old_value != new_value:
                                            record_data['attendance_deductions'][column] = new_value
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
                                attendance_sum = record_data.get('days_present', 0) + record_data.get('days_late', 0) + record_data.get('days_half_day', 0)
                                total_working_days = record_data.get('total_working_days', 0)
                                if attendance_sum != total_working_days:
                                    results['errors'].append(
                                        f"Row {index + 2}: Attendance mismatch - sum of Present ({record_data.get('days_present', 0)}), Late ({record_data.get('days_late', 0)}) and Half-day ({record_data.get('days_half_day', 0)}) = {attendance_sum} does not match total working days ({total_working_days})"
                                    )
                                    results['failed'] += 1
                                    continue
                                
                                results['updated_records'].append({
                                    'payroll_record_id': payroll_record_id,
                                    'employee_id': payroll_record.employee.employee_id,
                                    'employee_name': payroll_record.employee.employee_full_name(),
                                    'updated_fields': updated_fields
                                })
                                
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


    @require_permission(['payroll-run-management'],['update'])
    @action(detail=False, methods=['get'])
    def export_template(self, request):
        """
        Export payroll data in CSV, Excel, or PDF format with hierarchical structure
        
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
            
            # Build query (same as before)
            query = Q()
            query &= Q(employee__employee_company__in=companies)
            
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
            
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

            if employee_id:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                    query &= Q(employee=employee)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"error": "Employee not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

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
            
            # Get company and payroll settings
            first_record = payroll_records.first()
            company = first_record.employee.employee_company
            payroll_settings = PayrollSettings.objects.filter(company=company).first()
            
            export_settings = {
                'include_overtime': payroll_run.include_overtime,
                'include_bonuses': payroll_run.include_bonuses,
                'include_loans': payroll_run.include_loans,
                'include_advances': payroll_run.include_advances,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else False
            }
            
            # Collect all dynamic column names
            all_leave_types = set()
            all_allowances = set()
            all_deductions = set()
            all_outstanding = set()
            all_attendance_deductions = set()
            
            for record in payroll_records:
                # Collect leave types
                all_leave_categories = CompanyLeavePolicy.objects.filter(company=company)
                for leave_policy in all_leave_categories:
                    all_leave_types.add(leave_policy.leave_type)
                
                # Collect allowances
                if record.allowances:
                    all_allowances.update(record.allowances.keys())
                if record.bonuses and export_settings['include_bonuses']:
                    all_allowances.update(record.bonuses.keys())
                if record.overtime and export_settings['include_overtime']:
                    all_allowances.update(record.overtime.keys())
                
                # Collect deductions
                if record.regular_deductions:
                    all_deductions.update(record.regular_deductions.keys())
                if record.tax_deductions and export_settings['tax_calculation_enabled']:
                    all_deductions.update(record.tax_deductions.keys())
                if record.loan_deductions and export_settings['include_loans']:
                    all_deductions.update(record.loan_deductions.keys())
                if record.advance_deductions and export_settings['include_advances']:
                    all_deductions.update(record.advance_deductions.keys())
                
                # Collect outstanding deductions
                if record.outstanding_deductions_for_current_month:
                    for key in record.outstanding_deductions_for_current_month.keys():
                        all_outstanding.add(f"Outstanding {key.replace('Outstanding ', '')}")
                
                # Collect attendance deductions
                if record.attendance_deductions:
                    all_attendance_deductions.update(record.attendance_deductions.keys())
            
            # Build hierarchical export data
            hierarchical_export_data = []
            s_n = 1
            
            for record in payroll_records:
                employee_obj = record.employee
                payment_method = PaymentMethod.objects.filter(employee=employee_obj).first()
                
                # Get leave data
                leave_data = {}
                for leave_type in all_leave_types:
                    leave_data[leave_type] = 0
                
                employee_leaves = LeaveRequest.objects.select_related('leave_policy').filter(
                    employee=employee_obj,
                    leave_start_date__gte=record.payroll_run.pay_period.start_date,
                    leave_end_date__lte=record.payroll_run.pay_period.end_date,
                    status='Approved'
                )
                
                total_leave = 0
                for leave_req in employee_leaves:
                    leave_data[leave_req.leave_policy.leave_type] += leave_req.leave_days
                    total_leave += leave_req.leave_days
                
                # Calculate paid outstanding totals for Adjust column
                paid_outstanding_total = 0
                if record.outstanding_deductions:
                    for key, value in record.outstanding_deductions.items():
                        if key.startswith('Paid Outstanding'):
                            paid_outstanding_total += float(value)
                
                # Calculate total outstanding for current month
                total_outstanding_current = 0
                if record.outstanding_deductions_for_current_month:
                    for value in record.outstanding_deductions_for_current_month.values():
                        total_outstanding_current += float(value)
                
                # Build row data with hierarchical structure
                row_data = OrderedDict()
                
                # General Information
                row_data['S/N'] = s_n
                row_data['Employee ID'] = record.employee.employee_id
                row_data['Name'] = record.employee.employee_full_name()
                row_data['Designation'] = record.employee.employee_designation.title if record.employee.employee_designation else ''
                row_data['Joining Date'] = employee_obj.employee_joining_date
                
                # Gross Salary
                row_data['Gross Salary'] = float(record.base_salary or 0)
                
                # Attendance
                row_data['Total Days'] = record.total_days_in_the_month or 0
                row_data['Work Days'] = record.total_working_days or 0
                row_data['Present'] = record.days_present or 0
                row_data['Half Day'] = record.days_half_day or 0
                row_data['Late'] = record.days_late or 0
                row_data['Absent'] = record.days_absent or 0
                row_data['Holiday'] = (record.weekly_holidays or 0) + (record.special_holidays or 0)
                if export_settings['include_overtime']:
                    row_data['Overtime Hours'] = float(record.overtime_hours or 0)
                
                # Leave (dynamic columns)
                for leave_type in sorted(all_leave_types):
                    row_data[leave_type] = leave_data.get(leave_type, 0)
                row_data['Total Leave'] = total_leave
                
                # Allowances and Benefits (dynamic columns)
                for allowance_name in sorted(all_allowances):
                    value = 0
                    if record.allowances and allowance_name in record.allowances:
                        value += float(record.allowances[allowance_name])
                    if record.bonuses and allowance_name in record.bonuses:
                        value += float(record.bonuses[allowance_name])
                    if record.overtime and allowance_name in record.overtime:
                        value += float(record.overtime[allowance_name])
                    row_data[allowance_name] = value
                
                row_data['Total Benefits'] = float(record.total_allowances or 0)
                
                # Gross Pay
                row_data['Gross Pay'] = float(record.gross_salary or 0)
                
                # Attendance Deductions
                for att_ded_name in sorted(all_attendance_deductions):
                    value = 0
                    if record.attendance_deductions and att_ded_name in record.attendance_deductions:
                        value = float(record.attendance_deductions[att_ded_name])
                    row_data[att_ded_name] = value
                
                # Total Income
                attendance_deduction_total = sum(float(v) for v in (record.attendance_deductions or {}).values())
                row_data['Total Income'] = max(0, float(record.gross_salary or 0) - attendance_deduction_total)
                
                # Other Deductions (dynamic columns)
                for deduction_name in sorted(all_deductions):
                    value = 0
                    if record.regular_deductions and deduction_name in record.regular_deductions:
                        value += float(record.regular_deductions[deduction_name])
                    if record.tax_deductions and deduction_name in record.tax_deductions:
                        value += float(record.tax_deductions[deduction_name])
                    if record.loan_deductions and deduction_name in record.loan_deductions:
                        value += float(record.loan_deductions[deduction_name])
                    if record.advance_deductions and deduction_name in record.advance_deductions:
                        value += float(record.advance_deductions[deduction_name])
                    row_data[deduction_name] = value
                
                # Add Paid Outstanding columns
                if record.outstanding_deductions:
                    for key, value in record.outstanding_deductions.items():
                        row_data[key] = float(value)
                
                # Adjust (sum of all Paid Outstanding)
                row_data['Adjust'] = paid_outstanding_total
                
                # Total Deductions
                row_data['Total Deductions'] = float(record.total_deductions or 0)
                
                # Net Wages
                row_data['Net Wages'] = max(0, float(record.net_salary or 0))
                
                # Outstanding This Month (dynamic columns)
                for outstanding_name in sorted(all_outstanding):
                    value = 0
                    if record.outstanding_deductions_for_current_month:
                        # Map the outstanding name to the actual key in the dictionary
                        for key, val in record.outstanding_deductions_for_current_month.items():
                            if outstanding_name in key or key in outstanding_name:
                                value = float(val)
                                break
                    row_data[outstanding_name] = value
                
                row_data['Total Outstanding'] = total_outstanding_current
                
                # Remarks
                row_data['Remarks'] = record.remarks if record.remarks else ''
                
                # Payroll Record ID
                row_data['Payroll Record ID (!Do Not Delete This Column!)'] = record.pk
                
                hierarchical_export_data.append(row_data)
                s_n += 1
            
            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename_base = f"Payroll_{payroll_run.run_name.replace(' ', '_')}_hierarchical_export_{timestamp}"
            
            # Log successful export
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export_success',
                changes={
                    'export_format': export_format,
                    'records_exported': len(hierarchical_export_data),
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
                return self._export_hierarchical_excel(hierarchical_export_data, filename_base)
            
            # For other formats, you can adapt the data as needed
            return Response({"message": "Export format not yet implemented for hierarchical structure"})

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

    def _export_hierarchical_excel(self, hierarchical_data, filename_base):
        """
        Export payroll data to Excel with single header row for bulk update compatibility
        """
        from django.http import HttpResponse
        import pandas as pd
        from io import BytesIO
        from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
        from openpyxl.utils import get_column_letter
        
        # Define non-editable columns for bulk update
        non_editable_columns = {
            'S/N', 'Employee ID', 'Name', 'Designation', 'Joining Date',
            'Gross Salary', 'Total Days', 'Holiday', 'Overtime Hours',
            'Total Benefits', 'Gross Pay', 'Total Income', 'Adjust',
            'Total Deductions', 'Net Wages', 'Total Leave', 'Total Outstanding'
        }
        
        # Add non-editable patterns
        non_editable_patterns = ['Paid Outstanding','Leave']
        
        if not hierarchical_data:
            return Response({"error": "No data to export"}, status=status.HTTP_400_BAD_REQUEST)
        
        sample_row = hierarchical_data[0]
        all_columns = list(sample_row.keys())
        
        # Build ordered column list based on logical grouping (same order as hierarchical but flat)
        ordered_columns = []
        
        # 1. General Information
        general_info_cols = ['S/N', 'Employee ID', 'Name', 'Designation', 'Joining Date']
        for col in general_info_cols:
            if col in all_columns:
                ordered_columns.append(col)
        
        # 2. Base Salary
        if 'Gross Salary' in all_columns:
            ordered_columns.append('Gross Salary')
        
        # 3. Attendance
        attendance_cols = ['Total Days', 'Work Days', 'Present', 'Half Day', 'Late', 'Absent', 'Holiday']
        if 'Overtime Hours' in all_columns:
            attendance_cols.append('Overtime Hours')
        for col in attendance_cols:
            if col in all_columns:
                ordered_columns.append(col)
        
        # 4. Leave (dynamic)
        leave_cols = []
        for col in all_columns:
            if (col.endswith('Leave') and col != 'Total Leave') or col in ['Annual Leave', 'Casual Leave', 'Sick Leave']:
                leave_cols.append(col)
        leave_cols = sorted(leave_cols)
        if 'Total Leave' in all_columns:
            leave_cols.append('Total Leave')
        ordered_columns.extend(leave_cols)
        
        # 5. Allowances and Benefits (dynamic)
        allowance_cols = []
        for col in all_columns:
            if col in ['Mobile Allowance', 'Non-Paid Overtime', 'Happy Bonus']:
                allowance_cols.append(col)
            elif any(keyword in col.lower() for keyword in ['allowance', 'bonus']) and \
                col not in ['Total Benefits', 'Overtime Hours'] and \
                col not in ordered_columns:
                allowance_cols.append(col)
            elif 'Overtime' in col and col not in ['Overtime Hours'] and col != 'Non-Paid Overtime' and col not in ordered_columns:
                allowance_cols.append(col)
        
        allowance_cols = sorted(allowance_cols)
        if 'Total Benefits' in all_columns:
            allowance_cols.append('Total Benefits')
        ordered_columns.extend(allowance_cols)
        
        # 6. Gross Pay
        if 'Gross Pay' in all_columns:
            ordered_columns.append('Gross Pay')
        
        # 7. Attendance Deductions
        attendance_ded_cols = []
        for col in all_columns:
            if col in ['Absent Deduction', 'Late Deduction']:
                attendance_ded_cols.append(col)
        ordered_columns.extend(sorted(attendance_ded_cols))
        
        # 8. Total Income
        if 'Total Income' in all_columns:
            ordered_columns.append('Total Income')
        
        # 9. Other Deductions (dynamic)
        other_deductions_cols = []
        for col in all_columns:
            if col in ['Monthly Tax', 'Personal Loan', 'Mess Fooding']:
                other_deductions_cols.append(col)
            elif col.startswith('Paid Outstanding'):
                other_deductions_cols.append(col)
            elif any(keyword in col.lower() for keyword in ['tax', 'loan', 'mess', 'deduction']) and \
                col not in attendance_ded_cols and col not in ['Total Deductions'] and col not in ordered_columns:
                other_deductions_cols.append(col)
        
        other_deductions_cols = sorted(other_deductions_cols)
        if 'Adjust' in all_columns:
            other_deductions_cols.append('Adjust')
        ordered_columns.extend(other_deductions_cols)
        
        # 10. Total Deductions
        if 'Total Deductions' in all_columns:
            ordered_columns.append('Total Deductions')
        
        # 11. Net Wages
        if 'Net Wages' in all_columns:
            ordered_columns.append('Net Wages')
        
        # 12. Outstanding This Month (dynamic)
        outstanding_cols = []
        for col in all_columns:
            if col.startswith('Outstanding') and col != 'Total Outstanding':
                outstanding_cols.append(col)
        outstanding_cols = sorted(outstanding_cols)
        if 'Total Outstanding' in all_columns:
            outstanding_cols.append('Total Outstanding')
        ordered_columns.extend(outstanding_cols)
        
        # 13. Additional Info
        if 'Remarks' in all_columns:
            ordered_columns.append('Remarks')
        if 'Payroll Record ID (!Do Not Delete This Column!)' in all_columns:
            ordered_columns.append('Payroll Record ID (!Do Not Delete This Column!)')
        
        # Reorder DataFrame columns
        df = pd.DataFrame(hierarchical_data)
        df = df.reindex(columns=ordered_columns)
        
        # Create Excel file with simple single header
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            # Write to worksheet with single header row
            worksheet_name = 'Payroll Data'
            df.to_excel(writer, sheet_name=worksheet_name, index=False)
            
            workbook = writer.book
            worksheet = writer.sheets[worksheet_name]
            
            # Create styles
            header_font = Font(bold=True, color='FFFFFF')
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            non_editable_fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')
            editable_fill = PatternFill(start_color='FFFFFF', end_color='FFFFFF', fill_type='solid')
            border = Border(left=Side(style='thin'), right=Side(style='thin'), 
                        top=Side(style='thin'), bottom=Side(style='thin'))
            center_align = Alignment(horizontal='center', vertical='center')
            
            # Style header row
            for col_num in range(1, len(ordered_columns) + 1):
                cell = worksheet.cell(row=1, column=col_num)
                cell.font = header_font
                cell.fill = header_fill
                cell.border = border
                cell.alignment = center_align
            
            # Style data cells and mark non-editable ones
            for row_num in range(2, len(hierarchical_data) + 2):
                for col_num in range(1, len(ordered_columns) + 1):
                    cell = worksheet.cell(row=row_num, column=col_num)
                    col_name = ordered_columns[col_num - 1]
                    
                    # Check if column is non-editable
                    is_non_editable = (col_name in non_editable_columns or 
                                    any(pattern in col_name for pattern in non_editable_patterns))
                    
                    if is_non_editable:
                        cell.fill = non_editable_fill
                    else:
                        cell.fill = editable_fill
                    
                    cell.border = border
            
            # Auto-adjust column widths
            for col_num in range(1, worksheet.max_column + 1):
                max_length = 0
                column_letter = get_column_letter(col_num)
                
                for row_num in range(1, worksheet.max_row + 1):
                    cell = worksheet.cell(row=row_num, column=col_num)
                    try:
                        if hasattr(cell, 'value') and cell.value is not None:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                    except:
                        pass
                
                adjusted_width = min(max(max_length + 2, 10), 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
            
            # Freeze first row and first 5 columns for easier navigation
            worksheet.freeze_panes = 'F2'
        
        output.seek(0)
        
        # Create HTTP response
        response = HttpResponse(
            output.read(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        return response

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
                    'total_working_days': record_data.get('total_working_days', 0),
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
                    if item['description'] not in original_attendance_dict:
                        original_attendance_dict[item['description']] = float(0)
                    original_attendance_dict[item['description']] += float(item['amount'])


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
                user_absent_late_deductions = record_data.get('attendance_deductions',{})
                
                tax_deductions_dict = record_data.get('tax_deductions', {}) if payroll_settings.tax_calculation_enabled else {}
                remaining_tax_dict = record_data.get('remaining_amount_after_company_tax_policy', {}) if payroll_settings.tax_calculation_enabled else {}
                overtime_hours = Decimal(str(record_data.get('overtime_hours', '0.00')))

                remarks = record_data.get('remarks','')

                # ============================================================================
                # STEP 3: CALCULATE ALLOWANCES AND GROSS SALARY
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
                # STEP 4: APPLY DEDUCTION LOGIC WITH NET SALARY LIMITATIONS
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
                attendance_line_items = monthly_salary_line_items.copy()
                if user_absent_late_deductions:
                    user_to_system_mapping = {
                        'Absent Deduction': 'Absent Deduction',
                        'Late Deduction': 'Late Deduction'
                    }
                    for i, item in enumerate(attendance_line_items):
                        description = item['description']
                        
                        # Check if this item has a user override
                        user_override_amount = None
                        for user_key, system_desc in user_to_system_mapping.items():
                            if description == system_desc and user_key in user_absent_late_deductions:
                                user_override_amount = Decimal(str(user_absent_late_deductions[user_key]))
                                break
                        
                        if user_override_amount is not None:
                            # Update the line item with user-provided amount
                            original_amount = item['amount']
                            attendance_line_items[i] = {
                                **item,  # Keep all existing properties
                                'amount': user_override_amount,
                                'explanation': f'Manually updated by user. Original system calculated amount: {original_amount}',
                                'formula': f'User specified amount: {user_override_amount}'
                            }
                    existing_descriptions = [item['description'] for item in attendance_line_items]
                    for user_key, amount in user_absent_late_deductions.items():
                        if amount > 0:  # Only process positive amounts
                            system_desc = user_to_system_mapping.get(user_key)
                            if system_desc and system_desc not in existing_descriptions:
                                # Add new line item for user-provided deduction that wasn't system-calculated
                                new_line_item = {
                                    'line_item_type': f'MONTHLY-ATTENDANCE-USER-OVERRIDE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                    'description': system_desc,
                                    'amount': Decimal(str(amount)),
                                    'calculation_type': 'USER_OVERRIDE',
                                    'explanation': 'Manually specified by user (no system calculation applied)',
                                    'formula': f'User specified amount: {amount}',
                                    'created_at': timezone.now()
                                }
                                attendance_line_items.append(new_line_item)

                items_to_remove = []
                for item in attendance_line_items:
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

                attendance_line_items = [i for i in attendance_line_items if i not in items_to_remove]


                # ============================================================================
                # STEP 5: BUILD PAID DEDUCTION DICTIONARIES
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
                    if item['description'] not in paid_attendance_dict:
                        paid_attendance_dict[item['description']] = float(0)
                    paid_attendance_dict[item['description']] += float(item['amount'])

                # ============================================================================
                # STEP 6: HANDLE PREVIOUSLY OUTSTANDING DEDUCTIONS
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
                # STEP 7: VALIDATE CALCULATION AND UPDATE RECORD
                # ============================================================================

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
                payroll_record.outstanding_deductions_for_current_month = outstanding_dict
                
                # ORIGINAL amounts (what should have been deducted) - Add these fields to your model if not present
                payroll_record.original_regular_deductions = original_regular_deduction_dict
                payroll_record.original_loan_deductions = original_loan_dict
                payroll_record.original_advance_deductions = original_advance_dict
                payroll_record.original_attendance_deductions = original_attendance_dict
                payroll_record.original_tax_deductions = original_tax_dict
                payroll_record.original_outstanding_deductions_for_current_month = outstanding_dict
                
                #overriding with user_outstanding deductions for current month
                if outstanding_dict and user_outstanding_deduction_for_current_month:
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
                payroll_record.remarks = remarks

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

                return payroll_record

        except Exception as e:
            raise serializers.ValidationError(f"Error occurred when updating payroll record for employee - {record_data.get('employee_id_display', 'Unknown')} - {record_data.get('employee_name', 'Unknown')}: {str(e)}")
        