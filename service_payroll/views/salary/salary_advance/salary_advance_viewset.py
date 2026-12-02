from django.db import transaction
from django.db.models import Sum, Prefetch
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.name_search import NameSearch
from manage_permissions.manage_permission_decorators import require_permission
from ....utils.utils_salary_advance.utils_salary_advance_creation_workflow import SalaryAdvanceUtils
from ....utils.utils_salary_advance.utils_salary_advance_statistics import SalaryAdvanceStatistics
from ....utils.utils_salary_advance.utils_salary_advance_reports import SalaryAdvanceReportGenerator
from ....reports.advance_statement.utils import AdvanceStatementReport
from system_manager.utils.pagination import Pagination
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from system_manager.utils.error_handler import flatten_error
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from ....utils.utils_salary_advance.utils_salary_advance_disbursement import (
    AdvanceDisbursementUtils,
)
from ....utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)
from ....utils._utils_erp_accounting.utils_lookup_proxy import ERPDisbursementLookupMixin
from ....utils._utils_erp_accounting.utils_disbursement import SharedVoucherRefusal


class SalaryAdvanceViewSet(ERPDisbursementLookupMixin, AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary advances with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]
        
    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_utils(self,request):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        pay_period = self.request.query_params.get("pay_period","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            builder.add_choices("status",SalaryAdvance.STATUS_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if pay_period == "true":
            # The list page's filter asks for every period (all_pay_periods=true);
            # the create/edit forms only get the periods an advance can recover from.
            builder.add_pay_period(
                all=request.query_params.get("all_pay_periods") == "true",
                employee_id=request.query_params.get("employee_id"),
            )
        if location == "true":
            builder.add_location()

        return Response(builder.build(),status=status.HTTP_200_OK)

    @require_permission(['salary-advance-management'], ['create', 'update'])
    @action(detail=False, methods=['get'])
    def advance_headroom(self, request):
        """How much ``?employee=`` may advance against ``?recovery_start_period=``."""
        from employee.models import EmployeeBasicInformation
        from ....utils.utils_salary_advance.utils_advance_headroom import headroom_for

        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company').filter(
                employee_id=request.query_params.get('employee'),
            ).first()
            if employee is None:
                return Response({'error': 'Choose an employee.'}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(request, employee.employee_company_id)
            data = headroom_for(
                employee,
                request.query_params.get('recovery_start_period'),
                request.query_params.get('exclude_advance'),
                # HR only: skip or reduce loan installments for the period. Absent means
                # "as saved on the excluded advance".
                request.query_params.get('loan_adjustments'),
                # HR only: outstandings to leave out of the limit. Absent means as saved.
                request.query_params.get('outstanding_skips'),
            )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary advances with optional filtering"""

        # Apply filters
        company_id = request.query_params.get("company_id")
        if not company_id:
            return Response({'error':"Company ID is required"},status=status.HTTP_400_BAD_REQUEST)
        PrivateUserData.can_action(self.request,company_id)
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        status_filter = request.query_params.get('status','')
        employee_id = request.query_params.get('employee_id')
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        pay_period_id = request.query_params.get('pay_period_id')
        search = request.query_params.get('search')

        queryset = SalaryAdvance.objects.filter(employee__employee_company__id=company_id,
                                                employee__employee_working_location__in=locations)

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        if start_date:
            queryset = queryset.filter(advance_date__gte=start_date)

        if end_date:
            queryset = queryset.filter(advance_date__lte=end_date)

        if pay_period_id:
            queryset = queryset.filter(recovery_start_period_id=pay_period_id)

        if status_filter:
            queryset = queryset.filter(status=status_filter)

        if search:
            name_fields = (
                'employee__employee_first_name',
                'employee__employee_middle_name',
                'employee__employee_last_name',
            )
            queryset = NameSearch.annotate(queryset, name_fields=name_fields)
            queryset = queryset.filter(
                NameSearch.build_q(search)|
                Q(employee__employee_id__icontains=search)|
                Q(status__icontains=search)
            )
        # Order by most recent first
        queryset = queryset.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = SalaryAdvanceListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryAdvance',
            record_id='all'
        )

        return Response(data)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_advance(self, request, pk=None):
        """Fetch a single salary advance by ID"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)
            PrivateUserData.can_action(self.request,advance.employee.employee_company.pk)
            serializer = SalaryAdvanceSerializer(advance,context={'request': self.request})

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-advance-management'],['create'])
    @action(detail=False, methods=['post'])
    def create_advance(self, request):
        """Create a new salary advance"""
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                create_data = salary_advance_util.create_salary_advance_request()
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryAdvance',
                    record_id=str(create_data['id'])
                )
                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['submit'])
    @action(detail=True, methods=['post'])
    def submit_advance(self, request,pk=None):
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                data = salary_advance_util.submit(salary_advance_id=pk,all_false=False)
                # Log the create action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(data['id'])
                )
                return Response(data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['update'])
    @action(detail=True, methods=['put'])
    def update_advance(self, request, pk=None):
        """Update a salary advance"""
        try:
            
            salary_advance_util = SalaryAdvanceUtils(request)
            with transaction.atomic():
                update_data = salary_advance_util.update_salary_advance_request(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(update_data['id']),  
                )
            return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-advance-management'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_advance(self, request, pk=None):
        """Delete a salary advance"""
        try:
            salary_advance_util = SalaryAdvanceUtils(request)
            # Only allow deletion of pending advances
            with transaction.atomic():
                deleted_data = salary_advance_util.delete_salary_advance_request(pk)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAdvance',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        

    # Replaces the old `mark_paid`, which flipped the status to PAID and nothing else — no
    # amount, no date, no account, so there was nothing an accounting entry could be built
    # from and no way to tell an advance that had been handed over from one that had not.
    @require_permission(['salary-advance-management'],['disburse'])
    @action(detail=True, methods=['post'])
    def disburse(self, request, pk=None):
        """
        Pay out an approved salary advance and post the ERP voucher.

        Body: disbursed_amount (defaults to the whole outstanding amount), disbursement_date,
        payment_method, erp_bank_account_id, reference_no, remarks.

        Blocking: if ERP refuses, nothing is written and the advance stays APPROVED.
        """
        try:
            disbursement, response = AdvanceDisbursementUtils(request).disburse(pk, request.data)
            return Response({
                'message': 'Salary advance disbursed successfully',
                'disbursement_id': disbursement.pk,
                'disbursed_amount': str(disbursement.disbursed_amount),
                'voucher_no': response.get('voucher_no'),
            }, status=status.HTTP_201_CREATED)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-advance-management'],['disburse'])
    @action(detail=True, methods=['post'], url_path='convert-to-salary-payment')
    def convert_to_salary_payment(self, request, pk=None):
        """
        Pay what is left of an approved advance as part of the employee's approved salary.

        For an advance whose pay period's payroll was approved before it was paid out: it can
        no longer be disbursed (and recovered) as an advance. Body: ``payment_date``,
        ``disbursement`` (the payroll disbursement instruction), ``send_emails``. See
        utils_advance_conversion.
        """
        from service_payroll.utils.utils_salary_advance.utils_advance_conversion import convert
        try:
            result = convert(request, pk)
            self.log_action(request=request, action='UPDATE', model_name='SalaryAdvance',
                            record_id=str(pk), changes={'action': 'CONVERT_TO_SALARY_PAYMENT', **result})
            return Response({'message': 'Advance paid as part of the salary.', **result},
                            status=status.HTTP_200_OK)
        except SalaryAdvance.DoesNotExist:
            return Response({'error': 'Salary advance not found.'}, status=status.HTTP_404_NOT_FOUND)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-advance-management'],['disburse'])
    @action(detail=False, methods=['post'], url_path='disburse-batch')
    def disburse_batch(self, request):
        """
        Pay out several approved advances together, on a single ERP voucher.

        Body: ``items`` — ``[{id, disbursed_amount?, payment_method?, cheque?, ...}]`` — plus
        the batch-wide defaults each item falls back to (``payment_method``,
        ``erp_bank_account_id``, ``erp_cash_account_id``, ``disbursement_date``, ``cheque``).

        The per-advance ``disburse`` above is unchanged. This exists so that paying out a
        batch produces one voucher for the batch instead of one per employee.

        All or nothing: the voucher is one entry, so a refusal rolls back every disbursement
        row with it.
        """
        try:
            disbursements, response = AdvanceDisbursementUtils(request).disburse_batch(
                request.data.get('items') or [], request.data,
            )
            return Response({
                'message': _batch_message(len(disbursements), 'salary advance(s)', response),
                'count': len(disbursements),
                'disbursement_ids': [str(d.pk) for d in disbursements],
                'voucher_no': response.get('voucher_no'),
                'voucher_status': response.get('status'),
                'journal_entry_id': response.get('journal_entry_id'),
                'items': response.get('items') or [],
                # One voucher per payment method when the batch mixes them.
                'vouchers': response.get('vouchers') or [],
            }, status=status.HTTP_201_CREATED)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-advance-management'],['disburse'])
    @action(detail=True, methods=['post'], url_path='void-disbursement')
    def void_disbursement(self, request, pk=None):
        """
        Undo a disbursement (pk is the disbursement's id, not the advance's).

        Reverses the voucher rather than deleting it, and is refused once payroll has
        recovered anything against the advance.
        """
        try:
            disbursement, response = AdvanceDisbursementUtils(request).void_disbursement(
                pk, request.data)
            return Response({
                'message': 'Disbursement voided',
                'outcome': response.get('outcome'),
                'reversed_by_voucher_no': response.get('voucher_no'),
                'status': disbursement.status,
                # What happened to the cheque and the bank movement, and anything a person
                # still has to deal with at the bank — a presented cheque cannot be
                # recalled from here, and silence would read as a clean reversal.
                'cheques_unwound': response.get('cheques_unwound') or [],
                'bank_transactions_unwound': response.get('bank_transactions_unwound') or [],
                'needs_attention': response.get('needs_attention') or [],
                'voided_with_it': response.get('voided_with_it') or [],
            }, status=status.HTTP_200_OK)
        except SharedVoucherRefusal as e:
            # Structured, so the page can name the other disbursements and ask to void all.
            return Response(e.response_data(), status=status.HTTP_400_BAD_REQUEST)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=True, methods=['get'], url_path='disbursements')
    def disbursements(self, request, pk=None):
        """Every disbursement against one advance, with how much is left to pay out."""
        try:
            return Response(AdvanceDisbursementUtils(request).fetch_disbursements(pk),
                            status=status.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ``erp_bank_accounts`` comes from ERPDisbursementLookupMixin, alongside the three
    # sibling pickers it is always used with.

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def company_stats(self, request):
        """Company-wide advance taken / recovered / outstanding totals, with a status breakdown."""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            pay_period_id = request.query_params.get('pay_period_id')

            stats_util = SalaryAdvanceStatistics(request)
            data = stats_util.company_stats(
                company_id=company_id, start_date=start_date, end_date=end_date, pay_period_id=pay_period_id
            )

            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'company_stats_{company_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['view'])
    @action(detail=False, methods=['get'])
    def employee_stats(self, request):
        """An employee's full advance history plus current advance's past/projected recoveries."""
        try:
            advance_id = request.query_params.get('advance_id')
            if not advance_id:
                return Response({'error': "Advance ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            # Optional — the advance identifies its own employee. See the same
            # change on LoanViewSet.employee_stats: requiring it chained the
            # details page's two requests together for no reason. The scoping
            # check moved into employee_stats, which now resolves the employee.
            employee_id = request.query_params.get('employee_id')

            stats_util = SalaryAdvanceStatistics(request)
            data = stats_util.employee_stats(advance_id=advance_id, employee_id=employee_id)

            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'employee_stats_{advance_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['export'])
    @action(detail=False, methods=['get'])
    def company_advance_report(self, request):
        """PDF: all advances for a company, optionally filtered by date range and status."""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')

            report = SalaryAdvanceReportGenerator(request)
            response = report.generate_company_advance_report_pdf(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'company_advance_report_{company_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['excel_export'])
    @action(detail=False, methods=['get'])
    def company_advance_report_excel(self, request):
        """Excel: all advances for a company, optionally filtered by date range and status."""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')

            report = SalaryAdvanceReportGenerator(request)
            response = report.generate_company_advance_report_excel(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'company_advance_report_excel_{company_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['export'])
    @action(detail=False, methods=['get'])
    def pay_period_advance_report(self, request):
        """PDF: advance deduction summary for a single pay period."""
        try:
            company_id = request.query_params.get('company_id')
            pay_period_id = request.query_params.get('pay_period_id')
            if not pay_period_id:
                return Response({'error': "Pay Period ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            report = SalaryAdvanceReportGenerator(request)
            response = report.generate_pay_period_advance_report_pdf(pay_period_id=pay_period_id, company_id=company_id)

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'pay_period_advance_report_{pay_period_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['excel_export'])
    @action(detail=False, methods=['get'])
    def pay_period_advance_report_excel(self, request):
        """Excel: advance deduction summary for a single pay period."""
        try:
            company_id = request.query_params.get('company_id')
            pay_period_id = request.query_params.get('pay_period_id')
            if not pay_period_id:
                return Response({'error': "Pay Period ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            report = SalaryAdvanceReportGenerator(request)
            response = report.generate_pay_period_advance_report_excel(pay_period_id=pay_period_id, company_id=company_id)

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'pay_period_advance_report_excel_{pay_period_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['export'])
    @action(detail=True, methods=['get'])
    def advance_detail_report(self, request, pk=None):
        """PDF: the Advance Statement for a single advance, served inline (opens in a tab).

        See LoanViewSet.loan_detail_report — same delegation, same reason for
        keeping the route here rather than pointing the button at the report hub.
        """
        try:
            # str(): see LoanViewSet.loan_detail_report — `<int:pk>` vs .strip().
            response = AdvanceStatementReport(request).generate_pdf({'advance_id': str(pk)})

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'advance_detail_report_{pk}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['export'])
    @action(detail=False, methods=['get'])
    def employee_advance_report(self, request):
        """PDF: full advance report for an employee — every advance, its recoveries and future schedule."""
        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            if not company_id or not employee_id:
                return Response(
                    {'error': "Company ID and Employee ID are required"}, status=status.HTTP_400_BAD_REQUEST
                )
            PrivateUserData.can_action(self.request,company_id)
            report = SalaryAdvanceReportGenerator(request)
            response = report.generate_employee_advance_report_pdf(company_id=company_id, employee_id=employee_id)

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'employee_advance_report_{employee_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['excel_export'])
    @action(detail=False, methods=['get'])
    def employee_advance_report_excel(self, request):
        """Excel: full advance report for an employee — every advance, its recoveries and future schedule."""
        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            if not company_id or not employee_id:
                return Response(
                    {'error': "Company ID and Employee ID are required"}, status=status.HTTP_400_BAD_REQUEST
                )
            PrivateUserData.can_action(self.request,company_id)
            report = SalaryAdvanceReportGenerator(request)
            response = report.generate_employee_advance_report_excel(company_id=company_id, employee_id=employee_id)

            self.log_action(
                request=request, action='READ', model_name='SalaryAdvance',
                record_id=f'employee_advance_report_excel_{employee_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-management'],['audit-view'])
    @action(detail=True, methods=['get'])
    def get_salary_advance_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.SalaryAdvance', company='employee__employee_company', location='employee__employee_working_location', model_name='SalaryAdvance',record_id=pk,label='Salary Advance')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching salary advance history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['salary-advance-management'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_salary_advance_model_history(self, request):
        try:
            from service_payroll.models import SalaryAdvance
            history = get_model_history(SalaryAdvance,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching salary advance model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


def _batch_message(count, noun, response):
    """"3 loan(s) disbursed on 2 vouchers." — a mixed batch posts one voucher per method."""
    vouchers = len(response.get('vouchers') or []) or 1
    return (f"{count} {noun} disbursed on one voucher." if vouchers == 1
            else f"{count} {noun} disbursed on {vouchers} vouchers, one per payment method.")
