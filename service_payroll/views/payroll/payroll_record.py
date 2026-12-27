from django.db import transaction
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from bulk_operations.constants import UploadFormat
from bulk_operations.templates_engine.xlsx_builder import DATA_END_ROW, DATA_START_ROW
from bulk_operations.viewsets import BulkJobActionsMixin
from service_payroll.bulk_upload.specs.payroll_record import payroll_record_bulk_spec
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_payroll import record_browser
from service_payroll.utils.utils_payroll.payroll_location import RECORD_SNAPSHOT_SELECT
from service_payroll.utils.utils_payroll.utils_payroll_search import PayrollSearch
from service_payroll.utils.utils_payroll.salary_edit_permission import (
    changed_salaries, can_edit_monthly_salary)
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.metadata_builder import MetadataBuilder

#: Every bulk action accepts the run sheet's existing `bulk-upload` permission, so whoever
#: could use the old Excel bulk update keeps access, or the per-format action.
BULK_ANY = ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json']

#: How many pre-filled rows an Excel template holds (the engine's fixed data area).
XLSX_TEMPLATE_CAPACITY = DATA_END_ROW - DATA_START_ROW + 1


class PayrollRecordViewSet(BulkJobActionsMixin, AuditLogMixin, viewsets.ViewSet):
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
            # without it the sheet costs four extra queries per employee. The run, line items
            # and outstanding rows are read per record by the serializer too; prefetched here
            # they cost a fixed handful of queries for the whole sheet instead of several
            # per employee.
            queryset = (
                PayrollRecord.objects
                .filter(payroll_run__id=payroll_run_id)
                .select_related(
                    'employee', 'employee__employee_working_location',
                    'payroll_run', 'payroll_run__company',
                    *RECORD_SNAPSHOT_SELECT,
                )
                .prefetch_related(
                    Prefetch('line_items', queryset=(
                        PayrollLineItem.objects
                        .select_related('allowance_type', 'deduction_type')
                        .order_by('created_at', 'id'))),
                    Prefetch('outstandingdeductions_set', queryset=(
                        OutstandingDeductions.objects
                        .select_related('employee', 'payroll_run__pay_period'))),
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
                    request, queryset, PayrollSearch.record(),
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
            # Outside the reader's locations reads as missing, like any id that is not theirs.
            payroll_record = get_object_or_404(
                PayrollRecord.objects.filter(record_browser.location_scope_q(request)), pk=pk)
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
                
            # The row is sent whole, so only a salary that actually changed needs the
            # separate permission; the save is refused outright rather than half applied.
            salary_changed_for = changed_salaries(payroll_records_data)
            if salary_changed_for and not can_edit_monthly_salary(request.user):
                return Response(
                    {
                        'error': 'Permission denied',
                        'detail': 'You do not have permission to change Monthly Salary '
                                  f'(changed for: {", ".join(salary_changed_for)}).',
                    },
                    status=status.HTTP_403_FORBIDDEN
                )

            updated_data = []
            payroll_run = None
            failed_updates = []

            with transaction.atomic():
                for record in payroll_records_data:
                    try:
                        print(f"Processing update for employee: {record.get('employee_id_display', 'Unknown')}")
                        
                        p_r = PayrollUtils.update_payroll_record_calculation(record, user=request.user)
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

    # ── Bulk update (bulk_operations engine) ─────────────────────────────────
    #
    # Replaces `export_template` / `bulk_update_from_excel`. The spec resolves its columns
    # from `payroll_run_id`, which the records sheet sends with the template download and
    # with the upload (`params`). See service_payroll/bulk_upload/specs/payroll_record.py.

    bulk_feature = 'payroll-run-management'
    bulk_specs = (payroll_record_bulk_spec,)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=False, methods=['GET'], url_path='bulk/options')
    def bulk_options(self, request):
        return self._options(request)

    @require_permission(['payroll-run-management'], ['bulk-upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/excel')
    def bulk_template_excel(self, request):
        # An Excel template has a fixed data area; a run larger than it would silently
        # lose the employees past the last row, so say so and point at the formats
        # that have no such limit.
        run_id = request.query_params.get('payroll_run_id')
        if run_id and str(run_id).isdigit():
            count = PayrollRecord.objects.filter(payroll_run_id=run_id).count()
            if count > XLSX_TEMPLATE_CAPACITY:
                return Response(
                    {'error': f'This run has {count:,} employees, more than an Excel template '
                              f'holds ({XLSX_TEMPLATE_CAPACITY:,}). Use the CSV or JSON template.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return self._template(request, UploadFormat.XLSX)

    @require_permission(['payroll-run-management'], ['bulk-upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/csv')
    def bulk_template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_permission(['payroll-run-management'], ['bulk-upload', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/json')
    def bulk_template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    @require_permission(['payroll-run-management'], ['bulk-upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/excel')
    def bulk_upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_permission(['payroll-run-management'], ['bulk-upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/csv')
    def bulk_upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_permission(['payroll-run-management'], ['bulk-upload', 'bulk-upload-json'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/json')
    def bulk_upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=True, methods=['GET'], url_path='bulk/status')
    def bulk_job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=True, methods=['GET'], url_path='bulk/rows')
    def bulk_job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=True, methods=['GET'], url_path='bulk/error-report')
    def bulk_job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=False, methods=['GET'], url_path='bulk/history')
    def bulk_history(self, request):
        return self._history(request)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=True, methods=['POST'], url_path='bulk/commit')
    def bulk_job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission(['payroll-run-management'], BULK_ANY)
    @action(detail=True, methods=['POST'], url_path='bulk/cancel')
    def bulk_job_cancel(self, request, pk=None):
        return self._cancel(request, pk)
