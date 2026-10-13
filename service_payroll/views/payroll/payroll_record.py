from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
import pandas as pd
from collections import OrderedDict
from service_payroll.utils.utils_payroll.utils_payroll import PayrollRunExportUtils, PayrollUtils
from service_payroll.utils.utils_payroll.payroll_location import payroll_location_q
from service_payroll.utils.utils_payroll.utils_payroll_search import PayrollSearch
from service_payroll.utils.utils_payroll.calculation.outstanding import (
    ARREARS_OWED_PREFIX, carried_to_next_period,
)
from service_leave_management.models import CompanyLeavePolicy
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.metadata_builder import MetadataBuilder

class PayrollRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing individual payroll records with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'])
    def utils(self,request):
        try:
            builder = MetadataBuilder(request)
            payroll_setting = self.request.query_params.get('payroll_setting','false')

            if payroll_setting == "true":
                builder.add_payroll_settings()
            
            return Response(builder.build(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll records: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll records"""
        try:
            payroll_run_id = request.query_params.get('payroll_run_id')
            if not payroll_run_id:
                return Response({'error':"Payroll Run ID is required"},status=status.HTTP_400_BAD_REQUEST)
            payroll_run = PayrollRun.objects.select_related('company').get(pk=payroll_run_id)
            PrivateUserData.can_action(self.request,payroll_run.company.pk)
            # select_related for the location/department/designation the serializer reads —
            # without it the sheet costs four extra queries per employee.
            queryset = (
                PayrollRecord.objects
                .filter(payroll_run__id=payroll_run_id)
                .select_related(
                    'employee', 'employee__employee_salary_location',
                    'employee__employee_working_location',
                    'employee__employee_department', 'employee__employee_designation',
                )
                .order_by('employee__employee_id')
            )

            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            # Resolved once for the whole run and handed to every record, instead of one
            # query per record. This is the order the deductions were actually applied in —
            # jsonb does not preserve it, so the sheet cannot derive it from the values.
            from service_payroll.utils.utils_payroll.deductions import ordering
            context = {'deduction_order': ordering.deduction_column_order(payroll_run)}

            # The records sheet needs the whole run and asks without a page; a list that
            # pages (the Payroll Record page) gets one page, searched as the employee list is.
            if PayrollSearch.wants_page(request):
                page, paginator = PayrollSearch.paginate(
                    request, queryset, PayrollSearch.employee(),
                    request.query_params.get('search', ''), tiebreak=('employee__employee_id',))
                totals = paginator.matched.order_by().aggregate(
                    base_salary=Sum('base_salary'), gross_salary=Sum('gross_salary'),
                    total_deductions=Sum('total_deductions'), net_salary=Sum('net_salary'))
                return Response({
                    **paginator.get_paginated_response(
                        PayrollRecordSerializer(page, many=True, context=context).data),
                    # Across every matching record, so a summary never shows one page's sum.
                    'totals': {key: str(value or 0) for key, value in totals.items()},
                    'run_record_count': PayrollRecord.objects.filter(
                        payroll_run__id=payroll_run_id).count(),
                }, status=status.HTTP_200_OK)

            serializer = PayrollRecordSerializer(queryset, many=True, context=context)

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
            PrivateUserData.can_action(self.request,payroll_record.payroll_run.company.pk)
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

    @require_permission(['payroll-run-management'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_payroll_record(self,request,pk=None):
        try:
            payroll_record = get_object_or_404(PayrollRecord,pk=pk)
            PrivateUserData.can_action(self.request,payroll_record.payroll_run.company.pk)

            if payroll_record.payroll_run.status in ['APPROVED', 'PAID']:
                return Response(
                    {"error": "Cannot delete payroll records after approval. Payroll must be in DRAFT or CALCULATED status."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payroll_run = payroll_record.payroll_run
            employee = payroll_record.employee

            with transaction.atomic():
                # Tear down everything the calculation wrote for this employee, not just
                # the live record: the system generated mirror (left behind, it blocks
                # adding the employee back on the (payroll_run, employee) unique key),
                # tax details, and the loan, advance and arrears recoveries. Deleting the
                # record alone cascaded the repayment rows away without crediting the
                # balances back.
                PayrollUtils._reset_calculation_state(payroll_run, employees=[employee])

                # The employee is no longer part of this run, so drop them from the
                # run's selected employees - otherwise a recalculation would bring
                # the deleted record straight back. The per employee overrides are
                # cleared with it so they cannot silently reapply if the employee is
                # added back to this run later.
                payroll_run.employees.remove(employee)
                payroll_run.apply_rebate_for_employees.remove(employee)
                payroll_run.skip_loan_for_employees.remove(employee)

                payroll_util = PayrollUtils(request)
                payroll_util._recalculate_payroll_run_totals(payroll_run)

            self.log_action(
                request=request,
                action='DELETE',
                model_name='PayrollRecord',
                record_id=str(pk)
            )

            return Response({'success':f"Payroll record with ID: {pk} deleted"},status=status.HTTP_200_OK)
        except Exception as e:
            print(f"Exception occurred: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Failed to delete payroll records: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'],['update'])
    @action(detail=False, methods=['patch'])
    def update_payroll_record(self, request):
        try:
            payroll_records_data = request.data.get('payroll_records', [])

            if payroll_records_data:
                first_record_id = payroll_records_data[0].get('id')
                if first_record_id:
                    sample_record = PayrollRecord.objects.select_related('payroll_run').get(id=first_record_id)
                    PrivateUserData.can_action(self.request,sample_record.payroll_run.company.pk)
                    payroll_run = sample_record.payroll_run
                    
                    if payroll_run.status in ['APPROVED', 'PAID']:
                        return Response(
                            {"error": "Cannot update payroll records after approval. Payroll must be in DRAFT or CALCULATED status."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
            updated_data = []
            payroll_run = None
            failed_updates = []

            with transaction.atomic():
                for record in payroll_records_data:
                    try:
                        print(f"Processing update for employee: {record.get('employee_id_display', 'Unknown')}")
                        
                        p_r = PayrollUtils.update_payroll_record_calculation(record)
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
                payroll_util = PayrollUtils(request)
                payroll_util._recalculate_payroll_run_totals(payroll_run)
                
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
    def recalculate_payroll_record(self, request):
        """
        Rebuild selected payroll records from source data, leaving the rest of the run alone.

        This is the full Calculate applied to a few rows instead of all of them: the named
        records, their system-generated mirrors, their line items, their tax details and the
        arrears they collected are torn down and recomputed from attendance, salary
        structure, loans, advances and tax — then the run totals are re-derived.

        What it deliberately does NOT touch is the run-wide state the whole-run Calculate
        rewrites: the ``include_*`` flags, the fiscal year, the status, and the rebate /
        skip-loan override lists all stay as they are, so recalculating one employee cannot
        silently change how everyone else was paid.

        Manual edits made through update_payroll_record for these employees are discarded —
        that is what a recalculation means.

        Body: ``payroll_record_ids`` (list) or ``payroll_record_id`` (single). All records
        must belong to the same payroll run.
        """
        try:
            record_ids = request.data.get('payroll_record_ids') or []
            if not record_ids:
                single = request.data.get('payroll_record_id')
                record_ids = [single] if single else []

            if not record_ids:
                return Response(
                    {"error": "Provide payroll_record_id or payroll_record_ids to recalculate."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            try:
                record_ids = {int(record_id) for record_id in record_ids}
            except (TypeError, ValueError):
                return Response(
                    {"error": "payroll_record_ids must be numeric payroll record ids."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            records = list(
                PayrollRecord.objects
                .filter(pk__in=record_ids)
                .select_related('payroll_run', 'payroll_run__company', 'employee')
            )

            missing = record_ids - {record.pk for record in records}
            if missing:
                return Response(
                    {"error": f"No payroll record found for id(s): {sorted(missing)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # One run only: the status guard and the totals refresh below are both
            # per-run, and silently spanning two runs would apply one run's guard to the
            # other's records.
            run_ids = {record.payroll_run_id for record in records}
            if len(run_ids) > 1:
                return Response(
                    {"error": "All payroll records must belong to the same payroll run."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payroll_run = records[0].payroll_run
            PrivateUserData.can_action(self.request, payroll_run.company.pk)

            if payroll_run.status != 'CALCULATED':
                return Response(
                    {"error": f"Payroll records can only be recalculated while the run is in "
                              f"CALCULATED status; this run is {payroll_run.status}."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Belt and braces on top of the status check. Nothing is posted to ERP at
            # calculation time and a voucher only exists once the run is APPROVED or PAID,
            # so this should never fire — but the accrual voucher is raised for the run as a
            # whole, not per employee, and there is no way to re-post one employee's share
            # of it. If one is somehow standing, rebuilding a row underneath it would
            # diverge the ledger from the sheet it was posted from.
            from service_payroll.utils._utils_erp_accounting.utils_payroll_reversal import (
                has_live_vouchers,
            )
            if has_live_vouchers(payroll_run):
                return Response(
                    {"error": "This payroll run has live ERP vouchers. Reverse them before "
                              "recalculating any record."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            employees = [record.employee for record in records]

            with transaction.atomic():
                recalculated, errors = PayrollUtils.recalculate_employees_on_run(
                    payroll_run, employees
                )

                if errors:
                    # All or nothing. calculate_employees_on_run collects per-employee
                    # failures instead of raising, which is right for a whole-run pass but
                    # not here: the old record is already deleted by the time an employee
                    # fails, so committing would silently drop them off the sheet.
                    transaction.set_rollback(True)
                    return Response(
                        {'error': 'Some payroll records could not be recalculated. '
                                  'No record was changed.',
                         'errors': errors},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            payroll_run.refresh_from_db()

            from service_payroll.utils.utils_payroll.deductions import ordering
            serializer = PayrollRecordSerializer(
                recalculated, many=True,
                context={'deduction_order': ordering.deduction_column_order(payroll_run)},
            )

            self.log_action(
                request=request,
                action='UPDATE',
                model_name='PayrollRecord',
                record_id=','.join(str(record_id) for record_id in sorted(record_ids)),
                changes={'action': 'RECALCULATE',
                         'recalculated': [record.employee.employee_id for record in recalculated],
                         'errors': errors},
            )

            return Response({
                'payroll_records': serializer.data,
                'errors': errors,
                'payroll_run_totals': {
                    'total_employees': payroll_run.total_employees,
                    'total_gross_pay': payroll_run.total_gross_pay,
                    'total_deductions': payroll_run.total_deductions,
                    'total_net_pay': payroll_run.total_net_pay,
                },
            }, status=status.HTTP_200_OK)

        except serializers.ValidationError as ve:
            return Response({"error": str(ve)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            print(f"Exception occurred: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Failed to recalculate payroll records: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'],['bulk-upload'])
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
                'Total Days',
                'Work Days',
                # Derived from the five editable day counts, so an edited sheet's stale
                # value must never be read back in - the recalculation produces it.
                'Unrecorded',
                'Holiday',
                'Total Benefits',
                'Overtime Hours',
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
                'updated_records': [],
                'ignored_fields': []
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

                    sample_payroll_run = sample_records.first().payroll_run
                    if sample_payroll_run.status in ['PAID','APPROVED']:
                        return Response({'error':f'Cannot update now, payroll already {sample_payroll_run.status}'},status=status.HTTP_400_BAD_REQUEST)
                    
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
                            'base_salary': float(payroll_record.base_salary or 0),
                            'gross_salary': float(payroll_record.gross_salary or 0),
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
                            'days_unrecorded': payroll_record.days_unrecorded or 0,
                            'days_late': payroll_record.days_late or 0,
                            'days_half_day': payroll_record.days_half_day or 0,
                            'remarks': payroll_record.remarks or '',
                        }
                        
                        updated_fields = []

                        # Tax and regular (dynamic) deductions - and the carry forward they
                        # produce - are recalculated by update_payroll_record_calculation from
                        # the system figures, so a sheet edit on them is reported and dropped
                        # instead of silently looking like it was applied.
                        system_owned_names = (set(current_regular_deductions)
                                              | set(current_tax_deductions)
                                              | set(current_remaining_tax))
                        system_owned_columns = set(system_owned_names)
                        system_owned_columns.update(f"Outstanding {name}" for name in system_owned_names)

                        # Process all columns except ignored ones.
                        #
                        # `ignored_columns` is a set of literal names, so the two families
                        # with dynamic names have to be matched by prefix here. Missing one
                        # is not a no-op: an unrecognised column falls through to the
                        # category fallback further down, which files it under *allowances*
                        # and would inflate the gross salary on the next re-upload.
                        for column in df.columns:
                            if (column in ignored_columns or
                                column.startswith('Paid Outstanding') or
                                column.startswith(ARREARS_OWED_PREFIX)):
                                continue

                            if column in system_owned_columns:
                                try:
                                    sheet_value = float(row[column]) if pd.notna(row[column]) else 0.0
                                except (ValueError, TypeError):
                                    sheet_value = None
                                current_value = float(
                                    current_regular_deductions.get(
                                        column,
                                        current_tax_deductions.get(
                                            column,
                                            current_remaining_tax.get(
                                                column,
                                                current_outstanding_deductions_for_current_month.get(column, 0)
                                            )
                                        )
                                    ) or 0
                                )
                                if sheet_value is not None and sheet_value != current_value:
                                    results['ignored_fields'].append(
                                        f"Row {index + 2}: '{column}' is system calculated and cannot be edited - "
                                        f"the system amount was kept"
                                    )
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

                                # Handle Gross Salary (base_salary)
                                elif column == 'Gross Salary':
                                    old_value = record_data['base_salary']
                                    try:
                                        new_value = float(new_value) if pd.notna(new_value) else 0.0
                                    except (ValueError, TypeError):
                                        results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                        continue
                                    if old_value != new_value:
                                        record_data['base_salary'] = new_value
                                        updated_fields.append({'field': column, 'old_value': old_value, 'new_value': new_value})

                                # Handle Gross Pay (gross_salary)
                                elif column == 'Gross Pay':
                                    old_value = record_data['gross_salary']
                                    try:
                                        new_value = float(new_value) if pd.notna(new_value) else 0.0
                                    except (ValueError, TypeError):
                                        results['errors'].append(f"Row {index + 2}: Invalid decimal value for {column}")
                                        continue
                                    if old_value != new_value:
                                        record_data['gross_salary'] = new_value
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

                                    # Check outstanding deductions for current month.
                                    #
                                    # Matched by prefix, not just by what the record stores:
                                    # the carry-forward columns are now everything handed to
                                    # the next period, so a month that carried only the
                                    # unpaid part of an arrear it was owed emits a column its
                                    # own dict does not hold. Without the prefix that column
                                    # falls through to the category fallback below, which
                                    # files an unrecognised name under *allowances* and would
                                    # inflate the gross salary on re-upload. A key that is
                                    # not genuinely this month's shortfall is dropped anyway
                                    # by the filter in `update_payroll_record_calculation`.
                                    elif (column in current_outstanding_deductions_for_current_month
                                          or column.startswith('Outstanding ')):
                                        old_value = current_outstanding_deductions_for_current_month.get(column, 0)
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

                                        # System owned categories are never taken from the sheet
                                        if target_category in ('regular_deductions', 'tax_deductions'):
                                            results['ignored_fields'].append(
                                                f"Row {index + 2}: '{column}' is system calculated and cannot be edited - "
                                                f"the system amount was kept"
                                            )
                                            continue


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
                                # The day counts must fit inside the period's working days.
                                #
                                # This used to demand present+late+half == total_working_days
                                # *exactly*, while 'Work Days' sits in ignored_columns above and
                                # so can never be edited to match. Since it fires whenever any
                                # field changed, editing Present - or even just Remarks on a row
                                # whose stored counts were inconsistent - failed the import.
                                # Leave is included because it consumes a working day too.
                                attendance_sum = (
                                    record_data.get('days_present', 0)
                                    + record_data.get('days_late', 0)
                                    + record_data.get('days_half_day', 0)
                                    + record_data.get('days_on_leave', 0)
                                    + record_data.get('days_absent', 0)
                                )
                                total_working_days = record_data.get('total_working_days', 0)
                                if attendance_sum > total_working_days:
                                    results['errors'].append(
                                        f"Row {index + 2}: Attendance mismatch - Present ({record_data.get('days_present', 0)}), "
                                        f"Late ({record_data.get('days_late', 0)}), Half-day ({record_data.get('days_half_day', 0)}), "
                                        f"Leave ({record_data.get('days_on_leave', 0)}) and Absent ({record_data.get('days_absent', 0)}) "
                                        f"add up to {attendance_sum}, more than the {total_working_days} working days in this pay period"
                                    )
                                    results['failed'] += 1
                                    continue

                                updated_record = PayrollUtils.update_payroll_record_calculation(record_data)
                                payroll_run = updated_record.payroll_run
                                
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

                if payroll_run:
                    payroll_util = PayrollUtils(request)
                    payroll_util._recalculate_payroll_run_totals(payroll_run)
            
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
        
    @require_permission(['payroll-run-management'],['bulk-upload'])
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

            PrivateUserData.can_action(self.request,company_id)
            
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
                    # The payroll location (salary, else working) — the rule the run,
                    # the records sheet and the bank advice all group by.
                    query &= payroll_location_q(locations)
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
            all_arrears_owed = set()
            all_attendance_deductions = set()
            # Tax and regular (dynamic) deductions are system owned: they are always
            # recalculated on update, so their columns - and the carry forward they
            # produce - must be locked in the exported sheet.
            system_owned_deductions = set()

            for record in payroll_records:
                # Collect leave types from each record's frozen leave breakdown
                if record.leave_breakdown:
                    all_leave_types.update(record.leave_breakdown.keys())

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
                    system_owned_deductions.update(record.regular_deductions.keys())
                if record.tax_deductions and export_settings['tax_calculation_enabled']:
                    all_deductions.update(record.tax_deductions.keys())
                    system_owned_deductions.update(record.tax_deductions.keys())
                if record.loan_deductions and export_settings['include_loans']:
                    all_deductions.update(record.loan_deductions.keys())
                if record.advance_deductions and export_settings['include_advances']:
                    all_deductions.update(record.advance_deductions.keys())
                
                # Collect outstanding deductions. Everything handed to the next period, which
                # is this month's own shortfall *plus* whatever it was owed coming in and
                # could not clear - see calculation.outstanding.carried_to_next_period. Taken
                # from the record's own dict alone, a month that collected part of an arrear
                # and billed nothing new produced no column at all.
                for key in carried_to_next_period(record).keys():
                    all_outstanding.add(f"Outstanding {key.replace('Outstanding ', '')}")

                # What was owed when the period opened. Prefixed, because every downstream
                # sectioning rule routes by column name: an unprefixed 'Outstanding ...'
                # would collide with the carry-forward column above, and a bare 'Personal
                # Loan' would be swept in as a deduction.
                if record.arrears_owed_at_period_start:
                    for key in record.arrears_owed_at_period_start.keys():
                        all_arrears_owed.add(f"{ARREARS_OWED_PREFIX}{key}")

                # Collect attendance deductions
                if record.attendance_deductions:
                    all_attendance_deductions.update(record.attendance_deductions.keys())
            
            # Build hierarchical export data
            hierarchical_export_data = []
            s_n = 1
            
            for record in payroll_records:
                employee_obj = record.employee
                payment_method = PaymentMethod.objects.filter(employee=employee_obj).first()
                
                # Get leave data from the record's frozen leave breakdown
                leave_data = record.leave_breakdown or {}
                total_leave = sum(leave_data.values())
                
                # Calculate paid outstanding totals for Adjust column
                paid_outstanding_total = 0
                if record.outstanding_deductions:
                    for key, value in record.outstanding_deductions.items():
                        if key.startswith('Paid Outstanding'):
                            paid_outstanding_total += float(value)
                
                # Calculate total outstanding carried into the next period
                carried_forward = carried_to_next_period(record)
                total_outstanding_current = sum(float(v) for v in carried_forward.values())
                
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
                # Working days with no attendance record. Read-only, and absent from the
                # import column map on purpose: it is derived from the five editable counts.
                row_data['Unrecorded'] = record.days_unrecorded or 0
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

                # What was already owed when the period opened, before any of this month's
                # deductions. A balance, sitting between Total Income and the deductions so
                # the row reads "you owed this, here is what we could take". Outside the
                # Adv..Adjust span on purpose - it is not a deduction and must never be
                # summed into a total.
                for arrears_name in sorted(all_arrears_owed):
                    key = arrears_name[len(ARREARS_OWED_PREFIX):]
                    row_data[arrears_name] = float(
                        (record.arrears_owed_at_period_start or {}).get(key, 0) or 0
                    )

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
                
                # The deductions taken *after* Total Income - the same figure the PDF and
                # Excel builders write as their 'Total' column, and what this position on the
                # sheet has always meant. `record.total_deductions` is gross-based: it counts
                # the attendance deductions that Total Income directly above has already
                # netted off, so putting it here double-counted them. On a 150,000 salary
                # with 130,000 of unrecorded days it read 150,000 beside deduction columns
                # summing to 20,000. Now `Total Income - this == Net Wages`, and it ties to
                # the columns either side of it. The column name is left alone because the
                # ordering, locking and re-upload lists all key on it by string.
                row_data['Total Deductions'] = (
                    PayrollRunExportUtils.generate_total(record.advance_deductions)
                    + PayrollRunExportUtils.generate_total(record.loan_deductions)
                    + PayrollRunExportUtils.generate_total(record.tax_deductions)
                    + PayrollRunExportUtils.generate_total(record.regular_deductions)
                    + PayrollRunExportUtils.generate_total(record.outstanding_deductions)
                )

                # Net Wages
                row_data['Net Wages'] = max(0, float(record.net_salary or 0))
                
                # Outstanding This Month (dynamic columns)
                for outstanding_name in sorted(all_outstanding):
                    value = 0
                    # Map the outstanding name to the actual key in the dictionary
                    for key, val in carried_forward.items():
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
                payroll_util = PayrollUtils(request)
                # Tax and the dynamic deductions are recalculated on upload, so the sheet
                # must not offer them as editable columns.
                locked_columns = set(system_owned_deductions)
                locked_columns.update(f"Outstanding {name}" for name in system_owned_deductions)
                # The run, when the export is scoped to one, so the deduction columns come
                # out in the order the engine applied them rather than alphabetically —
                # matching the record sheet.
                return payroll_util._export_hierarchical_excel(
                    hierarchical_export_data, filename_base,
                    payroll_run=payroll_run if payroll_run_id else None,
                    extra_non_editable_columns=locked_columns,
                )
            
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

