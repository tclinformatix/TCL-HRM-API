from django.db import transaction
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

                    # Check if payroll record can be updated
                    if payroll_record.payroll_run.status in ['FINALIZED', 'PAID']:
                        raise serializers.ValidationError(
                            f"Cannot update record {pk}: Payroll run is finalized or paid."
                        )

                    old_data = PayrollRecordSerializer(payroll_record).data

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
                    self._recalculate_payroll_run_totals(updated_record.payroll_run)

                    new_data = PayrollRecordSerializer(updated_record).data
                    changes = self._get_changes(old_data, new_data)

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
                        
                        # Check if payroll record can be updated
                        if payroll_record.payroll_run.status in ['FINALIZED', 'PAID']:
                            results['errors'].append(f"Row {index + 2}: Cannot update employee {employee_id} - payroll run is finalized or paid")
                            results['failed'] += 1
                            continue
                        
                        # Store old data for change tracking
                        old_data = {}
                        updated_fields = []
                        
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
                                        # Handle date field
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
                                
                                except Exception as e:
                                    results['errors'].append(f"Row {index + 2}: Error updating {excel_column} for employee {employee_id}: {str(e)}")
                                    continue
                        
                        # Only save if there were actual changes
                        if updated_fields:
                            try:
                                # Validate the record before saving
                                payroll_record.full_clean()
                                
                                # Recalculate gross and net salary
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
                                        'source': 'excel_bulk_update'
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
                            results['errors'].append(f"Row {index + 2}: No changes detected for employee {employee_id}")
                            results['failed'] += 1
                    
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
        payroll_run.total_gross_pay = sum(record.gross_salary for record in records)
        payroll_run.total_deductions = sum(record.total_deductions for record in records)
        payroll_run.total_net_pay = sum(record.net_salary for record in records)
        payroll_run.save()