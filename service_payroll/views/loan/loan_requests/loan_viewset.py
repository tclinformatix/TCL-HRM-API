from django.db import transaction
from django.shortcuts import get_object_or_404
from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from manage_permissions.manage_permission_decorators import require_permission
from ....utils._utils_loan.utils_loan_creation_workflow import LoanUtils
from system_manager.utils.pagination import Pagination
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from system_manager.utils.error_handler import flatten_error
from ....utils._utils_loan.utils_loan_statistics import EmployeeLoanStatistics
from ....utils._utils_loan.utils_loan_reports import LoanReportGenerator
from ....reports.loan_statement.utils import LoanStatementReport
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.name_search import NameSearch
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from ....utils._utils_loan.utils_loan_disbursement import LoanDisbursementUtils
from ....utils._utils_loan.utils_loan_schedule import schedule_payload
from ....utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)
from ....utils._utils_erp_accounting.utils_lookup_proxy import ERPDisbursementLookupMixin
from ....utils._utils_erp_accounting.utils_disbursement import SharedVoucherRefusal



class LoanViewSet(ERPDisbursementLookupMixin, AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing loan  with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    @require_permission(['loan-management'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_loan_utils(self,request):
        try:
            utils = LoanUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeLoan',
                record_id='all'
            )
            return Response(utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error fetching loan utils: {flatten_error(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all loan"""

        company_id = request.query_params.get("company_id")
        if not company_id:
            return Response({'error':"Company ID is required"},status=status.HTTP_400_BAD_REQUEST)
        companies,locations = PrivateUserData._get_user_company_and_location(self.request)
        PrivateUserData.can_action(self.request,company_id)
        queryset = EmployeeLoan.objects.filter(employee__employee_company__id=company_id,
                                               employee__employee_working_location__in=locations)

        status_filter = request.query_params.get('status','')
        loan_type_id = request.query_params.get('loan_type_id')
        employee_id = request.query_params.get('employee_id')
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        pay_period_id = request.query_params.get('pay_period_id')
        search = request.query_params.get('search')

        if pay_period_id:
            # A selected pay period overrides start/end dates, same as company_stats
            period = get_object_or_404(PayPeriod, pk=pay_period_id, company_id=company_id)
            start_date, end_date = period.start_date, period.end_date

        if status_filter:
            queryset = queryset.filter(status=status_filter)

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        if start_date:
            queryset = queryset.filter(loan_date__gte=start_date)

        if end_date:
            queryset = queryset.filter(loan_date__lte=end_date)

        if loan_type_id:
            queryset = queryset.filter(loan_type__id=loan_type_id)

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
                Q(loan_type__loan_name__icontains=search)|
                Q(loan_type__loan_code__icontains=search)|
                Q(status__icontains=search)
            )

        # Order by most recent first
        queryset = queryset.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = EmployeeLoanListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='all'
        )

        return Response(data)
    

    @require_permission(['loan-management'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_loan(self, request, pk=None):
        """Fetch a single loan by ID"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)
            PrivateUserData.can_action(self.request,loan.employee.employee_company.pk)
            serializer = EmployeeLoanSerializer(loan,context={'request': self.request})

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Http404:
            return Response({"error": f"Loan '{pk}' does not exist."},
                            status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            # Anything that is not a missing record is a server fault, and reporting it as
            # 404 hid real errors — a serializer raising on a null designation looked to
            # the caller exactly like a loan that was not there.
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['loan-management'], ['view'])
    @action(detail=True, methods=['get'], url_path='installment-schedule')
    def installment_schedule(self, request, pk=None):
        """
        The loan's amortization table: what each installment is made of.

        Rows exist from disbursement onwards, but they only drive deductions when
        the company has interest enabled — so ``interest_enabled`` is returned
        alongside them. A caller that renders the schedule without checking it
        would be showing an interest split that payroll is not applying.
        """
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)
            PrivateUserData.can_action(self.request, loan.employee.employee_company.pk)
            return Response(schedule_payload(loan), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['view'])
    @action(detail=False, methods=['get'])
    def suggestive_recovery_date(self, request):
        """Suggest a recovery start date for a new loan of the given loan type"""
        loan_type_id = request.query_params.get('loan_type')
        employee_id = request.query_params.get('employee_id')
        if not loan_type_id:
            return Response({'error': 'loan_type is required'}, status=status.HTTP_400_BAD_REQUEST)
        if not employee_id:
            return Response({'error': 'employee_id is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=employee_id)
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': f'No employee found with the ID: {employee_id}'}, status=status.HTTP_400_BAD_REQUEST)

        PrivateUserData.can_action(self.request, employee.employee_company.pk)

        try:
            loan_util = LoanUtils(request)
            data = loan_util.suggestive_recovery_date(employee, loan_type_id)

            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'suggestive_recovery_date_{employee.employee_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan(self, request):
        """Create a new loan"""
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                create_data = loan_util.create_loan_request()
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeLoan',
                    record_id=str(create_data['id'])
                )

                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['submit'])
    @action(detail=True, methods=['post'])
    def submit(self, request,pk=None):
        try:
            loan_util = LoanUtils(request)
            with transaction.atomic():
                data = loan_util.submit(loan_id=pk,all_false=False)
                # Log the create action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=str(data['id'])
                )

                return Response(data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['update'])
    @action(detail=True, methods=['patch'])
    def update_loan(self, request, pk=None):
        """Update a loan"""
        try:
            
            loan_util = LoanUtils(request)
            with transaction.atomic():
                update_data = loan_util.update_loan_request(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=str(update_data['id']),  
                )


            return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['loan-management'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_loan(self, request, pk=None):
        """Delete a loan"""
        try:
            loan_util = LoanUtils(request)
            # Only allow deletion of pending loan
            with transaction.atomic():
                deleted_data = loan_util.delete_loan_request(pk)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeLoan',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Http404:
            return Response({"error": f"Loan '{pk}' does not exist."},
                            status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, DRFValidationError) as e:
            # "This loan already has repayments against it" is a refusal, not a missing
            # record; as a 404 the operator was told the loan did not exist.
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['loan-management'],['disburse'])
    @action(detail=True, methods=['post'])
    def disburse(self, request, pk=None):
        """
        Pay out an approved loan and post the ERP voucher.

        Body: disbursed_amount (defaults to the whole outstanding amount), disbursement_date,
        payment_method, erp_bank_account_id, reference_no, remarks.

        Blocking: if ERP refuses, nothing is written and the loan stays APPROVED. Until this
        runs, the loan is not recovered by payroll — see EmployeeLoan.RECOVERABLE_STATUSES.
        """
        try:
            disbursement, response = LoanDisbursementUtils(request).disburse(pk, request.data)
            return Response({
                'message': 'Loan disbursed successfully',
                'disbursement_id': disbursement.pk,
                'disbursed_amount': str(disbursement.disbursed_amount),
                'voucher_no': response.get('voucher_no'),
            }, status=status.HTTP_201_CREATED)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['loan-management'],['disburse'])
    @action(detail=False, methods=['post'], url_path='disburse-batch')
    def disburse_batch(self, request):
        """
        Pay out several approved loans together, on a single ERP voucher.

        Body: ``items`` — ``[{id, disbursed_amount?, payment_method?, cheque?, ...}]`` — plus
        the batch-wide defaults each item falls back to (``payment_method``,
        ``erp_bank_account_id``, ``erp_cash_account_id``, ``disbursement_date``, ``cheque``).

        The per-loan ``disburse`` above is unchanged and remains right for a single payment.
        This exists because paying out an approved batch through it raised one voucher per
        employee — a hundred loans, a hundred vouchers awaiting approval, for one act of
        paying people.

        All or nothing: the voucher is one entry, so a refusal rolls back every disbursement
        row with it rather than leaving HRM and the ledger disagreeing about the rest.
        """
        try:
            disbursements, response = LoanDisbursementUtils(request).disburse_batch(
                request.data.get('items') or [], request.data,
            )
            return Response({
                'message': _batch_message(len(disbursements), 'loan(s)', response),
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

    @require_permission(['loan-management'],['disburse'])
    @action(detail=True, methods=['post'], url_path='void-disbursement')
    def void_disbursement(self, request, pk=None):
        """
        Undo a disbursement (pk is the disbursement's id, not the loan's).

        Reverses the voucher rather than deleting it, and is refused once payroll has
        recovered anything against the loan.
        """
        try:
            disbursement, response = LoanDisbursementUtils(request).void_disbursement(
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

    @require_permission(['loan-management'],['view'])
    @action(detail=True, methods=['get'], url_path='disbursements')
    def disbursements(self, request, pk=None):
        """Every disbursement against one loan, with how much is left to pay out."""
        try:
            return Response(LoanDisbursementUtils(request).fetch_disbursements(pk),
                            status=status.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # ``erp_bank_accounts`` comes from ERPDisbursementLookupMixin, alongside the three
    # sibling pickers it is always used with.

    @require_permission(['loan-management'],['view'])
    @action(detail=False, methods=['get'])
    def company_stats(self, request):
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            pay_period_id = request.query_params.get('pay_period_id')

            stats_util = EmployeeLoanStatistics(request)
            data = stats_util.company_stats(
                company_id=company_id, start_date=start_date, end_date=end_date, pay_period_id=pay_period_id
            )

            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'company_stats_{company_id}'
            )

            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['view'])
    @action(detail=False, methods=['get'])
    def employee_stats(self, request):
        try:
            loan_id = request.query_params.get('loan_id')
            if not loan_id:
                return Response({'error': "Loan ID is required"}, status=status.HTTP_400_BAD_REQUEST)

            # Optional: the loan already identifies its employee. Requiring it
            # meant the details page had to fetch the loan before it could ask
            # for the statistics, so the two calls ran in series instead of
            # together. Still honoured (and enforced) when a caller sends it.
            employee_id = request.query_params.get('employee_id')

            stats_util = EmployeeLoanStatistics(request)
            data = stats_util.employee_stats(loan_id=loan_id, employee_id=employee_id)

            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'employee_stats_{loan_id}'
            )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['export'])
    @action(detail=False, methods=['get'])
    def company_loan_report(self, request):
        """PDF: all loans for a company, optionally filtered by date range and status."""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')

            report = LoanReportGenerator(request)
            response = report.generate_company_loan_report_pdf(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'company_loan_report_{company_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['excel_export'])
    @action(detail=False, methods=['get'])
    def company_loan_report_excel(self, request):
        """Excel: all loans for a company, optionally filtered by date range and status."""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')

            report = LoanReportGenerator(request)
            response = report.generate_company_loan_report_excel(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'company_loan_report_excel_{company_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['export'])
    @action(detail=False, methods=['get'])
    def pay_period_loan_report(self, request):
        """PDF: loan deduction summary for a single pay period."""
        try:
            company_id = request.query_params.get('company_id')
            pay_period_id = request.query_params.get('pay_period_id')
            if not pay_period_id:
                return Response({'error': "Pay Period ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            report = LoanReportGenerator(request)
            response = report.generate_pay_period_report_pdf(pay_period_id=pay_period_id,company_id=company_id)

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'pay_period_loan_report_{pay_period_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['excel_export'])
    @action(detail=False, methods=['get'])
    def pay_period_loan_report_excel(self, request):
        """Excel: loan deduction summary for a single pay period."""
        try:
            company_id = request.query_params.get('company_id')
            pay_period_id = request.query_params.get('pay_period_id')
            if not pay_period_id:
                return Response({'error': "Pay Period ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            if not company_id:
                return Response({'error': "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            PrivateUserData.can_action(self.request,company_id)
            report = LoanReportGenerator(request)
            response = report.generate_pay_period_report_excel(pay_period_id=pay_period_id, company_id=company_id)

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'pay_period_loan_report_excel_{pay_period_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['export'])
    @action(detail=True, methods=['get'])
    def loan_detail_report(self, request, pk=None):
        """PDF: the Loan Statement for a single loan, served inline (opens in a tab).

        Delegates to the report hub's LoanStatementReport rather than carrying a
        second, thinner statement builder: terms, recovery position, the ledger to
        date and the projected remaining schedule, all from the same maths the
        Arrears and Recovery Schedule reports use. Mounted here, rather than
        linking the hub route, so the button stays under `loan-management` export
        permission — the page a user reaches it from — instead of `loan-reports`.
        LoanStatementReport._resolve_loan does its own company scoping.
        """
        try:
            # str(): the route is `<int:pk>`, so `pk` arrives as an int, while
            # the report resolves its params as query strings and calls .strip().
            response = LoanStatementReport(request).generate_pdf({'loan_id': str(pk)})

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'loan_detail_report_{pk}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['export'])
    @action(detail=False, methods=['get'])
    def employee_loan_report(self, request):
        """PDF: full loan report for an employee — every loan, its repayments and future schedule."""
        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            if not company_id or not employee_id:
                return Response(
                    {'error': "Company ID and Employee ID are required"}, status=status.HTTP_400_BAD_REQUEST
                )
            PrivateUserData.can_action(self.request,company_id)
            report = LoanReportGenerator(request)
            response = report.generate_employee_loan_report_pdf(company_id=company_id, employee_id=employee_id)

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'employee_loan_report_{employee_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['excel_export'])
    @action(detail=False, methods=['get'])
    def employee_loan_report_excel(self, request):
        """Excel: full loan report for an employee — every loan, its repayments and future schedule."""
        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            if not company_id or not employee_id:
                return Response(
                    {'error': "Company ID and Employee ID are required"}, status=status.HTTP_400_BAD_REQUEST
                )
            PrivateUserData.can_action(self.request,company_id)
            report = LoanReportGenerator(request)
            response = report.generate_employee_loan_report_excel(company_id=company_id, employee_id=employee_id)

            self.log_action(
                request=request, action='READ', model_name='EmployeeLoan',
                record_id=f'employee_loan_report_excel_{employee_id}'
            )
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-management'],['audit-view'])
    @action(detail=True, methods=['get'])
    def get_employee_loan_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.EmployeeLoan', company='employee__employee_company', location='employee__employee_working_location', model_name='EmployeeLoan',record_id=pk,label='Employee Loan')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching employee loan history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['loan-management'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_employee_loan_model_history(self, request):
        try:
            from service_payroll.models import EmployeeLoan
            history = get_model_history(EmployeeLoan,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching employee loan model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


def _batch_message(count, noun, response):
    """"3 loan(s) disbursed on 2 vouchers." — a mixed batch posts one voucher per method."""
    vouchers = len(response.get('vouchers') or []) or 1
    return (f"{count} {noun} disbursed on one voucher." if vouchers == 1
            else f"{count} {noun} disbursed on {vouchers} vouchers, one per payment method.")
