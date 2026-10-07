from decimal import Decimal,InvalidOperation
from django.db import transaction
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.models import PayrollSignatoryLayer, PayrollSignatoryApprovalLayer,AdvanceRecovery, ERPVoucherReference, PayPeriod
from django.db.models import Q
from system_manager.utils.private_user_data import PrivateUserData
from django.http import HttpResponse
from business_company.models import CompanyDepartment
import calendar
from django.http import HttpResponse
from notification.utils.service import notification_service
from business_company.models import Designation
from collections import OrderedDict, defaultdict
from business_company.models import CompanyDepartment,Designation
from service_leave_management.models import LeaveRequest,CompanyLeavePolicy
from manage_permissions.manage_permission_decorators import require_permission
from service_payroll.utils.utils_payroll.utils_payroll import PayrollRunExportUtils
from service_payroll.utils.utils_payroll.payroll_location import (
    payroll_location, payroll_location_name, payroll_location_q,
)
from signatory_bridge.client import ERPSignatoryError
from service_payroll.utils.utils_payroll.calculation.outstanding import carried_to_next_period
from django.db.models.functions import Coalesce
from system_manager.utils.numbered_canvas import NumberedCanvas
from system_manager.utils.error_handler import flatten_error
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.exceptions import ParseError
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    failed_references_for_payroll_run,
    refresh_payroll_run_statuses,
    refusal_reason,
    vouchers_for_payroll_run,
)
from service_payroll.tasks import post_payroll_accrual
from service_payroll.utils._utils_erp_accounting.utils_payroll_reversal import (
    reverse_payroll_run_vouchers,
)
from service_payroll.utils._utils_erp_accounting.utils_lookup_proxy import (
    PayrollERPLookupMixin,
)
from ...utils.utils_payroll.utils_payroll_disbursement import DISBURSEMENT_FEATURES
from ...utils.utils_payroll.utils_payroll_search import PayrollSearch
from ...utils.utils_payroll.utils_payroll_reversal_workflow import PayrollReversalUtils
from ...utils.utils_payroll.utils_payroll_status_guard import unwind_if_regressing
from ...utils.utils_payroll.utils_payroll import PayrollUtils
from ...utils.utils_payroll import summary
from system_manager.utils.audit_history_utils import get_model_history,get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

# Deduction line items written by `PayrollWorkflowManager` carry these bare types
# instead of the month-stamped ones the payroll utils use. They still count towards
# the record's total_deductions, so every summary that lists deductions has to pick
# them up or its rows stop reconciling with net salary.
LEGACY_DEDUCTION_LINE_ITEM_TYPES = ['DEDUCTION', 'LOAN', 'ADVANCE', 'TAX']


def deduction_line_item_types_for(month, year):
    """Every line item type that represents a deduction for the given pay period."""
    return [
        f"MONTHLY-DEDUCTION-{month}-{year}",
        f"MONTHLY-LOAN-{month}-{year}",
        f"MONTHLY-ADVANCE-{month}-{year}",
        f"MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{month}-{year}",
        f"MONTHLY-ATTENDANCE-LATE-DEDUCTION-{month}-{year}",
        f"MONTHLY-TAX-{month}-{year}",
        f"MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{month}-{year}",
        f"MONTHLY-ATTENDANCE-USER-OVERRIDE-{month}-{year}",
        *LEGACY_DEDUCTION_LINE_ITEM_TYPES,
    ]


def deduction_category_for(line_item_type, description):
    """
    Bucket a deduction line item as absent/late/advance/loan/tax, or None when it
    belongs in the free-form 'other' bucket keyed by description. User-override
    attendance items reuse the system descriptions, so they are routed by description.
    """
    line_item_type = line_item_type or ''
    description = description or ''
    if line_item_type.startswith('MONTHLY-ATTENDANCE-ABSENT-DEDUCTION') or (
        line_item_type.startswith('MONTHLY-ATTENDANCE-USER-OVERRIDE') and 'absent' in description.lower()
    ):
        return 'absent'
    if line_item_type.startswith('MONTHLY-ATTENDANCE-LATE-DEDUCTION') or (
        line_item_type.startswith('MONTHLY-ATTENDANCE-USER-OVERRIDE') and 'late' in description.lower()
    ):
        return 'late'
    if line_item_type.startswith('MONTHLY-ADVANCE') or line_item_type == 'ADVANCE':
        return 'advance'
    if line_item_type.startswith('MONTHLY-LOAN') or line_item_type == 'LOAN':
        return 'loan'
    if line_item_type.startswith('MONTHLY-TAX') or line_item_type == 'TAX':
        return 'tax'
    return None


class PayrollRunViewSet(PayrollERPLookupMixin, AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing payroll runs with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    @property
    def utils(self):
        return PayrollUtils(self.request)

    # TODO: REMOVE
    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollRun.objects.filter(
            company__in=companies
        ).select_related(
            'company', 'pay_period', 'approved_by'
        ).prefetch_related(
            'payroll_records', 'location' 
        )


    ####################################################### NEW APIS #####################################################
    @require_permission(['payroll-run-management'], ['view'])
    @action(detail=False, methods=['get'])
    def utility(self,request):
        try:
            return Response(self.utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": f"Error fetching Payroll Run utils: {flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['payroll-run-management'], ['view'])
    @action(detail=False, methods=['get'])
    def _fetch_all(self, request):
        try:
            data = self.utils.fetch_all()
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id='all'
            )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch all payroll runs: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['view'])
    @action(detail=False, methods=['get'], url_path='status-summary')
    def status_summary(self, request):
        """Run counts and net pay per status, for the list page's pipeline strip."""
        try:
            return Response(self.utils.status_summary(), status=status.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to summarise payroll runs: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['view'])
    @action(detail=False, methods=['get'])
    def _details(self, request,pk=None):
        try:
            data = self.utils.details(pk)
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=pk
            )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll run detail: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['create'])
    @action(detail=False, methods=['get'])
    def verify_payroll_run(self,request):
        try:
            employees_with_salary_structure = self.utils.verify_payroll()
            return Response(
                {
                    "included_employees": employees_with_salary_structure,
                },
                status=status.HTTP_200_OK
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to verify payroll run: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['create'])
    @action(detail=False, methods=['get'])
    def verify_payroll_run_excluded(self,request):
        try:
            # No blanket reason here any more: four different rules exclude people and
            # each row now carries the one that applies to it, from verify_payroll_excluded.
            data = self.utils.verify_payroll_excluded()
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch excluded payroll employees: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['create'])
    @action(detail=False, methods=['post'])
    def create_payroll_run(self, request):
        try:
            payroll_run = self.utils.create_payroll_run()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='PayrollRun',
                record_id=str(payroll_run.id),
                changes=PayrollRunSerializer(payroll_run,context={'request':self.request}).data
            )

            return Response(PayrollRunSerializer(payroll_run,context={'request':self.request}).data, status=status.HTTP_201_CREATED)
        except ParseError:
            # Malformed request body. DRF already classifies this as 400; the blanket
            # handler below was turning it into a 500 and reporting a server fault for a
            # request the server never managed to read.
            raise
        except DRFValidationError as e:
            # Ineligible employees and other validation failures are the
            # caller's fault, not a server error.
            return Response(
                {"error": f"Failed to create payroll run: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to create payroll run: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['update'])
    @action(detail=True, methods=['patch'])
    def update_payroll_run(self, request, pk=None):
        try:
            updated_payroll_run,changes = self.utils.update_payroll_run(pk)
            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='PayrollRun',
                record_id=str(pk),
                changes=changes
            )
            return Response(PayrollRunSerializer(updated_payroll_run).data, status=status.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            # "Cannot update Approved or Paid payroll run" and every rejected field are the
            # caller's to fix, not a server fault. As a 500 the frontend showed a generic
            # failure toast and threw the message away.
            return Response(
                {"error": f"Failed to update payroll run: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update payroll run: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['delete'])
    @action(detail=True, methods=['delete'])
    def delete_payroll_run(self, request, pk=None):
        try:
            payroll_run_data = self.utils.delete_payroll_run(pk)
            self.log_action(
                request=request,
                action='DELETE',
                model_name='PayrollRun',
                record_id=str(pk),
                changes=payroll_run_data
            )
            return Response(status=status.HTTP_204_NO_CONTENT)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response(
                {"error": f"Failed to delete payroll run: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to delete payroll run: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['audit-view'])
    @action(detail=True, methods=['get'])
    def get_payroll_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.PayrollRun', company='company', model_name='PayrollRun',record_id=pk,label='Payroll Run')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching payroll run history: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['payroll-run-management'], ['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_payroll_model_history(self, request):
        try:
            from service_payroll.models import PayrollRun
            history = get_model_history(PayrollRun,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching payroll run model history: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
                )

    @require_permission(['payroll-run-management'], ['create'])
    @action(detail=True, methods=['get'])
    def fetch_employees_due_loan(self,request):
        try:
            employee_with_loans = self.utils.fetch_employee_with_loans()
            return Response(employee_with_loans,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch employee with due loans: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['create'])
    @action(detail=True, methods=['get'])
    def recovery_preview(self, request, pk=None):
        """The loans and advances this run will deduct, computed by the calculation's own
        selection — what the Calculate dialog shows under Include Loans / Advances."""
        from service_payroll.utils.utils_payroll.utils_recovery_preview import recovery_preview
        try:
            return Response(recovery_preview(request, pk), status=status.HTTP_200_OK)
        except PayrollRun.DoesNotExist:
            return Response({"error": "Payroll run not found."},
                            status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to build the recovery preview: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(DISBURSEMENT_FEATURES, ['mark-as-pay'])
    @action(detail=True, methods=['get'])
    def fetch_employees_in_payroll_run(self,request):
        try:
            payroll_employee_data = self.utils.fetch_payroll_run_employees()
            return Response(payroll_employee_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch employee in payroll run: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['update'])
    @action(detail=True, methods=['post'])
    def add_employees(self, request, pk=None):
        """Add employees (or whole locations) to an already-calculated run.

        Only the new people are calculated — the rest of the run, including any manual edits
        made on the record sheet, is left exactly as it is.
        """
        try:
            payroll_run, added, errors = self.utils.add_employees_to_run(pk)
            return Response({
                'message': f'{len(added)} employee(s) added to {payroll_run.run_name}.',
                'added': [
                    {
                        'employee_id': record.employee.employee_id,
                        'employee_name': record.employee.employee_full_name(),
                        'net_salary': record.net_salary,
                    }
                    for record in added
                ],
                'errors': errors,
                'total_employees': payroll_run.total_employees,
                'total_net_pay': payroll_run.total_net_pay,
            }, status=status.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to add employees to payroll run: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['update'])
    @action(detail=True, methods=['get'])
    def addable_employees(self, request, pk=None):
        """Who could still be added to this run, for the picker to preview."""
        try:
            employees = self.utils.addable_employees(pk)
            return Response(employees, status=status.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch addable employees: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['calculate'])
    @action(detail=True, methods=['post'])
    def calculate_payroll(self, request, pk=None):
        try:
            payroll_run,calculation_summary,calc_data,errors = self.utils.calculate_payroll_run(pk)
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='PayrollRun',
                record_id=str(pk),
                changes={
                    'action': 'CALCULATE_PAYROLL',
                    **calculation_summary,
                    'calculation_parameters': calc_data
                }
            )
            return Response({
                'message': 'Payroll calculated successfully',
                'errors':errors,
                **calculation_summary,
                
            }, status=status.HTTP_200_OK)

        except (DjangoValidationError, DRFValidationError) as e:
            # A run with no eligible employees, or one already approved, is a refusal the
            # operator can act on. calculate_payroll_run is atomic, so nothing was written.
            return Response(
                {"error": f"Failed to calculate payroll: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            # Rollback status if calculation fails
            if 'payroll_run' in locals():
                payroll_run.status = 'DRAFT'
                payroll_run.save()

            return Response(
                {"error": f"Failed to calculate payroll: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'], ['finalize'])
    @action(detail=True, methods=['post'])
    def finalize_payroll(self, request, pk=None):
        try:
            payroll_run = self.utils.finalize(pk)
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='PayrollRun',
                record_id=str(pk),
                changes={
                    'action': 'FINALIZE_PAYROLL',
                    'finalized_at': str(payroll_run.finalized_at)
                }
            )

            return Response({
                'message': 'Payroll run finalized successfully',
                'status': payroll_run.status,
                'finalized_at': payroll_run.finalized_at
            }, status=status.HTTP_200_OK)

        except (DjangoValidationError, DRFValidationError) as e:
            # "must be calculated before finalization", and the duplicate-employee check —
            # both name exactly what to fix.
            return Response(
                {"error": f"Failed to finalize payroll: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except ERPSignatoryError as e:
            # ERP answered, and the answer was that this approval route cannot be built —
            # a signatory who has left the company, say. That is a configuration the user
            # can fix, so it must not arrive as "Internal Server Error": the 500 made an
            # actionable message look like a crash, and nothing on screen said what to
            # change. Only a transport failure or a 5xx from ERP is a real server fault,
            # and those keep the 500.
            answered_with_a_refusal = 400 <= (getattr(e, 'status_code', None) or 500) < 500
            return Response(
                {"error": f"Failed to finalize payroll: {e}"},
                status=(status.HTTP_400_BAD_REQUEST if answered_with_a_refusal
                        else status.HTTP_500_INTERNAL_SERVER_ERROR)
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to finalize payroll: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # Every sibling action on this viewset is permission-gated and this one was not, so
    # anyone who could reach the endpoint could mark a payroll paid. 'mark-as-pay' already
    # existed in manage_permissions/constants.py and is used by fetch_payroll_employees.
    #
    # Also open to `payroll-disbursement`, the Payroll Disbursement page's feature, which
    # now drives this; an existing `payroll-run-management` grant still works unchanged.
    @require_permission(DISBURSEMENT_FEATURES, ['mark-as-pay'])
    @action(detail=True, methods=['post'])
    def mark_as_paid(self, request, pk=None):
        try:
            payroll_run = PayrollRun.objects.select_related('company').prefetch_related('location').get(pk=pk)
            if payroll_run.status != 'APPROVED':
                return Response(
                    {"error": "Payroll run must be approved before marking as paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employee_ids = request.data.get('employee_ids',[])
            payment_date = request.data.get('payment_date', timezone.localdate())
            send_emails = request.data.get('send_emails', True)

            # How the money leaves: method, the bank or cash account behind it, cheque
            # details, and any per-employee overrides. See `build_instruction`. Omitted
            # entirely means the company's Payroll Disbursement Settings decide, which is
            # what a caller written before the modal existed will do.
            #
            # `erp_bank_account_id` at the top level is the shape this endpoint took when a
            # bank account was the only choice there was. Still accepted, so an unmigrated
            # client keeps working rather than silently paying out of the wrong account.
            disbursement = request.data.get('disbursement')
            if disbursement is None and request.data.get('erp_bank_account_id'):
                disbursement = {
                    'method': 'BANK',
                    'erp_bank_account_id': request.data.get('erp_bank_account_id'),
                }

            payroll_utils = PayrollUtils(request)
            summary = payroll_utils.mark_as_paid(
                request, payroll_run, employee_ids, payment_date, send_emails,
                disbursement=disbursement,
                # Optional {employee_id: amount} — pay part of what someone is owed.
                amounts=request.data.get('amounts') or None,
            )

            return Response({
                'message': 'Payroll run marked as paid successfully',
                'payment_date': payment_date,
                **(summary or {}),
            }, status=status.HTTP_200_OK)

        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            # A refusal, not a server fault: the payroll was left unpaid and the message says
            # what to fix. 400 so the frontend shows it rather than a generic failure toast.
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to mark payroll as paid: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ``erp_bank_accounts`` comes from PayrollERPLookupMixin, alongside the three sibling
    # pickers the payment screen uses it with. The shared version also checks the caller
    # may act on the company, which the copy that lived here did not.

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=True, methods=['get'], url_path='erp-vouchers')
    def erp_vouchers(self, request, pk=None):
        """
        Every ledger voucher this payroll run produced.

        The accrual (one, on approval) and a row per payment batch (one per mark_as_paid
        call). Each carries the journal entry id so the run's detail page can link straight
        through to the voucher in ERP, and its status, so a FAILED accrual is visible here
        rather than only in a Celery log nobody reads.

        Statuses are reconciled against ERP first. HRM records a voucher's status when it
        posts one, but a payroll voucher is raised SUBMITTED and posted by a finance user
        later — in ERP, with nothing sent back. Without this the page reported "awaiting
        posting" for a voucher that had been in the ledger for weeks, and reloading did not
        help because the stale value was in HRM's own table. The refresh never raises: if
        ERP is unreachable the stored statuses are returned as they were.
        """
        try:
            payroll_run = PayrollRun.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request, payroll_run.company.pk)
            refresh_payroll_run_statuses(payroll_run.pk, company=payroll_run.company)
            return Response(vouchers_for_payroll_run(payroll_run.pk),
                            status=status.HTTP_200_OK)
        except PayrollRun.DoesNotExist:
            return Response({'error': f'No payroll run found with id {pk}.'},
                            status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # 'finalize' rather than 'reverse': a retry completes a posting the approval already
    # authorised, it does not undo one. Anyone allowed to drive a run into the ledger is
    # allowed to drive it there again after the reason it was refused has been fixed.
    @require_permission(['payroll-run-management'], ['finalize'])
    @action(detail=True, methods=['post'], url_path='retry-vouchers')
    def retry_vouchers(self, request, pk=None):
        """
        Re-attempt a voucher this run failed to post.

        The accrual is posted asynchronously, so nobody is watching when ERP refuses it. It
        retries automatically five times over about eighty minutes and then stops — which
        covers a transport blip, but not "no GL account is mapped for this deduction", the
        kind of refusal somebody fixes the next morning. Without this the run was stuck: a
        FAILED row, a correct configuration, and no way to join the two up short of
        cancelling and re-approving the whole run.

        **This cannot double-post.** Three independent things stop it:

        1. only a FAILED reference is eligible here — a POSTED or SUBMITTED voucher already
           stands in ERP and is refused with the reason why (see ``refusal_reason``);
        2. the task re-checks ``is_already_posted`` before it crosses the wire;
        3. ERP keys every voucher on a unique ``external_id`` and *returns* the existing
           entry for a repeat rather than raising, so even a simultaneous double retry
           settles on one voucher.

        A run that is no longer APPROVED is refused outright: accruing salary for a run
        somebody has since un-approved would put a liability in the ledger nobody authorised.
        """
        try:
            payroll_run = PayrollRun.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request, payroll_run.company.pk)

            # The task refuses this too, but silently and after the fact. Refusing here
            # tells the person who pressed the button why nothing happened.
            if payroll_run.status not in ('APPROVED', 'PAID'):
                return Response(
                    {'error': f'This run is {payroll_run.status}. Only an approved run '
                              f'accrues to the ledger, so there is nothing to retry — '
                              f'approve it again and the accrual is queued automatically.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            failures = failed_references_for_payroll_run(payroll_run.pk)
            if not failures:
                existing = vouchers_for_payroll_run(payroll_run.pk)
                accrual = existing.get('accrual')
                reason = refusal_reason(
                    ERPVoucherReference.objects.filter(
                        source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                        source_id=str(payroll_run.pk),
                    ).first()
                ) if accrual else 'This run has no failed voucher to retry.'
                return Response(
                    {'message': reason, 'queued': [], 'refused': []},
                    status=status.HTTP_200_OK,
                )

            queued, refused = [], []
            for reference in failures:
                if reference.source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL:
                    # Queued, not called inline: posting is a blocking ERP round trip, and
                    # this is the same task the approval path uses, so a retry and an
                    # approval cannot post by two different routes.
                    post_payroll_accrual.delay(
                        str(payroll_run.pk), None, reference.attempts or 0,
                    )
                    queued.append({
                        'source_type': reference.source_type,
                        'attempts_so_far': reference.attempts,
                        'last_error': reference.last_error or None,
                    })
                else:
                    # A disbursement voucher is posted synchronously as part of paying a
                    # batch — there is no queued job to re-run, and re-posting one without
                    # its payment instruction would invent the batch it settled. The
                    # disbursement itself is the retry.
                    refused.append({
                        'source_type': reference.source_type,
                        'reason': 'Re-run the payment for this batch from the disbursement '
                                  'screen; its voucher is posted as part of that, not '
                                  'separately.',
                    })

            self.log_action(
                request=request, action='UPDATE', model_name='PayrollRun',
                record_id=str(pk),
                changes={'action': 'RETRY_VOUCHERS',
                         'queued': queued, 'refused': refused},
            )
            return Response(
                {'message': (f'{len(queued)} voucher posting queued. The run page shows the '
                             f'result once ERP answers.') if queued else
                            'Nothing could be retried automatically.',
                 'queued': queued,
                 'refused': refused},
                status=status.HTTP_200_OK,
            )
        except PayrollRun.DoesNotExist:
            return Response({'error': f'No payroll run found with id {pk}.'},
                            status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['payroll-run-management'], ['reverse'])
    @action(detail=True, methods=['post'], url_path='reverse-vouchers')
    def reverse_vouchers(self, request, pk=None):
        """
        Reverse every ledger voucher this run posted, without cancelling the run itself.

        For correcting a posting that went to the wrong accounts or the wrong period. The
        cancel path reverses automatically; this is the standalone lever for the case where
        the payroll is right and the accounting is not.

        Body: `reason` (recorded on the mirror voucher), `reversal_date`, and `release_key`
        — set the last only if the run is to be re-posted afterwards, since it frees the
        idempotency key that otherwise stops a stray retry double-posting.
        """
        try:
            payroll_run = PayrollRun.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request, payroll_run.company.pk)

            reason = request.data.get('reason')
            if not reason:
                return Response(
                    {'error': 'A reason is required — it is recorded on the reversing '
                              'voucher and is what explains the entry to whoever reads the '
                              'ledger later.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            with transaction.atomic():
                outcomes = reverse_payroll_run_vouchers(
                    payroll_run,
                    reason=reason,
                    reversal_date=request.data.get('reversal_date'),
                    release_key=bool(request.data.get('release_key', False)),
                )
                # A reversed payment voucher means the money is no longer recorded as
                # paid, so the records must stop saying it was — otherwise they claim a
                # payment the ledger has taken back, and a paid record can never be paid
                # again once the accounting is corrected. PAID → APPROVED carries vouchers
                # both sides, so the status guard allows it; the run returns to the
                # disbursement queue.
                if any(o.get('source_type') == ERPVoucherReference.SOURCE_PAYROLL_DISB
                       for o in outcomes):
                    PayrollReversalUtils(request)._reverse_payments(payroll_run)
                    if payroll_run.status == 'PAID':
                        payroll_run.status = 'APPROVED'
                        payroll_run.save(update_fields=['status', 'updated_at'])

            if not outcomes:
                return Response(
                    {'message': 'This payroll run has no posted vouchers to reverse.',
                     'reversals': []},
                    status=status.HTTP_200_OK,
                )

            self.log_action(
                request=request, action='UPDATE', model_name='PayrollRun',
                record_id=str(pk),
                changes={'action': 'REVERSE_VOUCHERS', 'reason': reason,
                         'reversals': outcomes},
            )
            return Response(
                {'message': f'{len(outcomes)} voucher(s) reversed.', 'reversals': outcomes},
                status=status.HTTP_200_OK,
            )
        except PayrollRun.DoesNotExist:
            return Response({'error': f'No payroll run found with id {pk}.'},
                            status=status.HTTP_404_NOT_FOUND)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'], url_path='erp-accounting-status')
    def erp_accounting_status(self, request):
        """
        Whether payroll can reach the ledger for this company, and what is missing if not.

        Read before offering the pay button, so a missing GL account or an employee with no
        cost center surfaces during setup instead of at the moment of paying several hundred
        people.
        """
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': 'company_id is required'},
                                status=status.HTTP_400_BAD_REQUEST)
            return Response(ERPAccountingClient().config_status(company_id),
                            status=status.HTTP_200_OK)
        except ERPAccountingError as e:
            # A read, and it feeds a warning rather than a decision — answer with the
            # problem instead of failing the page that asked.
            return Response(
                {'configured': None, 'error': flatten_error(e)}, status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response({'error': flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    ######################################################################################################################

    @require_permission(DISBURSEMENT_FEATURES,['view','mark-as-pay'])
    @action(detail=False, methods=['get'])
    def fetch_payroll_employees(self,request):
        """
        Everyone in a run, for the disbursement modal. Alias of
        ``fetch_employees_in_payroll_run``.

        Two endpoints reach the same list because two callers were written against two
        different URLs. They now share one implementation rather than two loops that drifted:
        this one had no designation or department, the other had no ``select_related``, and
        both ran a query per employee. See
        :meth:`PayrollUtils.fetch_payroll_run_employees`, which takes either query parameter
        name so neither caller has to change.
        """
        try:
            return Response(self.utils.fetch_payroll_run_employees(),
                            status=status.HTTP_200_OK)
        except PayrollRun.DoesNotExist:
            return Response({'error': 'That payroll run does not exist.'},
                            status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll runs employees: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    # TODO: REMOVE
    @require_permission(['analytics','employee-list','payroll-record-management','payroll-run-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll runs"""
        from service_payroll.serializers import PayrollRunListSerializer
        try:
            queryset = self.get_queryset(request)

            # Filter by company if provided
            company_id = request.query_params.get('company_id')
            if company_id:
                queryset = queryset.filter(company_id=company_id)

            # Filter by location if provided
            location_id = request.query_params.get('location_id')
            if location_id:
                queryset = queryset.filter(location__id=location_id)

            # Filter by status if provided
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)

            month = request.query_params.get('month',None)
            year = request.query_params.get('year',None)
            is_approved = request.query_params.get('is_approved',False)

            if month and year:
                if is_approved:
                    queryset = queryset.filter(status__in=['APPROVED','PAID','FINALIZED'],pay_period__start_date__month=int(month),pay_period__start_date__year=int(year))

            # A caller that asks for a page gets one, searched fuzzily by run name; every
            # other caller still gets the whole list, unsearched, exactly as before.
            if PayrollSearch.wants_page(request):
                page, paginator = PayrollSearch.paginate(
                    request, queryset.order_by('-created_at'), PayrollSearch.run(),
                    request.query_params.get('search', ''), tiebreak=('-created_at', 'pk'))
                return Response(paginator.get_paginated_response(
                    PayrollRunListSerializer(page, many=True).data), status=status.HTTP_200_OK)

            serializer = PayrollRunListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll runs: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    #TODO: REMOVE
    @require_permission(['payroll-approval','payroll-run-management'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_payroll_run(self, request, pk=None):
        """Fetch a single payroll run with details"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            serializer = PayrollRunSerializer(payroll_run,context={'request':self.request})

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Payroll run not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )
    
    # TODO: REMOVE
    @require_permission(['payroll-run-management','payroll-run-management'],['generate','calculate'])
    @action(detail=True, methods=['post'])
    def fetch_employees_with_loan(self,request):
        try:
            employee_with_loans = self.utils.fetch_employee_with_loans()
            return Response(employee_with_loans,status=status.HTTP_200_OK)
        except Exception as e:

            return Response(
                {"error": f"Failed to fetch employee with loans: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    #TODO: REMOVE
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def get_payroll_summary(self, request, pk=None):
        """Get summary of a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            PrivateUserData.can_action(request, payroll_run.company.pk)

            # Every figure here used to be a Sum() over a JSONField, or over a column that
            # does not exist - so this endpoint raised FieldError on every call. The maths
            # lives in utils_payroll.summary now, shared with the pay-period dashboard.
            serializer = PayrollSummarySerializer(
                summary.summarise(payroll_run.payroll_records.all())
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=f'{pk}_summary'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to get payroll summary: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    #TODO: REMOVE
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'])
    def bulk_action(self, request):
        """Perform bulk actions on multiple payroll runs"""
        try:
            serializer = BulkPayrollActionSerializer(data=request.data)
            if serializer.is_valid():
                payroll_run_ids = serializer.validated_data['payroll_run_ids']
                action = serializer.validated_data['action']
                notes = serializer.validated_data.get('notes', '')
                approved_by_id = serializer.validated_data.get('approved_by')

                payroll_runs = PayrollRun.objects.filter(id__in=payroll_run_ids)
                updated_count = 0
                errors = []
                # What each CANCEL actually unwound, for the caller to show.
                reversals = []

                with transaction.atomic():
                    for payroll_run in payroll_runs:
                        try:
                            if action == 'APPROVE':
                                # Refused, not performed. Approving a run is not a status
                                # flip: `PayrollApprovalUtil._process_financial_updates`
                                # decrements every loan and advance, writes the recovery
                                # rows, marks overtime and bonuses paid, and queues the
                                # accrual voucher. Setting APPROVED here did none of that,
                                # so the run read as approved while HRM's balances and ERP's
                                # ledger both still said it had not happened — and the
                                # signatory chain, which is the thing that actually approves
                                # a payroll, was bypassed entirely.
                                errors.append(
                                    f"Payroll run {payroll_run.id} cannot be approved in "
                                    f"bulk. Approval runs the financial updates and raises "
                                    f"the accrual voucher, so it goes through the signatory "
                                    f"chain on the run itself."
                                )

                            elif action == 'FINALIZE':
                                if payroll_run.status == 'APPROVED':
                                    # APPROVED → FINALIZED is a step *backwards*: an approved
                                    # run has an accrual voucher in ERP and a finalized one
                                    # is not supposed to. This used to flip the status and
                                    # leave the voucher standing, so the ledger went on
                                    # carrying a month of salary payable for a run that no
                                    # longer claimed to be approved, and the control account
                                    # never cleared. The keys are released because the point
                                    # of un-finalising is to send the run back round the
                                    # approval chain, which must be able to post afresh.
                                    summary = unwind_if_regressing(
                                        payroll_run, 'FINALIZED',
                                        reason=notes or (
                                            f"Payroll run {payroll_run.id} returned to "
                                            f"FINALIZED"
                                        ),
                                        release_key=True,
                                        request=request,
                                    )
                                    if summary:
                                        errors.extend(summary.get('needs_attention') or [])
                                    payroll_run.status = 'FINALIZED'
                                    payroll_run.finalized_at = timezone.now()
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Payroll run {payroll_run.id} is not in APPROVED status")

                            elif action == 'CANCEL':
                                if payroll_run.status not in ['FINALIZED', 'PAID']:
                                    # An APPROVED run has both an accrual voucher in the
                                    # ledger AND loan/advance balances already decremented
                                    # by approval. Reversing only the voucher leaves HRM
                                    # and ERP disagreeing about what each employee still
                                    # owes — so the whole thing is unwound together.
                                    # Inside the same transaction: if any of it fails, the
                                    # cancellation rolls back with it.
                                    summary = PayrollReversalUtils(request).reverse_run(
                                        payroll_run,
                                        reason=notes or f"Payroll run {payroll_run.id} cancelled",
                                    )
                                    errors.extend(summary.get('needs_attention') or [])
                                    # A cancellation moves real balances back — loans,
                                    # advances, arrears an earlier period was still owed —
                                    # and until now the caller was told only how many runs
                                    # were touched. `reverse_run` returns the summary
                                    # precisely so whoever asked for the cancellation can see
                                    # what it unwound; dropping it made a reversal that
                                    # restored nothing indistinguishable from one that had
                                    # nothing to restore.
                                    reversals.append(summary)
                                    updated_count += 1
                                else:
                                    errors.append(f"Cannot cancel finalized or paid payroll run {payroll_run.id}")

                        except Exception as e:
                            errors.append(f"Error processing payroll run {payroll_run.id}: {str(e)}")

                # Log the bulk action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id='bulk_action',
                    changes={
                        'action': f'BULK_{action}',
                        'payroll_run_ids': payroll_run_ids,
                        'updated_count': updated_count,
                        'errors': errors
                    }
                )

                response = {
                    'message': f'Bulk {action.lower()} completed',
                    'updated_count': updated_count,
                    'errors': errors
                }
                if reversals:
                    response['reversals'] = reversals
                return Response(response, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {"error": f"Failed to perform bulk action: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-record-management','payroll-run-management'],['export','export-system-generated','excel_export'])
    @action(detail=False,methods=['get'])
    def export_payroll_run(self, request):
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
            location_ids_raw = self.request.query_params.getlist('location_ids') or self.request.query_params.getlist('location_ids[]')
            payroll_run_id = request.query_params.get('payroll_run')
            employee_id = request.query_params.get('employee_id')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            system_generated = request.query_params.get('system_generated',False)

            if not location_ids_raw:
                single_val = self.request.query_params.get('location_ids') or self.request.query_params.get('location_ids[]')
                if single_val:
                    location_ids_raw = [single_val]

            location_ids = []
            for val in location_ids_raw:
                if val:
                    parts = str(val).split(',')
                    for p in parts:
                        p_stripped = p.strip()
                        if p_stripped:
                            location_ids.append(p_stripped)

            if system_generated == 'false':
                system_generated = False
            else:
                system_generated = True

            if not company_id:
                return Response({'error':'Company Id is required'})
            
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
            location_list_names = ""
            if location_ids and location_ids[0]:  # Check if not empty
                try:
                    # Convert to integers and filter
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    locations = CompanyLocation.objects.filter(id__in=location_ids)
                    location_names = [location.name for location in locations]
                    location_list_names = ", ".join(location_names)
                    
                    # Check if user has access to these locations
                    accessible_location_ids = [loc.id for loc in user_locations]
                    for location in locations:
                        if location.id not in accessible_location_ids:
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    
                    query &= Q(
                        employee__in=EmployeeBasicInformation.objects.annotate(
                            effective_location=Coalesce(
                                'employee_salary_location',
                                'employee_working_location'
                            )
                        ).filter(
                            effective_location__in=locations
                        )
                    )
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
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).order_by(
                    'payroll_run__pay_period__start_date',
                    'employee__employee_id'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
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

            # Prepare data for export
            export_data = []
            pdf_export_data = []
            excel_export_data = []
            # Short names of the locations the rows are actually grouped under. The run's
            # own locations are not enough, since a salary location need not be attached
            # to the run - without this the export falls back to a generated abbreviation.
            export_location_short_names = {}
            s_n = 1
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
                leave_categories = record.leave_breakdown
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

                # Location breakdowns follow the salary location, falling back to the
                # working location - the same rule the location filter above applies.
                effective_location = payroll_location(record.employee)

                if effective_location and effective_location.short_name:
                    export_location_short_names[effective_location.name] = effective_location.short_name

                row_data = OrderedDict()
                row_data_pdf = {}
                row_data_excel = {}
                row_data.update({
                    'Employee ID': record.employee.employee_id,
                    'Employee Name': record.employee.employee_full_name(),
                    'Company': record.employee.employee_company.name if record.employee.employee_company else '',
                    'Location': effective_location.name if effective_location else '',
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
                    'Account Number': account_number,
                    # Everything handed to the next period, not just what this month billed
                    # and could not collect: a month that only part-paid an arrear carries
                    # the rest, and reading the stored field alone reported that as nothing.
                    # See calculation.outstanding.carried_to_next_period.
                    'Outstanding for Current Month': carried_to_next_period(record)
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
                    'Location':effective_location.name if effective_location else '',
                    'Name':record.employee.employee_full_name(),
                    'Designation':record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'J.Date': employee_joining_date,
                    'Gross Salary':record.base_salary,
                    'Work Days':record.total_working_days,
                    'Absent Days':record.days_absent,
                    'Holidays': record.weekly_holidays + record.special_holidays,
                    'Late Days':record.days_late,
                    'Leave Types':leave_categories
                }
                row_data_pdf.update(record.allowances)

                if export_settings['include_overtime']:
                    row_data_pdf.update(record.overtime)
                    row_data_pdf.update({'Overtime Hours':record.overtime_hours})
                if export_settings['include_bonuses']:
                    row_data_pdf.update(record.bonuses)
                row_data_pdf['Benefits'] = record.total_allowances
                row_data_pdf['Gross Pay'] = record.gross_salary

                if system_generated:
                    row_data_pdf['Absent'] = record.line_items_system_generated.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first().amount if record.line_items_system_generated.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first() else 0
                    row_data_pdf['Late'] = record.line_items_system_generated.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first().amount if record.line_items_system_generated.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first() else 0
                else:
                    row_data_pdf['Absent'] = record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first().amount if record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first() else 0
                    row_data_pdf['Late'] = record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first().amount if record.line_items.filter(line_item_type__startswith=f'MONTHLY-ATTENDANCE-LATE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}').first() else 0
                # Every attendance deduction that is not Absent or Late, as one column. The
                # Excel builder rebuilds Total Income as a live formula and could only
                # subtract the columns actually on the sheet, so the moment a company priced
                # anything else - unrecorded days, half days, unpaid leave - its Total Income
                # was too high by exactly that amount while the web sheet and the PDF, which
                # compute it here in Python, were right.
                row_data_pdf['Other Att.'] = max(0, (
                    PayrollRunExportUtils.generate_total(record.attendance_deductions)
                    - Decimal(str(row_data_pdf['Absent'] or 0)) - Decimal(str(row_data_pdf['Late'] or 0))
                ))
                row_data_pdf['Total Income'] = max(0,record.gross_salary - (PayrollRunExportUtils.generate_total(record.attendance_deductions) if PayrollRunExportUtils.generate_total(record.attendance_deductions) > 0 else 0))
                # A dict, not a number, and that is load-bearing: both the PDF and Excel
                # builders pick their dynamic deduction columns with an isinstance check on
                # numbers, so a balance carried in from an earlier period cannot be swept
                # into the SUM(Adv:Adjust) range that produces Total.
                row_data_pdf['Arrears Owed'] = record.arrears_owed_at_period_start or {}
                row_data_pdf['Adv'] = PayrollRunExportUtils.generate_total(record.advance_deductions) if PayrollRunExportUtils.generate_total(record.advance_deductions) > 0 else 0
                row_data_pdf['Loan']=PayrollRunExportUtils.generate_total(record.loan_deductions) if PayrollRunExportUtils.generate_total(record.loan_deductions) >0 else 0
                row_data_pdf['AIT'] = PayrollRunExportUtils.generate_total(record.tax_deductions) if PayrollRunExportUtils.generate_total(record.tax_deductions) >0 else 0
                row_data_pdf.update(deduction_categories)
                row_data_pdf['Adjust'] = PayrollRunExportUtils.generate_total(record.outstanding_deductions) if PayrollRunExportUtils.generate_total(record.outstanding_deductions) >0 else 0
                row_data_pdf['Total'] =  row_data_pdf['Adv'] + row_data_pdf['Loan'] + deduction_total + row_data_pdf['Adjust'] + row_data_pdf['AIT']
                row_data_pdf['Net Wages'] = max(0,((record.gross_salary) - record.total_deductions))
                row_data_pdf['Remarks'] = record.remarks if record.remarks else ''
                row_data_pdf['Outstanding for Current Month'] = carried_to_next_period(record)

                row_data_excel = dict(row_data_pdf)
                row_data_excel['Payment Method'] = payment_method_type
                row_data_excel['Bank Name'] = bank_name
                row_data_excel['Account Number'] = account_number
                row_data_excel['Is Paid'] = 'Yes' if record.is_paid else 'No'

                row_data_pdf['Payment Method'] = payment_method_type
                row_data_pdf['Bank Name'] = bank_name
                row_data_pdf['Is Paid'] = 'Yes' if record.is_paid else 'No'

                s_n += 1
                pdf_export_data.append(row_data_pdf)
                excel_export_data.append(row_data_excel)
                export_data.append(row_data)
            
            total_employees = len(export_data)
            total_gross_salary = sum(row['Gross Salary'] for row in export_data)
            total_deductions = sum (row['Total Deductions'] for row in export_data)
            total_allowances = sum(row['Total Allowances'] for row in export_data)

            total_overtime_amount = 0
            total_tax_deductions = 0

            for record in payroll_records:
                if export_settings['tax_calculation_enabled']:
                    temp_tax_dict = record.tax_deductions
                    for key, value in temp_tax_dict.items():
                        total_tax_deductions += Decimal(value)
                
                if export_settings['include_overtime']:
                    temp_overtime_dict = record.overtime
                    for key, value in temp_overtime_dict.items():
                        total_overtime_amount += Decimal(value)

            total_overtime_hours = sum(row.get('Overtime Hours', 0) for row in export_data) if export_settings['include_overtime'] else 0
            total_net_salary = sum(row['Net Salary'] for row in export_data)

            deduction_totals = {}
            location_wise_deductions = {}
            # Same numbers as `location_wise_deductions`, but grouped by the kind of
            # deduction so the PDF summary can order the rows (absent, late, advance,
            # loan, other, tax) instead of listing every description alphabetically.
            location_wise_deduction_categories = {}

            for record in payroll_records:
                record_location = payroll_location(record.employee)
                location_name = record_location.name if record_location else 'Unknown'

                if location_name not in location_wise_deductions:
                    location_wise_deductions[location_name] = {}

                if location_name not in location_wise_deduction_categories:
                    location_wise_deduction_categories[location_name] = {
                        'absent': Decimal('0'),
                        'late': Decimal('0'),
                        'advance': Decimal('0'),
                        'loan': Decimal('0'),
                        'tax': Decimal('0'),
                        'other': {},
                    }

                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                line_item_types = deduction_line_item_types_for(month, year)

                # These line items already belong to `record`, so no further filtering on
                # the employee's location is needed - and doing so would drop the rows
                # whenever the salary location differs from the working location.
                if system_generated:
                    deduction_line_items = record.line_items_system_generated.filter(
                        line_item_type__in=line_item_types,
                    )
                else:
                    deduction_line_items = record.line_items.filter(
                        line_item_type__in=line_item_types,
                    )
                
                for item in deduction_line_items:
                    deduction_type = item.description
                    
                    # Overall totals
                    if deduction_type not in deduction_totals:
                        deduction_totals[deduction_type] = Decimal('0')
                    deduction_totals[deduction_type] += Decimal(item.amount)
                    
                    # Location-wise totals
                    if deduction_type not in location_wise_deductions[location_name]:
                        location_wise_deductions[location_name][deduction_type] = Decimal('0')
                    location_wise_deductions[location_name][deduction_type] += Decimal(item.amount)

                    # Category-wise totals.
                    category_bucket = location_wise_deduction_categories[location_name]
                    category = deduction_category_for(item.line_item_type, deduction_type)
                    if category:
                        category_bucket[category] += Decimal(item.amount)
                    else:
                        category_bucket['other'][deduction_type] = (
                            category_bucket['other'].get(deduction_type, Decimal('0')) + Decimal(item.amount)
                        )

            totals_data = {
                'total_employees': total_employees,
                'total_allowances': total_allowances,
                'total_gross_salary': total_gross_salary,
                'total_tax_deductions': total_tax_deductions if export_settings['tax_calculation_enabled'] else 0,
                'total_deductions': total_deductions,
                'total_overtime_hours': total_overtime_hours,
                'total_overtime_amount': total_overtime_amount if export_settings['include_overtime'] else 0,
                'total_net_salary': total_net_salary,
                'deduction_totals': deduction_totals,
                'location_wise_deductions': location_wise_deductions,
                'location_wise_deduction_categories': location_wise_deduction_categories,
                'export_settings': export_settings,
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}',
                'total_days_in_the_month':(payroll_run.pay_period.end_date - payroll_run.pay_period.start_date).days+1,
                'location_list_names':location_list_names,
                'payroll_run_id': payroll_run.id,
                'payroll_locations': list(payroll_run.location.all().order_by('name').values_list('name', flat=True)),
                'payroll_location_short_names': {
                    **{
                        loc.name: loc.short_name
                        for loc in payroll_run.location.all()
                        if loc.short_name
                    },
                    **export_location_short_names,
                },
                'pay_period_month_year': payroll_run.pay_period.start_date.strftime("%b'%y"),
            }

            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            if system_generated:
                filename_base = f"{totals_data['company'].replace(' ', '_')}_Payroll_Run_System_Generated_{totals_data['payroll_name']}_export_{timestamp}"
            else:
                filename_base = f"{totals_data['company'].replace(' ', '_')}_Payroll_Run_{totals_data['payroll_name']}_export_{timestamp}"
            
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
            if export_format == 'excel':
                return PayrollRunExportUtils._export_excel(excel_export_data,export_data, filename_base,totals_data,location_wise_summary=True)
            elif export_format == 'pdf':
                return PayrollRunExportUtils._export_pdf(request,pdf_export_data, filename_base,totals_data)
            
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

    @require_permission(['payroll-record-management','payroll-run-management'],['export','export-system-generated','excel_export'])
    @action(detail=False, methods=['get'])
    def export_pay_period_summary(self, request):
        """
        Export a pay-period-wide summary covering every eligible payroll run
        tied to a pay period: the same four matrix tables as the summary
        page of `export_payroll_run` (Particulars, Salary Payment, Salary
        Already Paid, Due Salary) - no signatories, no per-location employee
        detail tables. Since the same location can appear in more than one
        payroll run for a pay period, columns are grouped by payroll run.

        Query Parameters:
        - type: excel or pdf (default: excel)
        - company: Company ID (required)
        - pay_period: PayPeriod ID (required)
        - system_generated: true/false (default: false)
        """
        export_format = request.query_params.get('type', 'pdf').lower()
        company_id = request.query_params.get('company')
        pay_period_id = request.query_params.get('pay_period')
        system_generated = request.query_params.get('system_generated', 'false').lower() == 'true'

        try:
            if not company_id:
                return Response({'error': 'Company Id is required'}, status=status.HTTP_400_BAD_REQUEST)
            if not pay_period_id:
                return Response({'error': 'Pay Period Id is required'}, status=status.HTTP_400_BAD_REQUEST)
            if export_format not in ['excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            companies, _user_locations = PrivateUserData._get_user_company_and_location(request)

            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response({"error": "Company not found"}, status=status.HTTP_404_NOT_FOUND)
            if company not in companies:
                return Response(
                    {"error": "You don't have access to this company"},
                    status=status.HTTP_403_FORBIDDEN
                )

            try:
                pay_period = PayPeriod.objects.get(id=pay_period_id, company=company)
            except PayPeriod.DoesNotExist:
                return Response({"error": "Pay period not found"}, status=status.HTTP_404_NOT_FOUND)

            payroll_runs = PayrollRun.objects.filter(
                company=company,
                pay_period=pay_period,
                status__in=['CALCULATED', 'FINALIZED', 'APPROVED', 'PAID']
            ).order_by('id')

            if not payroll_runs.exists():
                return Response(
                    {"error": "No eligible payroll runs found for this pay period"},
                    status=status.HTTP_404_NOT_FOUND
                )

            record_model = PayrollRecordSystemGenerated if system_generated else PayrollRecord
            CASH_KEY = 'Cash Payment'

            loc_gross = defaultdict(lambda: Decimal('0.00'))
            loc_net_payable = defaultdict(lambda: Decimal('0.00'))
            loc_payment_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
            loc_paid_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
            loc_due_breakdown = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
            location_wise_deductions = defaultdict(lambda: defaultdict(lambda: Decimal('0.00')))
            # Same numbers as `location_wise_deductions`, but grouped by the kind of
            # deduction so the summary can order the rows (absent, late, advance,
            # loan, other, tax) instead of listing every description alphabetically.
            location_wise_deduction_categories = defaultdict(lambda: {
                'absent': Decimal('0'),
                'late': Decimal('0'),
                'advance': Decimal('0'),
                'loan': Decimal('0'),
                'tax': Decimal('0'),
                'other': defaultdict(lambda: Decimal('0')),
            })
            payroll_location_short_names = {}
            runs_meta = []

            for payroll_run in payroll_runs:
                records = record_model.objects.filter(payroll_run=payroll_run).select_related(
                    'employee', 'employee__employee_working_location', 'employee__employee_salary_location'
                )
                if not records.exists():
                    continue

                for loc_obj in payroll_run.location.all():
                    if loc_obj.short_name:
                        payroll_location_short_names[loc_obj.name] = loc_obj.short_name

                month = payroll_run.pay_period.start_date.strftime("%B")
                year = payroll_run.pay_period.end_date.year
                line_item_types = deduction_line_item_types_for(month, year)

                run_locations = set()
                for record in records:
                    # Salary location decides which site a record's money belongs to, the
                    # same rule `export_payroll_run` uses. Falling back to the working
                    # location only when no salary location is set keeps both exports on
                    # the same figures for every column.
                    record_location = payroll_location(record.employee)
                    loc = record_location.name if record_location else 'Unknown'
                    run_locations.add(loc)
                    key = (payroll_run.id, loc)

                    gross = Decimal(str(record.gross_salary or 0))
                    net = Decimal(str(max(0, record.net_salary or 0)))

                    payment_method = PaymentMethod.objects.filter(employee=record.employee).first()
                    try:
                        if payment_method:
                            if payment_method.method_type == 'BANK':
                                bank_info = record.employee.employeebankinformation
                                bank_name = payment_method.credentials.get('bank_name') or bank_info.bank_name or "Not Available"
                                payment_method_type = 'BANK'
                            else:
                                bank_name = 'Cash'
                                payment_method_type = 'CASH'
                        else:
                            bank_info = record.employee.employeebankinformation
                            bank_name = bank_info.bank_name or "Not Available"
                            payment_method_type = 'BANK'
                    except Exception:
                        bank_name = "Cash"
                        payment_method_type = 'CASH'

                    is_bank = payment_method_type == 'BANK'
                    bank_name = str(bank_name or '').strip()
                    payment_key = bank_name if is_bank and bank_name not in ('Not Available', '-', 'Cash') else CASH_KEY

                    loc_gross[key] += gross
                    loc_net_payable[key] += net
                    loc_payment_breakdown[key][payment_key] += net
                    if record.is_paid:
                        loc_paid_breakdown[key][payment_key] += net
                    else:
                        loc_due_breakdown[key][payment_key] += net

                    line_items_related = record.line_items_system_generated if system_generated else record.line_items
                    for item in line_items_related.filter(line_item_type__in=line_item_types):
                        deduction_type = item.description
                        location_wise_deductions[key][deduction_type] += Decimal(item.amount)

                        # Category-wise totals.
                        category_bucket = location_wise_deduction_categories[key]
                        category = deduction_category_for(item.line_item_type, deduction_type)
                        if category:
                            category_bucket[category] += Decimal(item.amount)
                        else:
                            category_bucket['other'][deduction_type] += Decimal(item.amount)

                if run_locations:
                    runs_meta.append({
                        'id': payroll_run.id,
                        'name': payroll_run.run_name,
                        'locations': sorted(run_locations),
                    })

            if not runs_meta:
                return Response(
                    {"error": "No payroll records found for this pay period"},
                    status=status.HTTP_404_NOT_FOUND
                )

            totals_data = {
                'company': company.name,
                'payroll_name': pay_period.period_name,
                'pay_period_month_year': pay_period.start_date.strftime("%b'%y"),
                'runs': runs_meta,
                'loc_gross': loc_gross,
                'loc_net_payable': loc_net_payable,
                'loc_payment_breakdown': loc_payment_breakdown,
                'loc_paid_breakdown': loc_paid_breakdown,
                'loc_due_breakdown': loc_due_breakdown,
                'location_wise_deductions': location_wise_deductions,
                'location_wise_deduction_categories': location_wise_deduction_categories,
                'payroll_location_short_names': payroll_location_short_names,
            }

            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename_base = f"{company.name.replace(' ', '_')}_Pay_Period_Summary_{pay_period.period_name.replace(' ', '_')}_{timestamp}"

            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRun',
                record_id='pay_period_summary_export',
                changes={
                    'export_format': export_format,
                    'company_id': company_id,
                    'pay_period_id': pay_period_id,
                    'payroll_run_ids': [r['id'] for r in runs_meta],
                }
            )

            if export_format == 'excel':
                return PayrollRunExportUtils._export_pay_period_summary_excel(filename_base, totals_data)
            return PayrollRunExportUtils._export_pay_period_summary_pdf(request, filename_base, totals_data)

        except Exception as e:
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRun',
                record_id='pay_period_summary_export_failed',
                changes={
                    'error': str(e),
                    'export_format': export_format,
                    'company_id': company_id,
                    'pay_period_id': pay_period_id,
                }
            )
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'],['export','export-system-generated','excel_export'])
    @action(detail=False, methods=['get'])
    def export_main_report(self, request):
        """
        Get payroll run information with detailed employee data and summary totals
        
        Query Parameters:
        - company: Company ID (optional)
        - locations: Comma-separated location IDs (optional)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - employee_id: Specific employee ID (optional)
        - department: Department ID filter (optional)
        """
        
        def sum_json_field(json_field):
            """Helper function to sum values from JSON field"""
            if not json_field:
                return Decimal('0.00')
            total = Decimal('0.00')
            for key, value in json_field.items():
                try:
                    total += Decimal(str(value))
                except (ValueError, TypeError):
                    continue
            return total
        
        try:
            # Get query parameters
            company_id = request.query_params.get('company')
            location_ids_raw = self.request.query_params.getlist('location_ids') or self.request.query_params.getlist('location_ids[]')
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')
            employee_id = request.query_params.get('employee_id')
            department_id = request.query_params.get('department')
            export_format = request.query_params.get('type', 'excel').lower()
            system_generated = request.query_params.get('system_generated',False)
            designation_id = request.query_params.get('designation')

            if not location_ids_raw:
                single_val = self.request.query_params.get('location_ids') or self.request.query_params.get('location_ids[]')
                if single_val:
                    location_ids_raw = [single_val]

            location_ids = []
            for val in location_ids_raw:
                if val:
                    parts = str(val).split(',')
                    for p in parts:
                        p_stripped = p.strip()
                        if p_stripped:
                            location_ids.append(p_stripped)

            if not company_id:
                return Response({'error':'Company Id is required'})

            if export_format not in ['csv', 'excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'csv', 'excel', or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if system_generated == 'false':
                system_generated = False
            else:
                system_generated = True
            
            # Log the request
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_run_info',
                changes={
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                }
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
                    
                    query &= Q(
                        employee__in=EmployeeBasicInformation.objects.annotate(
                            effective_location=Coalesce(
                                'employee_salary_location',
                                'employee_working_location'
                            )
                        ).filter(
                            effective_location__in=locations
                        )
                    )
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
            
            # Filter by payroll run status if provided
            if status_filter:
                query &= Q(payroll_run__status=status_filter)
            
            # Filter by specific employee if provided
            if employee_id:
                query &= Q(employee__employee_id=employee_id)
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
            if designation_id:
                try:
                    designation = Designation.objects.get(pk=designation_id)
                    query &= Q(employee__employee_designation=designation)
                except Designation.DoesNotExist:
                    return Response(
                        {"error": "Designation not found"},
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
            
            # Get payroll records with related data
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items_system_generated'
                ).order_by(
                    'payroll_run__pay_period__start_date',
                    'employee__employee_id'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items'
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
                'include_overtime': payroll_run.include_overtime if payroll_run_id else True,
                'include_bonuses': payroll_run.include_bonuses if payroll_run_id else True,
                'include_loans': payroll_run.include_loans if payroll_run_id else True,
                'include_advances': payroll_run.include_advances if payroll_run_id else True,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
            }
            # Prepare employee data
            employee_data = []
            
            # Initialize summary totals
            summary_totals = {
                'total_employees': 0,
                'total_gross_salary': Decimal('0.00'),
                'total_base_salary': Decimal('0.00'),
                'total_allowances': Decimal('0.00'),
                'total_bonuses': Decimal('0.00'),
                'total_overtime': Decimal('0.00'),
                'total_remaining_amount': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'total_tax_deducted': Decimal('0.00'),
                'total_loan_deductions': Decimal('0.00'),
                'total_advance_deductions': Decimal('0.00'),
                'total_regular_deductions': Decimal('0.00'),
                'total_outstanding_deductions': Decimal('0.00'),
                'total_attendance_deductions': Decimal('0.00'),
                'total_net_payable': Decimal('0.00'),
                'total_days_worked': 0,
                'total_days_absent': 0,
                'total_days_on_leave': 0,
                'total_overtime_hours': Decimal('0.00'),
            }
            
            # Process each payroll record
            for record in payroll_records:
                # Employee information
                employee_name = record.employee.employee_full_name()
                
                # Calculate amounts from JSON fields
                allowances_total = sum_json_field(record.allowances)
                overtime_total = sum_json_field(record.overtime)
                bonuses_total = sum_json_field(record.bonuses)
                remaining_amount_total = sum_json_field(record.remaining_amount_after_company_tax_policy)
                
                regular_deductions_total = sum_json_field(record.regular_deductions)
                tax_deductions_total = sum_json_field(record.tax_deductions)
                loan_deductions_total = sum_json_field(record.loan_deductions)
                advance_deductions_total = sum_json_field(record.advance_deductions)
                outstanding_deductions_total = sum_json_field(record.outstanding_deductions)
                attendance_deductions_total = sum_json_field(record.attendance_deductions)
                
                # Get line items breakdown using the correct line item type patterns
                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                
                line_items = []
                
                # Get allowance line items
                if system_generated:
                    allowance_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-ALLOWANCE-{month}-{year}')
                    for item in allowance_line_items:
                        line_items.append({
                            'type': 'Allowance',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get overtime line items
                    overtime_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-OVERTIME-{month}-{year}')
                    for item in overtime_line_items:
                        line_items.append({
                            'type': 'Overtime',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get bonus line items
                    bonus_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-BONUS-{month}-{year}')
                    for item in bonus_line_items:
                        line_items.append({
                            'type': 'Bonus',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get deduction line items
                    deduction_line_item_types = deduction_line_item_types_for(month, year)

                    deduction_line_items = record.line_items_system_generated.filter(line_item_type__in=deduction_line_item_types)
                    for item in deduction_line_items:
                        line_items.append({
                            'type': 'Deduction',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                else:
                    allowance_line_items = record.line_items.filter(line_item_type=f'MONTHLY-ALLOWANCE-{month}-{year}')
                    for item in allowance_line_items:
                        line_items.append({
                            'type': 'Allowance',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get overtime line items
                    overtime_line_items = record.line_items.filter(line_item_type=f'MONTHLY-OVERTIME-{month}-{year}')
                    for item in overtime_line_items:
                        line_items.append({
                            'type': 'Overtime',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get bonus line items
                    bonus_line_items = record.line_items.filter(line_item_type=f'MONTHLY-BONUS-{month}-{year}')
                    for item in bonus_line_items:
                        line_items.append({
                            'type': 'Bonus',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get deduction line items
                    deduction_line_item_types = deduction_line_item_types_for(month, year)

                    deduction_line_items = record.line_items.filter(line_item_type__in=deduction_line_item_types)
                    for item in deduction_line_items:
                        line_items.append({
                            'type': 'Deduction',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"

                # Employee record data
                employee_record = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': employee_name,
                    'bank_name': bank_name,
                    'account_number': account_number,
                    'company': {
                        'id': record.employee.employee_company.id if record.employee.employee_company else None,
                        'name': record.employee.employee_company.name if record.employee.employee_company else ''
                    },
                    # The payroll location — the same one the location filter above
                    # selected this record by.
                    'location': {
                        'id': getattr(payroll_location(record.employee), 'id', None),
                        'name': payroll_location_name(record.employee),
                    },
                    'department': {
                        'id': record.employee.employee_department.id if record.employee.employee_department else None,
                        'name': record.employee.employee_department.name if record.employee.employee_department else ''
                    },
                    'designation': {
                        'id': record.employee.employee_designation.id if record.employee.employee_designation else None,
                        'title': record.employee.employee_designation.title if record.employee.employee_designation else ''
                    },
                    'payroll_run': {
                        'id': record.payroll_run.id,
                        'name': record.payroll_run.run_name,
                        'status': record.payroll_run.status,
                        'pay_period': {
                            'id': record.payroll_run.pay_period.id if record.payroll_run.pay_period else None,
                            'name': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                            'start_date': record.payroll_run.pay_period.start_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                            'end_date': record.payroll_run.pay_period.end_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                            'payment_date': record.payroll_run.pay_period.payment_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else ''
                        }
                    },
                    'salary_breakdown': {
                        'base_salary': float(record.base_salary or 0),
                        'total_allowances': float(allowances_total),
                        'total_overtime': float(overtime_total),
                        'total_bonuses': float(bonuses_total),
                        'total_remaining_amount': float(remaining_amount_total),
                        'gross_salary': float(record.gross_salary or 0),
                        'total_deductions': float(record.total_deductions or 0),
                        'tax_deductions': float(tax_deductions_total),
                        'loan_deductions': float(loan_deductions_total),
                        'advance_deductions': float(advance_deductions_total),
                        'regular_deductions': float(regular_deductions_total),
                        'outstanding_deductions': float(outstanding_deductions_total),
                        'attendance_deductions': float(attendance_deductions_total),
                        'net_salary': float(record.net_salary or 0)
                    },
                    'attendance_info': {
                        'total_days_in_month': record.total_days_in_the_month or 0,
                        'total_working_days': record.total_working_days or 0,
                        'weekly_holidays': record.weekly_holidays,
                        'special_holidays': record.special_holidays,
                        'days_worked': record.days_worked or 0,
                        'days_present': record.days_present or 0,
                        'days_late': record.days_late or 0,
                        'days_half_day': record.days_half_day or 0,
                        'days_absent': record.days_absent or 0,
                        'days_on_leave': record.days_on_leave or 0,
                        'overtime_hours': float(record.overtime_hours or 0)
                    },
                    'payment_info': {
                        'is_paid': record.is_paid,
                        'payment_date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else None
                    },
                    'line_items': line_items,
                    'created_at': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                    'updated_at': record.updated_at.strftime('%Y-%m-%d %H:%M:%S') if record.updated_at else ''
                }
                
                employee_data.append(employee_record)
                
                # Add to summary totals
                summary_totals['total_employees'] += 1
                summary_totals['total_gross_salary'] += Decimal(str(record.gross_salary or 0))
                summary_totals['total_base_salary'] += Decimal(str(record.base_salary or 0))
                summary_totals['total_allowances'] += allowances_total
                summary_totals['total_bonuses'] += bonuses_total
                summary_totals['total_overtime'] += overtime_total
                summary_totals['total_remaining_amount'] += remaining_amount_total
                summary_totals['total_deductions'] += Decimal(str(record.total_deductions or 0))
                summary_totals['total_tax_deducted'] += tax_deductions_total
                summary_totals['total_loan_deductions'] += loan_deductions_total
                summary_totals['total_advance_deductions'] += advance_deductions_total
                summary_totals['total_regular_deductions'] += regular_deductions_total
                summary_totals['total_outstanding_deductions'] += outstanding_deductions_total
                summary_totals['total_attendance_deductions'] += attendance_deductions_total
                summary_totals['total_net_payable'] += Decimal(str(record.net_salary or 0))
                summary_totals['total_days_worked'] += record.days_worked or 0
                summary_totals['total_days_absent'] += record.days_absent or 0
                summary_totals['total_days_on_leave'] += record.days_on_leave or 0
                summary_totals['total_overtime_hours'] += Decimal(str(record.overtime_hours or 0))

            # Calculate deduction totals from line items
            deduction_totals = {}
            for record in payroll_records:
                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                
                deduction_line_item_types = deduction_line_item_types_for(month, year)

                if system_generated:
                    deduction_line_items = record.line_items_system_generated.filter(line_item_type__in=deduction_line_item_types)
                else:
                    deduction_line_items = record.line_items.filter(line_item_type__in=deduction_line_item_types)
                for item in deduction_line_items:
                    deduction_type = item.deduction_type.deduction_name if item.deduction_type else item.description
                    if deduction_type not in deduction_totals:
                        deduction_totals[deduction_type] = Decimal('0')
                    deduction_totals[deduction_type] += Decimal(item.amount)
            
            # Convert Decimal to float for JSON serialization
            summary_totals_formatted = {
                'total_employees': summary_totals['total_employees'],
                'total_gross_salary': float(summary_totals['total_gross_salary']),
                'total_base_salary': float(summary_totals['total_base_salary']),
                'total_allowances': float(summary_totals['total_allowances']),
                'total_remaining_amount': float(summary_totals['total_remaining_amount']),
                'total_deductions': float(summary_totals['total_deductions']),
                'total_regular_deductions': float(summary_totals['total_regular_deductions']),
                'total_outstanding_deductions': float(summary_totals['total_outstanding_deductions']),
                'total_attendance_deductions': float(summary_totals['total_attendance_deductions']),
                'total_net_salary': float(summary_totals['total_net_payable']),
                'total_days_worked': summary_totals['total_days_worked'],
                'total_days_absent': summary_totals['total_days_absent'],
                'total_days_on_leave': summary_totals['total_days_on_leave'],
                'total_deductions_without_tax': float(summary_totals['total_deductions'] - summary_totals['total_tax_deducted']),
                'deduction_totals': {k: float(v) for k, v in deduction_totals.items()}
            }

            if export_settings['include_bonuses']:
                summary_totals_formatted['total_bonuses'] = float(summary_totals['total_bonuses'])
            if export_settings['include_overtime']:
                summary_totals_formatted['total_overtime'] = float(summary_totals['total_overtime'])
                summary_totals_formatted['total_overtime_hours'] = float(summary_totals['total_overtime_hours'])
                summary_totals_formatted['total_overtime_amount'] = float(summary_totals['total_overtime'])
            if export_settings['tax_calculation_enabled']:
                summary_totals_formatted['total_tax_deductions'] = float(summary_totals['total_tax_deducted'])
            if export_settings['include_loans']:
                summary_totals_formatted['total_loan_deductions'] = float(summary_totals['total_loan_deductions'])
            if export_settings['include_advances']:
                summary_totals_formatted['total_advance_deductions'] = float(summary_totals['total_advance_deductions'])
            
            # Get additional metadata
            metadata = {
                'filters_applied': {
                    'company_id': company_id,
                    'location_ids': location_ids if location_ids and location_ids[0] else [],
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'total_records': len(employee_data)
            }
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'employee_records': employee_data,
                'summary_totals': summary_totals_formatted
            }
            
            # Log successful retrieval
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_run_info_success',
                changes={
                    'records_retrieved': len(employee_data),
                    'summary_totals': summary_totals_formatted,
                    'filters_applied': metadata['filters_applied']
                }
            )
            
            # Prepare export data
            export_data = []
            for record in employee_data:
                row_data = {
                    'Employee ID': record['employee_id'],
                    'Employee Name': record['employee_name'],
                    'Company': record['company']['name'],
                    'Location': record['location']['name'],
                    'Department': record['department']['name'],
                    'Designation': record['designation']['title'],
                    'Pay Period': record['payroll_run']['pay_period']['name'],
                    'Payroll Run': record['payroll_run']['name'],
                    'Base Salary': record['salary_breakdown']['base_salary'],
                    'Total Allowances': record['salary_breakdown']['total_allowances'],
                    'Total Remaining Amount': record['salary_breakdown']['total_remaining_amount'],
                    'Gross Salary': record['salary_breakdown']['gross_salary'],
                    'Total Regular Deductions': record['salary_breakdown']['regular_deductions'],
                    'Outstanding Deductions': record['salary_breakdown']['outstanding_deductions'],
                    'Attendance Deductions': record['salary_breakdown']['attendance_deductions'],
                    'Total Deductions': record['salary_breakdown']['total_deductions'],
                    'Net Salary': record['salary_breakdown']['net_salary'],
                    'Total Days in Month': record['attendance_info']['total_days_in_month'],
                    'Total Working Days': record['attendance_info']['total_working_days'],
                    'Days Worked': record['attendance_info']['days_worked'],
                    'Days Present': record['attendance_info']['days_present'],
                    'Days Late': record['attendance_info']['days_late'],
                    'Days Half Day': record['attendance_info']['days_half_day'],
                    'Days Absent': record['attendance_info']['days_absent'],
                    'Days on Leave': record['attendance_info']['days_on_leave'],
                    'Overtime Hours': record['attendance_info']['overtime_hours'],
                    'Is Paid': 'Yes' if record['payment_info']['is_paid'] else 'No',
                    'Payment Date': record['payment_info']['payment_date'] or '',
                    'Created At': record['created_at'],
                    'Bank Name': record['bank_name'],
                    'Account Number': record['account_number'],
                }
                if export_settings['include_overtime']:
                    row_data['Total Overtime Amount'] = record['salary_breakdown']['total_overtime']
                if export_settings['include_bonuses']:
                    row_data['Total Bonuses'] = record['salary_breakdown']['total_bonuses']
                if export_settings['tax_calculation_enabled']:
                    row_data['Tax Deductions'] = record['salary_breakdown']['tax_deductions']
                if export_settings['include_loans']:
                    row_data['Loan Deductions'] = record['salary_breakdown']['loan_deductions']
                if export_settings['include_advances']:
                    row_data['Advance Deductions'] = record['salary_breakdown']['advance_deductions']
                export_data.append(row_data)

            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')

            # Prepare comprehensive report data
            comprehensive_data = {
                'employee_records': response_data['employee_records'],
                'summary_totals': response_data['summary_totals'],
                'metadata': response_data['metadata'],
                'export_settings': export_settings,
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}'
            }
            
            if system_generated:
                filename_base = f"{comprehensive_data['company'].replace(' ', '_')}_Payroll_Run_Disbursement_Report_System_Generated_{comprehensive_data['payroll_name']}_export_{timestamp}"
            else:
                filename_base = f"{comprehensive_data['company'].replace(' ', '_')}_Payroll_Run_Disbursement_Report_{comprehensive_data['payroll_name']}_export_{timestamp}"

            # Add location-wise analysis
            location_analysis = {}
            location_groups = {}
            for record in employee_data:
                location = record['location']['name'] or 'Unknown'
                if location not in location_groups:
                    location_groups[location] = []
                location_groups[location].append(record)

            for location_name, location_records in location_groups.items():
                location_analysis[location_name] = {
                    'total_employees': len(location_records),
                    'total_gross_salary': sum(r['salary_breakdown']['gross_salary'] for r in location_records),
                    'total_deductions': sum(r['salary_breakdown']['total_deductions'] for r in location_records),
                    'total_net_salary': sum(r['salary_breakdown']['net_salary'] for r in location_records),
                    'total_tax_deductions': sum(r['salary_breakdown']['tax_deductions'] for r in location_records),
                    'total_allowances': sum(r['salary_breakdown']['total_allowances'] for r in location_records),
                    'total_overtime': sum(r['salary_breakdown']['total_overtime'] for r in location_records),
                    'total_bonuses': sum(r['salary_breakdown']['total_bonuses'] for r in location_records),
                    'employees': location_records
                }

            comprehensive_data['location_analysis'] = location_analysis

            # Export based on format
            if export_format == 'excel':
                return PayrollRunExportUtils._export_main_report_excel(comprehensive_data, filename_base)
            elif export_format == 'pdf':
                return PayrollRunExportUtils._export_main_report_pdf(request,comprehensive_data, filename_base)
            
        except Exception as e:
            # Log failure
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_run_info_failed',
                changes={
                    'error': str(e),
                    'filters_applied': {
                        'company_id': request.query_params.get('company'),
                        'location_ids': request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else [],
                        'payroll_run_id': request.query_params.get('payroll_run'),
                        'start_date': request.query_params.get('start_date'),
                        'end_date': request.query_params.get('end_date'),
                        'status_filter': request.query_params.get('status'),
                        'employee_id': request.query_params.get('employee_id'),
                        'department_id': request.query_params.get('department'),
                    }
                }
            )
            
            return Response(
                {"error": f"Failed to retrieve payroll run information: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
            
    @require_permission(['payroll-run-management'],['export','export-system-generated','excel_export'])
    @action(detail=False, methods=['get'])
    def export_location_reports(self, request):
        """
        Get location-wise payroll summary for a specified company
        
        Query Parameters:
        - company: Company ID (required)
        - locations: Comma-separated location IDs (optional - if empty, all accessible locations will be used)
        - payroll_run: Payroll run ID (required for export)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - include_inactive_locations: Include locations with no payroll data (default: false)
        - type: Export format (csv, excel, pdf) (optional)
        - system_generated: Use system generated records (default: false)
        """
        
        try:
            # Get query parameters
            company_id = request.query_params.get('company')
            location_ids_raw = self.request.query_params.getlist('location_ids') or self.request.query_params.getlist('location_ids[]')
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')
            include_inactive_locations = request.query_params.get('include_inactive_locations', 'false').lower() == 'true'
            export_format = request.query_params.get('type', '').lower()
            system_generated = request.query_params.get('system_generated', 'false').lower() == 'true'

            if not location_ids_raw:
                single_val = self.request.query_params.get('location_ids') or self.request.query_params.get('location_ids[]')
                if single_val:
                    location_ids_raw = [single_val]

            location_ids = []
            for val in location_ids_raw:
                if val:
                    parts = str(val).split(',')
                    for p in parts:
                        p_stripped = p.strip()
                        if p_stripped:
                            location_ids.append(p_stripped)

            # Validate export format if provided
            if export_format and export_format not in ['csv', 'excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'csv', 'excel', or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate required parameters
            if not company_id:
                return Response(
                    {"error": "company parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # For export, payroll_run is required
            if export_format and not payroll_run_id:
                return Response(
                    {"error": "payroll_run parameter is required for export"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Log the request
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='location_wise_payroll_summary',
                changes={
                    'company_id': company_id,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'include_inactive_locations': include_inactive_locations,
                    'export_format': export_format,
                    'system_generated': system_generated
                }
            )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate company access
            try:
                company = Company.objects.get(id=company_id)
                if company not in companies:
                    return Response(
                        {"error": "You don't have access to this company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Determine target locations
            accessible_location_ids = [loc.id for loc in user_locations if loc.company_id == int(company_id)]
            
            if location_ids and location_ids[0]:
                try:
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    for loc_id in location_ids:
                        if loc_id not in accessible_location_ids:
                            location = CompanyLocation.objects.get(id=loc_id)
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    target_location_ids = location_ids
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs provided"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            else:
                target_location_ids = accessible_location_ids

            company_locations = CompanyLocation.objects.filter(
                company=company,
                id__in=target_location_ids
            ).order_by('name')
            
            if not company_locations.exists():
                return Response(
                    {"error": "No accessible locations found for this company"},
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Build payroll records query
            query = Q(employee__employee_company=company)
            query &= Q(
                employee__in=EmployeeBasicInformation.objects.annotate(
                    effective_location=Coalesce(
                        'employee_salary_location',
                        'employee_working_location'
                    )
                ).filter(
                    effective_location__in=company_locations
                )
            )
            
            # Filter by specific payroll run if provided
            payroll_run = None
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id, company=company)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found for this company"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by payroll run status if provided
            if status_filter:
                query &= Q(payroll_run__status=status_filter)
            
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
            
            # Get payroll records
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'payroll_run',
                    'payroll_run__pay_period'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'payroll_run',
                    'payroll_run__pay_period'
                )

            payroll_settings = PayrollSettings.objects.filter(company=company).first()

            # Determine export settings
            if payroll_run:
                export_settings = {
                    'include_overtime': payroll_run.include_overtime,
                    'include_bonuses': payroll_run.include_bonuses,
                    'include_loans': payroll_run.include_loans,
                    'include_advances': payroll_run.include_advances,
                    'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
                }
            else:
                export_settings = {
                    'include_overtime': True,
                    'include_bonuses': True,
                    'include_loans': True,
                    'include_advances': True,
                    'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
                }

            # Calculate location summaries
            location_summaries = {}
            all_deduction_types = set()
            all_allowance_types = set()

            for record in payroll_records:
                # Determine effective location
                effective_location = payroll_location(record.employee)
                
                if not effective_location:
                    continue
                    
                location_id = effective_location.id
                location_name = effective_location.name
                
                if location_id not in location_summaries:
                    location_summaries[location_id] = {
                        'location_id': location_id,
                        'location_name': location_name,
                        'location_type': effective_location.get_location_type_display(),
                        'total_employees': set(),
                        'total_gross_salary': Decimal('0.00'),
                        'total_base_salary': Decimal('0.00'),
                        'total_allowances': Decimal('0.00'),
                        'total_bonuses': Decimal('0.00'),
                        'total_overtime': Decimal('0.00'),
                        'total_deductions': Decimal('0.00'),
                        'total_tax_deductions': Decimal('0.00'),
                        'total_loan_deductions': Decimal('0.00'),
                        'total_advance_deductions': Decimal('0.00'),
                        'total_regular_deductions': Decimal('0.00'),
                        'total_attendance_deductions': Decimal('0.00'),
                        'total_outstanding_deductions': Decimal('0.00'),
                        'net_payable_salary': Decimal('0.00'),
                        'total_days_worked': 0,
                        'total_days_absent': 0,
                        'total_days_on_leave': 0,
                        'total_overtime_hours': Decimal('0.00'),
                        'total_records': 0,
                        'allowance_breakdown': {},
                        'deduction_breakdown': {}
                    }
                
                # Add employee to set (for distinct count)
                location_summaries[location_id]['total_employees'].add(record.employee.employee_id)
                
                # Sum regular fields
                location_summaries[location_id]['total_gross_salary'] += Decimal(str(record.gross_salary or 0))
                location_summaries[location_id]['total_base_salary'] += Decimal(str(record.base_salary or 0))
                location_summaries[location_id]['total_allowances'] += Decimal(str(record.total_allowances or 0))
                location_summaries[location_id]['total_deductions'] += Decimal(str(record.total_deductions or 0))
                location_summaries[location_id]['net_payable_salary'] += Decimal(str(record.net_salary or 0))
                location_summaries[location_id]['total_days_worked'] += record.days_worked or 0
                location_summaries[location_id]['total_days_absent'] += record.days_absent or 0
                location_summaries[location_id]['total_days_on_leave'] += record.days_on_leave or 0
                location_summaries[location_id]['total_overtime_hours'] += Decimal(str(record.overtime_hours or 0))
                location_summaries[location_id]['total_records'] += 1
                
                # Sum JSON field values - Allowances
                if record.allowances:
                    for key, value in record.allowances.items():
                        try:
                            all_allowance_types.add(key)
                            if key not in location_summaries[location_id]['allowance_breakdown']:
                                location_summaries[location_id]['allowance_breakdown'][key] = Decimal('0.00')
                            location_summaries[location_id]['allowance_breakdown'][key] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Bonuses
                if export_settings['include_bonuses'] and record.bonuses:
                    for key, value in record.bonuses.items():
                        try:
                            location_summaries[location_id]['total_bonuses'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Overtime
                if export_settings['include_overtime'] and record.overtime:
                    for key, value in record.overtime.items():
                        try:
                            location_summaries[location_id]['total_overtime'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Regular deductions
                if record.regular_deductions:
                    for key, value in record.regular_deductions.items():
                        try:
                            all_deduction_types.add(key)
                            location_summaries[location_id]['total_regular_deductions'] += Decimal(str(value))
                            if key not in location_summaries[location_id]['deduction_breakdown']:
                                location_summaries[location_id]['deduction_breakdown'][key] = Decimal('0.00')
                            location_summaries[location_id]['deduction_breakdown'][key] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Tax deductions
                if export_settings['tax_calculation_enabled'] and record.tax_deductions:
                    for key, value in record.tax_deductions.items():
                        try:
                            location_summaries[location_id]['total_tax_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Loan deductions
                if export_settings['include_loans'] and record.loan_deductions:
                    for key, value in record.loan_deductions.items():
                        try:
                            location_summaries[location_id]['total_loan_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Advance deductions
                if export_settings['include_advances'] and record.advance_deductions:
                    for key, value in record.advance_deductions.items():
                        try:
                            location_summaries[location_id]['total_advance_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Attendance deductions
                if record.attendance_deductions:
                    for key, value in record.attendance_deductions.items():
                        try:
                            location_summaries[location_id]['total_attendance_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Outstanding deductions
                if record.outstanding_deductions:
                    for key, value in record.outstanding_deductions.items():
                        try:
                            location_summaries[location_id]['total_outstanding_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue

            # Convert sets to counts
            location_summaries_list = []
            for location_id, summary in location_summaries.items():
                summary['total_employees'] = len(summary['total_employees'])
                location_summaries_list.append(summary)

            # Sort by location name
            location_summaries_list.sort(key=lambda x: x['location_name'])

            # Check if data was found
            if not location_summaries_list:
                return Response(
                    {"error": "No payroll data found for any location with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Handle export if format specified
            if export_format:
                if not payroll_run:
                    return Response(
                        {"error": "Payroll run is required for export"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Calculate company totals
                company_totals = {
                    'total_employees': sum(loc['total_employees'] for loc in location_summaries_list),
                    'total_gross_salary': sum(loc['total_gross_salary'] for loc in location_summaries_list),
                    'total_base_salary': sum(loc['total_base_salary'] for loc in location_summaries_list),
                    'total_allowances': sum(loc['total_allowances'] for loc in location_summaries_list),
                    'total_bonuses': sum(loc['total_bonuses'] for loc in location_summaries_list),
                    'total_overtime': sum(loc['total_overtime'] for loc in location_summaries_list),
                    'total_deductions': sum(loc['total_deductions'] for loc in location_summaries_list),
                    'total_tax_deductions': sum(loc['total_tax_deductions'] for loc in location_summaries_list),
                    'total_loan_deductions': sum(loc['total_loan_deductions'] for loc in location_summaries_list),
                    'total_advance_deductions': sum(loc['total_advance_deductions'] for loc in location_summaries_list),
                    'total_regular_deductions': sum(loc['total_regular_deductions'] for loc in location_summaries_list),
                    'total_attendance_deductions': sum(loc['total_attendance_deductions'] for loc in location_summaries_list),
                    'total_outstanding_deductions': sum(loc['total_outstanding_deductions'] for loc in location_summaries_list),
                    'net_payable_salary': sum(loc['net_payable_salary'] for loc in location_summaries_list),
                    'total_overtime_hours': sum(loc['total_overtime_hours'] for loc in location_summaries_list),
                    'company': company.name,
                    'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}',
                    'total_days_in_the_month': (payroll_run.pay_period.end_date - payroll_run.pay_period.start_date).days + 1,
                    'location_list_names': ', '.join([loc['location_name'] for loc in location_summaries_list]),
                    'export_settings': export_settings,
                    'all_deduction_types': sorted(list(all_deduction_types)),
                    'all_allowance_types': sorted(list(all_allowance_types))
                }

                # Generate filename
                timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
                if system_generated:
                    filename_base = f"{company.name.replace(' ', '_')}_Location_Wise_Report_System_Generated_{payroll_run.pay_period.start_date.strftime('%B')}_{payroll_run.pay_period.end_date.year}_{timestamp}"
                else:
                    filename_base = f"{company.name.replace(' ', '_')}_Location_Wise_Report_{payroll_run.pay_period.start_date.strftime('%B')}_{payroll_run.pay_period.end_date.year}_{timestamp}"

                # Log successful export
                self.log_action(
                    request=request,
                    action='EXPORT',
                    model_name='PayrollRecord',
                    record_id='location_wise_export_success',
                    changes={
                        'export_format': export_format,
                        'locations_exported': len(location_summaries_list),
                        'filename': filename_base,
                    }
                )

                # Export based on format
                if export_format == 'excel':
                    return PayrollRunExportUtils._export_location_excel(
                        location_summaries_list, 
                        filename_base, 
                        company_totals
                    )
                elif export_format == 'pdf':
                    return PayrollRunExportUtils._export_location_pdf(
                        request,
                        location_summaries_list, 
                        filename_base, 
                        company_totals
                    )

            # Return JSON response if no export format specified
            # Prepare location data for JSON response
            location_data = []
            company_totals_formatted = {
                'total_employees': 0,
                'total_gross_salary': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'net_payable_salary': Decimal('0.00'),
            }
            
            for summary in location_summaries_list:
                location_record = {
                    'location_id': summary['location_id'],
                    'location_name': summary['location_name'],
                    'location_type': summary['location_type'],
                    'has_payroll_data': True,
                    'payroll_summary': {
                        'total_employees': summary['total_employees'],
                        'total_gross_salary': float(summary['total_gross_salary']),
                        'total_base_salary': float(summary['total_base_salary']),
                        'total_allowances': float(summary['total_allowances']),
                        'total_deductions': float(summary['total_deductions']),
                        'net_payable_salary': float(summary['net_payable_salary']),
                        'total_days_worked': summary['total_days_worked'],
                        'total_days_absent': summary['total_days_absent'],
                        'total_days_on_leave': summary['total_days_on_leave'],
                        'total_payroll_records': summary['total_records']
                    }
                }
                
                # Conditionally add fields
                if export_settings['include_bonuses']:
                    location_record['payroll_summary']['total_bonuses'] = float(summary['total_bonuses'])
                if export_settings['include_overtime']:
                    location_record['payroll_summary']['total_overtime'] = float(summary['total_overtime'])
                    location_record['payroll_summary']['total_overtime_hours'] = float(summary['total_overtime_hours'])
                if export_settings['tax_calculation_enabled']:
                    location_record['payroll_summary']['total_tax_deductions'] = float(summary['total_tax_deductions'])
                if export_settings['include_loans']:
                    location_record['payroll_summary']['total_loan_deductions'] = float(summary['total_loan_deductions'])
                if export_settings['include_advances']:
                    location_record['payroll_summary']['total_advance_deductions'] = float(summary['total_advance_deductions'])
                
                location_data.append(location_record)
                
                # Add to company totals
                company_totals_formatted['total_employees'] += summary['total_employees']
                company_totals_formatted['total_gross_salary'] += summary['total_gross_salary']
                company_totals_formatted['total_deductions'] += summary['total_deductions']
                company_totals_formatted['net_payable_salary'] += summary['net_payable_salary']
            
            # Convert Decimal to float
            company_totals_formatted = {
                'total_employees': company_totals_formatted['total_employees'],
                'total_gross_salary': float(company_totals_formatted['total_gross_salary']),
                'total_deductions': float(company_totals_formatted['total_deductions']),
                'net_payable_salary': float(company_totals_formatted['net_payable_salary']),
            }
            
            metadata = {
                'company': {
                    'id': company.id,
                    'name': company.name,
                },
                'filters_applied': {
                    'company_id': company_id,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'total_locations_processed': len(location_data)
            }
            
            response_data = {
                'success': True,
                'metadata': metadata,
                'company_totals': company_totals_formatted,
                'location_summaries': location_data,
            }
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            # Log failure
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='location_wise_payroll_summary_failed',
                changes={
                    'error': str(e),
                }
            )
            
            import traceback
            traceback.print_exc()
            
            return Response(
                {"error": f"Failed to retrieve location-wise payroll summary: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['payroll-run-management'],['export','export-system-generated','excel_export'])
    @action(detail=False, methods=['get'])
    def get_tax_report_by_location(self, request):
        """
        Generate tax report showing tax deductions by location and payroll run for a company
        
        Query Parameters:
        - company: Company ID (required)
        - locations: Comma-separated location IDs (optional)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - employee_id: Specific employee ID (optional)
        - department: Department ID filter (optional)
        - min_tax_amount: Minimum tax amount filter (optional)
        - export_format: excel, pdf (optional)
        - include_zero_tax: Include employees with zero tax (true/false, default: false)
        """
        
        try:
            # Get query parameters
            company_id = request.query_params.get('company')
            location_ids_raw = self.request.query_params.getlist('location_ids') or self.request.query_params.getlist('location_ids[]')
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')
            employee_id = request.query_params.get('employee_id')
            department_id = request.query_params.get('department')
            min_tax_amount = request.query_params.get('min_tax_amount')
            include_zero_tax = request.query_params.get('include_zero_tax', 'false').lower() == 'true'
            export_format = request.query_params.get('export_format', 'excel').lower()
            system_generated = request.query_params.get('system_generated',False)

            if not location_ids_raw:
                single_val = self.request.query_params.get('location_ids') or self.request.query_params.get('location_ids[]')
                if single_val:
                    location_ids_raw = [single_val]

            location_ids = []
            for val in location_ids_raw:
                if val:
                    parts = str(val).split(',')
                    for p in parts:
                        p_stripped = p.strip()
                        if p_stripped:
                            location_ids.append(p_stripped)

            if system_generated == 'false':
                system_generated = False
            else:
                system_generated = True

            if export_format not in ['excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate required parameters
            if not company_id:
                return Response(
                    {"error": "company parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Log the request
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='tax_report_by_location',
                changes={
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'min_tax_amount': min_tax_amount,
                    'include_zero_tax': include_zero_tax,
                    'export_format': export_format,
                }
            )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate company access
            try:
                company = Company.objects.get(id=company_id)
                if company not in companies:
                    return Response(
                        {"error": "You don't have access to this company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get accessible locations for the company
            accessible_location_ids = [loc.id for loc in user_locations if loc.company_id == int(company_id)]
            
            if location_ids and location_ids[0]:  # Specific locations requested
                try:
                    # Convert to integers and filter
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    # Check if user has access to these locations
                    for loc_id in location_ids:
                        if loc_id not in accessible_location_ids:
                            location = CompanyLocation.objects.get(id=loc_id)
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    target_locations = CompanyLocation.objects.filter(
                        company=company,
                        id__in=location_ids
                    )
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            else:
                # All accessible locations for the company
                target_locations = CompanyLocation.objects.filter(
                    company=company,
                    id__in=accessible_location_ids
                )
            
            if not target_locations.exists():
                return Response(
                    {"error": "No accessible locations found for this company"},
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Build payroll records query
            query = Q(employee__employee_company=company)
            # query &= Q(employee__employee_working_location__in=target_locations)
            query &= Q(employee__in=EmployeeBasicInformation.objects.annotate(
                    effective_location=Coalesce(
                        'employee_salary_location',
                        'employee_working_location'
                    )
                    ).filter(
                    effective_location__in=target_locations
                    )
                )
            
            # Filter by specific payroll run if provided
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id, company=company)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found for this company"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by payroll run status if provided
            if status_filter:
                query &= Q(payroll_run__status=status_filter)
            
            # Filter by specific employee if provided
            if employee_id:
                query &= Q(employee__employee_id=employee_id)
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by minimum tax amount if provided
            if min_tax_amount:
                try:
                    min_amount = Decimal(min_tax_amount)
                    query &= Q(tax_deductions__gte=min_amount)
                except (ValueError, InvalidOperation):
                    return Response(
                        {"error": "Invalid min_tax_amount format"},
                        status=status.HTTP_400_BAD_REQUEST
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
            
            # Get payroll records with tax deductions
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items_system_generated'
                ).order_by(
                    'employee__employee_working_location__name',
                    'payroll_run__pay_period__start_date',
                    'payroll_run__run_name',
                    'employee__employee_id'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items'
                ).order_by(
                    'employee__employee_working_location__name',
                    'payroll_run__pay_period__start_date',
                    'payroll_run__run_name',
                    'employee__employee_id'
                )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No tax deduction records found with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Group data by location and payroll run
            location_tax_data = {}
            
            # Initialize company totals
            company_totals = {
                'total_employees_with_tax': 0,
                'total_tax_deducted': Decimal('0.00'),
                'total_payroll_runs': set(),
                'total_locations': set(),
                'total_records': 0
            }
            
            # Process each payroll record
            name_of_locations = set()
            for record in payroll_records:
                monthly_tax = record.tax_deductions.get('Monthly Tax', 0) if isinstance(record.tax_deductions, dict) else record.tax_deductions
                if not include_zero_tax and (monthly_tax is None or monthly_tax <= 0):
                    continue
                location_id = record.employee.employee_working_location.id
                location_name = record.employee.employee_working_location.name
                name_of_locations.add(location_name)
                payroll_run_id = record.payroll_run.id
                payroll_run_name = record.payroll_run.run_name
                
                # Initialize location if not exists
                if location_id not in location_tax_data:
                    location_tax_data[location_id] = {
                        'location_info': {
                            'id': location_id,
                            'name': location_name,
                            'type': record.employee.employee_working_location.get_location_type_display(),
                            'address': f"{record.employee.employee_working_location.address_line1}, {record.employee.employee_working_location.city}, {record.employee.employee_working_location.country}"
                        },
                        'payroll_runs': {},
                        'location_totals': {
                            'total_employees_with_tax': set(),
                            'total_tax_deducted': Decimal('0.00'),
                            'total_payroll_runs': set(),
                            'total_records': 0
                        }
                    }
                
                # Initialize payroll run if not exists
                if payroll_run_id not in location_tax_data[location_id]['payroll_runs']:
                    location_tax_data[location_id]['payroll_runs'][payroll_run_id] = {
                        'payroll_run_info': {
                            'id': payroll_run_id,
                            'name': payroll_run_name,
                            'status': record.payroll_run.status,
                            'pay_period': {
                                'id': record.payroll_run.pay_period.id if record.payroll_run.pay_period else None,
                                'name': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                                'start_date': record.payroll_run.pay_period.start_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                                'end_date': record.payroll_run.pay_period.end_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                                'payment_date': record.payroll_run.pay_period.payment_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else ''
                            }
                        },
                        'employees': [],
                        'payroll_run_totals': {
                            'total_employees_with_tax': 0,
                            'total_tax_deducted': Decimal('0.00'),
                            'total_records': 0
                        }
                    }
                
                # Get detailed tax breakdown from line items
                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                if system_generated:
                    tax_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-TAX-{month}-{year}')
                else:
                    tax_line_items = record.line_items.filter(line_item_type=f'MONTHLY-TAX-{month}-{year}')
                tax_breakdown = []
                
                for tax_item in tax_line_items:
                    tax_detail = {
                        'description': tax_item.description,
                        'amount': float(tax_item.amount),
                        'deduction_type': tax_item.deduction_type.deduction_name if tax_item.deduction_type else 'Tax Deduction'
                    }
                    tax_breakdown.append(tax_detail)
                
                # If no line items found, treat all tax_deductions as income tax
                if not tax_breakdown and record.tax_deductions['Monthly Tax'] > 0:
                    tax_breakdown.append({
                        'description': 'Income Tax',
                        'amount': float(record.tax_deductions),
                        'deduction_type': 'Income Tax'
                    })
                
                # Employee information
                employee_name = f"{record.employee.employee_full_name()}"

                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                employee_tax_record = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': employee_name,
                    'bank_name': bank_name, 
                    'account_number': account_number,
                    'department': {
                        'id': record.employee.employee_department.id if record.employee.employee_department else None,
                        'name': record.employee.employee_department.name if record.employee.employee_department else ''
                    },
                    'designation': {
                        'id': record.employee.employee_designation.id if record.employee.employee_designation else None,
                        'title': record.employee.employee_designation.title if record.employee.employee_designation else ''
                    },
                    'tax_details': {
                        'total_tax_deducted': float(record.tax_deductions['Monthly Tax'] or 0),
                        'tax_breakdown': tax_breakdown
                    },
                    'payment_info': {
                        'is_paid': record.is_paid,
                        'payment_date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else None
                    },
                    'record_info': {
                        'created_at': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                        'payroll_record_id': record.id
                    }
                }
                
                # Add employee to payroll run
                location_tax_data[location_id]['payroll_runs'][payroll_run_id]['employees'].append(employee_tax_record)
                
                # Update payroll run totals
                run_totals = location_tax_data[location_id]['payroll_runs'][payroll_run_id]['payroll_run_totals']
                run_totals['total_employees_with_tax'] += 1
                run_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions['Monthly Tax'] or 0))
                run_totals['total_records'] += 1
                
                # Update location totals
                loc_totals = location_tax_data[location_id]['location_totals']
                loc_totals['total_employees_with_tax'].add(record.employee.employee_id)
                loc_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions['Monthly Tax'] or 0))
                loc_totals['total_payroll_runs'].add(payroll_run_id)
                loc_totals['total_records'] += 1
                
                # Update company totals
                company_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions['Monthly Tax'] or 0))
                company_totals['total_payroll_runs'].add(payroll_run_id)
                company_totals['total_locations'].add(location_id)
                company_totals['total_records'] += 1
            
            # Convert sets to counts and format data for response
            formatted_location_data = []
            unique_employees_company_wide = set()
            
            for location_id, location_data in location_tax_data.items():
                # Convert payroll runs dict to list and format
                formatted_payroll_runs = []
                for run_id, run_data in location_data['payroll_runs'].items():
                    # Format payroll run totals
                    run_totals = run_data['payroll_run_totals']
                    formatted_run_totals = {
                        'total_employees_with_tax': run_totals['total_employees_with_tax'],
                        'total_tax_deducted': float(run_totals['total_tax_deducted']),
                        'total_records': run_totals['total_records']
                    }
                    
                    formatted_payroll_runs.append({
                        'payroll_run_info': run_data['payroll_run_info'],
                        'employees': run_data['employees'],
                        'payroll_run_totals': formatted_run_totals
                    })
                
                # Format location totals
                loc_totals = location_data['location_totals']
                unique_employees_company_wide.update(loc_totals['total_employees_with_tax'])
                
                formatted_location_totals = {
                    'total_employees_with_tax': len(loc_totals['total_employees_with_tax']),
                    'total_tax_deducted': float(loc_totals['total_tax_deducted']),
                    'total_payroll_runs': len(loc_totals['total_payroll_runs']),
                    'total_records': loc_totals['total_records']
                }
                
                formatted_location_data.append({
                    'location_info': location_data['location_info'],
                    'payroll_runs': formatted_payroll_runs,
                    'location_totals': formatted_location_totals
                })
            
            # Format company totals
            company_totals['total_employees_with_tax'] = len(unique_employees_company_wide)
            
            formatted_company_totals = {
                'total_employees_with_tax': company_totals['total_employees_with_tax'],
                'total_tax_deducted': float(company_totals['total_tax_deducted']),
                'total_payroll_runs': len(company_totals['total_payroll_runs']),
                'total_locations': len(company_totals['total_locations']),
                'total_records': company_totals['total_records']
            }
            
            # Get additional metadata
            metadata = {
                'company': {
                    'id': company.id,
                    'name': company.name,
                    'short_name': company.short_name or ''
                },
                'filters_applied': {
                    'company_id': company_id,
                    'location_ids': location_ids if location_ids and location_ids[0] else [],
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'min_tax_amount': min_tax_amount,
                    'include_zero_tax': include_zero_tax,
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'report_type': 'Tax Deduction Report by Location and Payroll Run'
            }
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'company_totals': formatted_company_totals,
                'locations': formatted_location_data,
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}'
            }
            payroll_export = PayrollRunExportUtils(request = request)
            # Handle export formats if requested
            if export_format in ['excel', 'pdf']:
                return payroll_export._export_tax_report(response_data, export_format, company.name,list(name_of_locations),system_generated,include_zero_tax)
            
            # Log successful retrieval
            self.log_action(
                request=request,
                action='read',
                model_name='PayrollRecord',
                record_id='tax_report_by_location_success',
                changes={
                    'company_id': company_id,
                    'locations_processed': len(formatted_location_data),
                    'company_totals': formatted_company_totals,
                    'filters_applied': metadata['filters_applied']
                }
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            
            # Log failure
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='tax_report_by_location_failed',
                changes={
                    'error': str(e),
                    'filters_applied': {
                        'company_id': request.query_params.get('company'),
                        'location_ids': request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else [],
                        'payroll_run_id': request.query_params.get('payroll_run'),
                        'start_date': request.query_params.get('start_date'),
                        'end_date': request.query_params.get('end_date'),
                        'status_filter': request.query_params.get('status'),
                        'employee_id': request.query_params.get('employee_id'),
                        'department_id': request.query_params.get('department'),
                        'min_tax_amount': request.query_params.get('min_tax_amount'),
                        'include_zero_tax': request.query_params.get('include_zero_tax')
                    }
                }
            )
            
            return Response(
                {"error": f"Failed to generate tax report: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-run-management'],['export','export-system-generated','excel_export'])
    @action(detail=False, methods=['get'])
    def compare_payroll_runs(self, request):
        """
        Compare payroll runs against a base run to show changes, movements, and trends
        Base run is the reference point - all comparisons show changes FROM base TO comparison runs
        """
        
        def sum_json_field(json_field):
            """Helper function to sum values from JSON field"""
            if not json_field:
                return Decimal('0.00')
            total = Decimal('0.00')
            for key, value in json_field.items():
                try:
                    total += Decimal(str(value))
                except (ValueError, TypeError):
                    continue
            return total
        
        try:
            # Get query parameters
            base_payroll_run_id = request.query_params.get('base_payroll_run')
            comparison_run_ids = request.query_params.get('comparison_runs', '').split(',') if request.query_params.get('comparison_runs') else []
            export_format = request.query_params.get('export_format', '').lower()
            system_generated = request.query_params.get('system_generated', 'false').lower() == 'true'
            
            # Validate required parameters
            if not base_payroll_run_id:
                return Response(
                    {"error": "base_payroll_run parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not comparison_run_ids or not comparison_run_ids[0]:
                return Response(
                    {"error": "comparison_runs parameter is required (at least one comparison run)"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Get and validate base payroll run
            try:
                base_run = PayrollRun.objects.select_related('company', 'pay_period').get(id=base_payroll_run_id)
                if base_run.company not in companies:
                    return Response(
                        {"error": "You don't have access to the base payroll run's company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except PayrollRun.DoesNotExist:
                return Response(
                    {"error": "Base payroll run not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get and validate comparison payroll runs
            try:
                comparison_run_ids = [int(rid) for rid in comparison_run_ids if rid.strip()]
                comparison_runs = PayrollRun.objects.select_related('company', 'pay_period').filter(
                    id__in=comparison_run_ids
                )
                
                for run in comparison_runs:
                    if run.company not in companies:
                        return Response(
                            {"error": f"You don't have access to payroll run: {run.run_name}"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                
                if len(comparison_runs) != len(comparison_run_ids):
                    return Response(
                        {"error": "Some comparison payroll runs were not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                    
            except (ValueError, PayrollRun.DoesNotExist):
                return Response(
                    {"error": "Invalid comparison payroll run IDs"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            company = base_run.company
            
            # Get export settings from base run
            payroll_settings = PayrollSettings.objects.filter(company=company).first()
            export_settings = {
                'include_overtime': base_run.include_overtime,
                'include_bonuses': base_run.include_bonuses,
                'include_loans': base_run.include_loans,
                'include_advances': base_run.include_advances,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
            }
            
            # Get payroll records for all runs
            all_run_ids = [base_run.id] + comparison_run_ids
            
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(
                    payroll_run_id__in=all_run_ids
                ).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(
                    payroll_run_id__in=all_run_ids
                ).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_salary_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found for the specified runs"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Organize data by payroll run
            run_data = {}
            for record in payroll_records:
                run_id = record.payroll_run.id
                if run_id not in run_data:
                    run_data[run_id] = {
                        'run_info': record.payroll_run,
                        'employees': {},
                        'totals': {
                            'total_employees': 0,
                            'total_gross_salary': Decimal('0.00'),
                            'total_net_salary': Decimal('0.00'),
                            'total_base_salary': Decimal('0.00'),
                            'total_deductions': Decimal('0.00'),
                            'total_tax_deductions': Decimal('0.00'),
                            'total_allowances': Decimal('0.00'),
                            'total_bonuses': Decimal('0.00'),
                            'total_overtime': Decimal('0.00'),
                            'total_loan_deductions': Decimal('0.00'),
                            'total_advance_deductions': Decimal('0.00'),
                            'total_regular_deductions': Decimal('0.00')
                        }
                    }
                
                # Store employee data with proper JSON field handling
                emp_id = record.employee.employee_id
                run_data[run_id]['employees'][emp_id] = {
                    'record': record,
                    'employee_info': {
                        'id': record.employee.employee_id,
                        'name': f"{record.employee.employee_full_name()}",
                        'department': record.employee.employee_department.name if record.employee.employee_department else '',
                        'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                        'location': record.employee.employee_working_location.name if record.employee.employee_working_location else ''
                    },
                    'salary_data': {
                        'gross_salary': record.gross_salary or Decimal('0.00'),
                        'net_salary': record.net_salary or Decimal('0.00'),
                        'base_salary': record.base_salary or Decimal('0.00'),
                        'total_deductions': record.total_deductions or Decimal('0.00'),
                        'tax_deductions': sum_json_field(record.tax_deductions),
                        'total_allowances': sum_json_field(record.allowances),
                        'total_bonuses': sum_json_field(record.bonuses),
                        'total_overtime': sum_json_field(record.overtime),
                        'loan_deductions': sum_json_field(record.loan_deductions),
                        'advance_deductions': sum_json_field(record.advance_deductions),
                        'regular_deductions': sum_json_field(record.regular_deductions)
                    }
                }
                
                # Update run totals with proper JSON field summing
                totals = run_data[run_id]['totals']
                totals['total_employees'] += 1
                totals['total_gross_salary'] += record.gross_salary or Decimal('0.00')
                totals['total_net_salary'] += record.net_salary or Decimal('0.00')
                totals['total_base_salary'] += record.base_salary or Decimal('0.00')
                totals['total_deductions'] += record.total_deductions or Decimal('0.00')
                totals['total_allowances'] += sum_json_field(record.allowances)
                totals['total_tax_deductions'] += sum_json_field(record.tax_deductions)
                totals['total_bonuses'] += sum_json_field(record.bonuses)
                totals['total_overtime'] += sum_json_field(record.overtime)
                totals['total_loan_deductions'] += sum_json_field(record.loan_deductions)
                totals['total_advance_deductions'] += sum_json_field(record.advance_deductions)
                totals['total_regular_deductions'] += sum_json_field(record.regular_deductions)
            
            # Base run data (reference point)
            base_run_data = run_data[base_run.id]
            base_employees = set(base_run_data['employees'].keys())
            
            # Initialize response structure
            comparison_results = {
                'base_run': {
                    'id': base_run.id,
                    'name': base_run.run_name,
                    'pay_period': base_run.pay_period.period_name if base_run.pay_period else '',
                    'status': base_run.status,
                    'totals': {k: float(v) if isinstance(v, Decimal) else v for k, v in base_run_data['totals'].items()}
                },
                'comparisons': []
            }
            
            # Process each comparison run against base
            for comp_run in comparison_runs:
                comp_run_data = run_data[comp_run.id]
                comp_employees = set(comp_run_data['employees'].keys())
                
                # Identify employee movements (relative to base)
                employees_left = base_employees - comp_employees  # In base but not in comparison
                employees_joined = comp_employees - base_employees  # In comparison but not in base
                employees_retained = base_employees & comp_employees  # In both
                
                # Calculate aggregate changes
                base_totals = base_run_data['totals']
                comp_totals = comp_run_data['totals']
                
                changes = {
                    'employee_count_change': comp_totals['total_employees'] - base_totals['total_employees'],
                    'gross_salary_change': float(comp_totals['total_gross_salary'] - base_totals['total_gross_salary']),
                    'net_salary_change': float(comp_totals['total_net_salary'] - base_totals['total_net_salary']),
                    'base_salary_change': float(comp_totals['total_base_salary'] - base_totals['total_base_salary']),
                    'allowances_change': float(comp_totals['total_allowances'] - base_totals['total_allowances']),
                    'deductions_change': float(comp_totals['total_deductions'] - base_totals['total_deductions']),
                    'gross_salary_pct_change': round((float(comp_totals['total_gross_salary'] - base_totals['total_gross_salary']) / float(base_totals['total_gross_salary']) * 100) if base_totals['total_gross_salary'] > 0 else 0, 2),
                    'net_salary_pct_change': round((float(comp_totals['total_net_salary'] - base_totals['total_net_salary']) / float(base_totals['total_net_salary']) * 100) if base_totals['total_net_salary'] > 0 else 0, 2)
                }
                
                # Conditionally add changes
                if export_settings['include_overtime']:
                    changes['overtime_change'] = float(comp_totals['total_overtime'] - base_totals['total_overtime'])
                if export_settings['include_bonuses']:
                    changes['bonuses_change'] = float(comp_totals['total_bonuses'] - base_totals['total_bonuses'])
                if export_settings['tax_calculation_enabled']:
                    changes['tax_deductions_change'] = float(comp_totals['total_tax_deductions'] - base_totals['total_tax_deductions'])
                if export_settings['include_loans']:
                    changes['loan_deductions_change'] = float(comp_totals['total_loan_deductions'] - base_totals['total_loan_deductions'])
                if export_settings['include_advances']:
                    changes['advance_deductions_change'] = float(comp_totals['total_advance_deductions'] - base_totals['total_advance_deductions'])
                
                # Build employees who left details
                employees_left_details = []
                left_total_cost = Decimal('0.00')
                
                for emp_id in employees_left:
                    emp_details = base_run_data['employees'][emp_id]
                    record = emp_details['record']
                    
                    try:
                        bank_info = record.employee.employeebankinformation
                        bank_name = bank_info.bank_name or "Not Available"
                        account_number = bank_info.account_number or "Not Available"
                    except:
                        bank_name = "Not Available"
                        account_number = "Not Available"
                    
                    employees_left_details.append({
                        'employee_id': emp_id,
                        'employee_name': emp_details['employee_info']['name'],
                        'department': emp_details['employee_info']['department'],
                        'designation': emp_details['employee_info']['designation'],
                        'location': emp_details['employee_info']['location'],
                        'bank_name': bank_name,
                        'account_number': account_number,
                        'base_run_salary': {k: float(v) if isinstance(v, Decimal) else v for k, v in emp_details['salary_data'].items()},
                        'salary_breakdown': {
                            'base_salary': float(record.base_salary or 0),
                            'allowances': record.allowances or {},
                            'overtime': record.overtime or {} if export_settings['include_overtime'] else {},
                            'bonuses': record.bonuses or {} if export_settings['include_bonuses'] else {},
                            'regular_deductions': record.regular_deductions or {},
                            'tax_deductions': record.tax_deductions or {} if export_settings['tax_calculation_enabled'] else {},
                            'loan_deductions': record.loan_deductions or {} if export_settings['include_loans'] else {},
                            'advance_deductions': record.advance_deductions or {} if export_settings['include_advances'] else {}
                        }
                    })
                    left_total_cost += emp_details['salary_data']['net_salary']
                
                # Build employees who joined details
                employees_joined_details = []
                joined_total_cost = Decimal('0.00')
                
                for emp_id in employees_joined:
                    emp_details = comp_run_data['employees'][emp_id]
                    record = emp_details['record']
                    
                    try:
                        bank_info = record.employee.employeebankinformation
                        bank_name = bank_info.bank_name or "Not Available"
                        account_number = bank_info.account_number or "Not Available"
                    except:
                        bank_name = "Not Available"
                        account_number = "Not Available"
                    
                    employees_joined_details.append({
                        'employee_id': emp_id,
                        'employee_name': emp_details['employee_info']['name'],
                        'department': emp_details['employee_info']['department'],
                        'designation': emp_details['employee_info']['designation'],
                        'location': emp_details['employee_info']['location'],
                        'bank_name': bank_name,
                        'account_number': account_number,
                        'comparison_run_salary': {k: float(v) if isinstance(v, Decimal) else v for k, v in emp_details['salary_data'].items()},
                        'salary_breakdown': {
                            'base_salary': float(record.base_salary or 0),
                            'allowances': record.allowances or {},
                            'overtime': record.overtime or {} if export_settings['include_overtime'] else {},
                            'bonuses': record.bonuses or {} if export_settings['include_bonuses'] else {},
                            'regular_deductions': record.regular_deductions or {},
                            'tax_deductions': record.tax_deductions or {} if export_settings['tax_calculation_enabled'] else {},
                            'loan_deductions': record.loan_deductions or {} if export_settings['include_loans'] else {},
                            'advance_deductions': record.advance_deductions or {} if export_settings['include_advances'] else {}
                        }
                    })
                    joined_total_cost += emp_details['salary_data']['net_salary']
                
                # Build retained employees with salary changes
                employees_retained_details = []
                total_salary_increases = Decimal('0.00')
                total_salary_decreases = Decimal('0.00')
                count_increases = 0
                count_decreases = 0
                count_no_change = 0
                
                for emp_id in employees_retained:
                    base_emp = base_run_data['employees'][emp_id]
                    comp_emp = comp_run_data['employees'][emp_id]
                    
                    base_net = base_emp['salary_data']['net_salary']
                    comp_net = comp_emp['salary_data']['net_salary']
                    
                    salary_change = comp_net - base_net
                    pct_change = (float(salary_change) / float(base_net) * 100) if base_net > 0 else 0
                    
                    if salary_change > 0:
                        count_increases += 1
                        total_salary_increases += salary_change
                    elif salary_change < 0:
                        count_decreases += 1
                        total_salary_decreases += abs(salary_change)
                    else:
                        count_no_change += 1
                    
                    employees_retained_details.append({
                        'employee_id': emp_id,
                        'employee_name': base_emp['employee_info']['name'],
                        'department': base_emp['employee_info']['department'],
                        'designation': base_emp['employee_info']['designation'],
                        'location': base_emp['employee_info']['location'],
                        'base_run_salary': {k: float(v) if isinstance(v, Decimal) else v for k, v in base_emp['salary_data'].items()},
                        'comparison_run_salary': {k: float(v) if isinstance(v, Decimal) else v for k, v in comp_emp['salary_data'].items()},
                        'changes': {
                            'net_salary_change': float(salary_change),
                            'net_salary_pct_change': round(pct_change, 2),
                            'gross_salary_change': float(comp_emp['salary_data']['gross_salary'] - base_emp['salary_data']['gross_salary']),
                            'base_salary_change': float(comp_emp['salary_data']['base_salary'] - base_emp['salary_data']['base_salary']),
                            'allowances_change': float(comp_emp['salary_data']['total_allowances'] - base_emp['salary_data']['total_allowances']),
                            'deductions_change': float(comp_emp['salary_data']['total_deductions'] - base_emp['salary_data']['total_deductions'])
                        }
                    })
                
                # Build comparison result
                comparison_result = {
                    'comparison_run': {
                        'id': comp_run.id,
                        'name': comp_run.run_name,
                        'pay_period': comp_run.pay_period.period_name if comp_run.pay_period else '',
                        'status': comp_run.status,
                        'totals': {k: float(v) if isinstance(v, Decimal) else v for k, v in comp_totals.items()}
                    },
                    'changes_from_base': changes,
                    'employee_movements': {
                        'summary': {
                            'employees_left_count': len(employees_left),
                            'employees_joined_count': len(employees_joined),
                            'employees_retained_count': len(employees_retained),
                            'turnover_rate': round((len(employees_left) + len(employees_joined)) / len(base_employees) * 100, 2) if base_employees else 0,
                            'employees_left_cost': float(left_total_cost),
                            'employees_joined_cost': float(joined_total_cost),
                            'net_movement_cost_impact': float(joined_total_cost - left_total_cost)
                        },
                        'employees_left': employees_left_details,
                        'employees_joined': employees_joined_details
                    },
                    'salary_changes': {
                        'summary': {
                            'employees_with_increases': count_increases,
                            'employees_with_decreases': count_decreases,
                            'employees_no_change': count_no_change,
                            'average_increase_amount': float(total_salary_increases / count_increases) if count_increases > 0 else 0,
                            'average_decrease_amount': float(total_salary_decreases / count_decreases) if count_decreases > 0 else 0,
                            'total_increase_amount': float(total_salary_increases),
                            'total_decrease_amount': float(total_salary_decreases)
                        },
                        'employee_details': employees_retained_details
                    }
                }
                
                comparison_results['comparisons'].append(comparison_result)
            
            # Prepare metadata
            metadata = {
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'analysis_parameters': {
                    'base_payroll_run_id': base_payroll_run_id,
                    'comparison_run_ids': comparison_run_ids,
                    'system_generated': system_generated
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'total_comparisons': len(comparison_runs)
            }
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'export_settings': export_settings,
                'comparison_analysis': comparison_results
            }
            
            # Handle export formats if requested
            if export_format in ['excel', 'pdf']:
                payroll_export = PayrollRunExportUtils(request=request)
                return payroll_export._export_comparison_report(response_data, export_format, company.name, system_generated)
            
            # Log successful analysis
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_comparison_success',
                changes={
                    'base_run_id': base_payroll_run_id,
                    'comparison_runs': comparison_run_ids,
                    'total_comparisons': len(comparison_runs)
                }
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            
            return Response(
                {"error": f"Failed to generate payroll comparison analysis: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['employee-list'],['export','excel_export'])
    @action(detail=False, methods=['get'])
    def export_payroll_doc(self, request):
        """Export individual payroll statements as PDF or Excel files"""
        return self._export_payroll_doc(request)

    def _export_payroll_doc(self, request):
        """Inner logic for exporting individual payroll statements as PDF or Excel files.

        Kept as a standalone method so it can be reused from other viewsets
        (e.g. the employee viewset via ``EmployeeUtils``) without changing the
        business logic or the response.
        """
        try:
            # Get parameters
            month = request.query_params.get('month')
            year = request.query_params.get('year')
            company_id = request.query_params.get('company')
            location_id = request.query_params.get('location')
            department_id = request.query_params.get('department')
            employee_id = request.query_params.get('employee_id')
            payroll_run_id = request.query_params.get('payroll_run_id')
            file_format = request.query_params.get('file_format', 'pdf')
            
            # Validate required parameters
            if not all([month, year, company_id]):
                return Response(
                    {"error": "month, year, and company parameters are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if file_format not in ['pdf', 'excel']:
                return Response(
                    {"error": "file_format must be either 'pdf' or 'excel'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                month = int(month)
                year = int(year)
                if month < 1 or month > 12:
                    raise ValueError()
            except ValueError:
                return Response(
                    {"error": "Invalid month or year format"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate company access
            try:
                company = Company.objects.get(id=company_id)
                if company not in companies:
                    return Response(
                        {"error": "You don't have access to this company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            if payroll_run_id:
                # If payroll_run_id is provided, filter by specific run
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id, company=company,status__in=['FINALIZED','PAID'])
                    query = Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            else:
                # Otherwise, filter by month/year (may return multiple runs)
                query = Q(
                    payroll_run__company=company,
                    payroll_run__pay_period__start_date__year=year,
                    payroll_run__pay_period__start_date__month=month,
                    payroll_run__status='PAID'
                )
            
            # Filter by location if provided
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                    if location not in user_locations:
                        return Response(
                            {"error": "You don't have access to this location"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    # The payroll location (salary, else working) — the rule the run, the
                    # records sheet, the bank advice and every other payroll export group
                    # by. Filtering these documents on the working location instead put a
                    # transferred employee's payslip under the site they stand at rather
                    # than the one paying them, so the same person appeared under two
                    # locations depending on which document you printed.
                    query &= payroll_location_q([location])
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"error": "Location not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by employee if provided
            if employee_id:
                query &= Q(employee__employee_id=employee_id)
            
            # Get payroll records
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'payroll_run',
                'payroll_run__pay_period'
            )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found for the specified criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            def extract_json_field_items(json_field):
                """Convert JSONField dict to list of {description, amount} items"""
                if not json_field:
                    return []
                
                items = []
                for key, value in json_field.items():
                    items.append({
                        'description': key,
                        'amount': value
                    })
                return items
            
            def get_attendance_data(record):
                """Extract attendance data from payroll record"""
                return {
                    'present_days': record.days_present or 0,
                    'late_days': record.days_late or 0,
                    'half_days': record.days_half_day or 0,
                    'absent_days': record.days_absent or 0,
                    'leave_days': record.days_on_leave or 0,
                    'casual_leave': 0,  # You may need to add these fields to the model
                    'sick_leave': 0,
                    'deduction_days': 0,
                }
            
            def generate_pdf_payroll(context):
                """Generate PDF payroll statement with simple, clean design"""
                from reportlab.lib.pagesizes import letter, A4
                from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
                import requests
                from PIL import Image as PILImage
                from reportlab.lib.styles import getSampleStyleSheet
                from reportlab.lib import colors
                from reportlab.lib.units import inch
                import io
                
                buffer = io.BytesIO()
                doc = SimpleDocTemplate(buffer, pagesize=A4, 
                                    rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=50)
                
                elements = []

                if context.get('company_logo'):
                    try:
                        logo_path = context['company_logo']
                        if logo_path.startswith('http'):
                            response = requests.get(logo_path)
                            response.raise_for_status()
                            img_buffer = io.BytesIO(response.content)
                            logo = Image(img_buffer, width=90, height=90)
                        else:
                            logo = Image(logo_path, width=90, height=90)
                        logo.hAlign = 'LEFT'
                    except Exception as e:
                        print(f"Logo loading failed: {e}")
                        logo = Spacer(1, 60)
                else:
                    logo = Spacer(1, 60)

                # Load Nexora logo
                nexora_logo = NumberedCanvas.get_nexora_logo(width=50,height=50)

                # Company Header with logos on both sides
                from reportlab.lib.styles import ParagraphStyle
                from reportlab.lib.enums import TA_CENTER

                title_style = ParagraphStyle(
                    'CustomTitle',
                    fontSize=16,
                    alignment=TA_CENTER,
                    textColor=colors.black,
                    fontName='Helvetica-Bold'
                )

                company_name = Paragraph(context['company_name'], title_style)

                # Create header table with logo, title, and nexora logo
                header_table = Table(
                    [[logo, company_name, nexora_logo]],
                    colWidths=[90, doc.width - 180, 90]
                )
                header_table.setStyle(TableStyle([
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
                    ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
                    ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                    ('BACKGROUND', (1, 0), (1, 0), colors.white),
                    ('LEFTPADDING', (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ('TOPPADDING', (0, 0), (-1, -1), 12),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
                    ('GRID', (1, 0), (1, 0), 1, colors.white),
                ]))
                elements.append(header_table)
                
                # Title
                title_data = [[f"Salary Calculation Sheet for {context['month_year']}"]]
                title_table = Table(title_data, colWidths=[7.5*inch])
                title_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                elements.append(title_table)
                
                # Employee Information
                emp_data = [
                    ['ID No', ':', context['employee_id']],
                    ['Name of Employee', ':', context['employee_name']],
                    ['Designation', ':', context['designation']],
                ]
                
                emp_table = Table(emp_data, colWidths=[2.5*inch, 0.3*inch, 4.7*inch])
                emp_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(emp_table)
                
                # Leave Information
                leave_data = [
                    ['Casual Leave', str(context['attendance'].get('casual_leave', 0))],
                    ['Sick Leave', str(context['attendance'].get('sick_leave', 0))],
                    ['Absent /Non duty days', str(context['attendance']['absent_days'])],
                    ['Annual Leave', str(context['attendance']['leave_days'])],
                    ['Deduction Day', str(context['attendance'].get('deduction_days', 0))],
                ]
                
                leave_table = Table(leave_data, colWidths=[5.5*inch, 2*inch])
                leave_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(leave_table)
                
                # Salary & Allowances Header
                sal_header_data = [['Gross Salary & Allowances', f"{float(context['gross_salary']):,.0f}"]]
                sal_header_table = Table(sal_header_data, colWidths=[5.5*inch, 2*inch])
                sal_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(sal_header_table)
                
                # Particulars Header
                particulars_header_data = [['Particulars', 'Amount BDT']]
                particulars_header_table = Table(particulars_header_data, colWidths=[5.5*inch, 2*inch])
                particulars_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(particulars_header_table)
                
                # Salary details
                sal_data = []
                
                # Base salary
                sal_data.append(['Base Salary', f"{float(context['base_salary']):,.0f}"])
                
                # Allowances, Overtime, Bonuses
                for item in context['allowances'] + context['overtime'] + context['bonuses'] + context['tax_refunds']:
                    sal_data.append([item['description'], f"{float(item['amount']):,.0f}"])
                
                if sal_data:
                    sal_table = Table(sal_data, colWidths=[5.5*inch, 2*inch])
                    sal_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(sal_table)
                
                # Total Salary row
                total_sal_data = [['Total Salary', f"{float(context['gross_salary']):,.0f}"]]
                total_sal_table = Table(total_sal_data, colWidths=[5.5*inch, 2*inch])
                total_sal_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(total_sal_table)
                
                # Deductions Header
                deduction_header_data = [['Deduction', 'Amount BDT']]
                deduction_header_table = Table(deduction_header_data, colWidths=[5.5*inch, 2*inch])
                deduction_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(deduction_header_table)
                
                # Deduction details
                ded_data = []
                
                # All deduction types
                for item in (context['regular_deductions'] + context['tax_deductions'] + 
                            context['loan_deductions'] + context['advance_deductions'] + 
                            context['attendance_deductions'] + context['outstanding_deductions']):
                    ded_data.append([item['description'], f"{float(item['amount']):,.0f}"])
                
                if ded_data:
                    ded_table = Table(ded_data, colWidths=[5.5*inch, 2*inch])
                    ded_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(ded_table)
                
                # Total Deduction row
                total_ded_data = [['Total Deduction', f"{float(context['total_deductions']):,.0f}"]]
                total_ded_table = Table(total_ded_data, colWidths=[5.5*inch, 2*inch])
                total_ded_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(total_ded_table)
                
                # Net Payment
                net_data = [['Net Payment', f"{float(context['net_salary']):,.0f}"]]
                net_table = Table(net_data, colWidths=[5.5*inch, 2*inch])
                net_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                ]))
                elements.append(net_table)
                
                # Build PDF
                doc.build(elements,canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
                
                buffer.seek(0)
                return buffer.getvalue()
            
            def generate_excel_payroll(context):
                import openpyxl
                from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
                from openpyxl.utils import get_column_letter
                
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Payroll Statement"
                
                # Define styles
                title_font = Font(bold=True, size=16, color="FFFFFF")
                header_font = Font(bold=True, size=12, color="000000")
                bold_font = Font(bold=True, size=10)
                normal_font = Font(size=10)
                
                # Colors
                blue_fill = PatternFill(start_color="3366CC", end_color="3366CC", fill_type="solid")
                gray_fill = PatternFill(start_color="E6E6E6", end_color="E6E6E6", fill_type="solid")
                
                # Borders
                border = Border(
                    left=Side(style='thin', color='000000'),
                    right=Side(style='thin', color='000000'),
                    top=Side(style='thin', color='000000'),
                    bottom=Side(style='thin', color='000000')
                )
                
                # Alignments
                center_align = Alignment(horizontal='center', vertical='center')
                left_align = Alignment(horizontal='left', vertical='center')
                right_align = Alignment(horizontal='right', vertical='center')
                
                row = 2
                
                # Company Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = context['company_name']
                ws[f'B{row}'].font = title_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = blue_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Title
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = f"Salary Calculation Sheet for {context['month_year']}"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 2
                
                # Employee Information
                employee_info = [
                    ('ID No:', context['employee_id']),
                    ('Name of Employee:', context['employee_name']),
                    ('Designation:', context['designation']),
                    ('Department:', context['department']),
                    ('Bank Name:', context['bank_name']),
                    ('Account No:', context['account_number'])
                ]
                
                for label, value in employee_info:
                    ws[f'B{row}'] = label
                    ws[f'B{row}'].font = bold_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = value
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = left_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                row += 1

                # Attendance Summary Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = "Attendance Summary"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Attendance data
                attendance_data = [
                    ('Present Days:', context['attendance']['present_days']),
                    ('Late Days:', context['attendance']['late_days']),
                    ('Half Days:', context['attendance']['half_days']),
                    ('Absent Days:', context['attendance']['absent_days']),
                    ('Leave Days:', context['attendance']['leave_days']),
                    ('Total Working Days:', context['total_working_days'])
                ]
                
                for label, value in attendance_data:
                    ws[f'B{row}'] = label
                    ws[f'B{row}'].font = bold_font if 'Total' in label else normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = str(value)
                    ws[f'C{row}'].font = bold_font if 'Total' in label else normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                row += 1
                
                # Salary Components Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = "Salary Components"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Particulars Header
                ws[f'B{row}'] = "Particulars"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = "Amount (BDT)"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = center_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 1
                
                # Base Salary
                ws[f'B{row}'] = "Base Salary"
                ws[f'B{row}'].font = normal_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['base_salary'])
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 1
                
                # All earning components
                for item in context['allowances'] + context['overtime'] + context['bonuses'] + context['tax_refunds']:
                    ws[f'B{row}'] = item['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(item['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    ws[f'C{row}'].number_format = '#,##0.00'
                    row += 1
                
                # Gross Salary
                ws[f'B{row}'] = "Gross Salary"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['gross_salary'])
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 2
                
                # Deductions Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = "Deductions"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Deductions column headers
                ws[f'B{row}'] = "Deductions"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = "Amount (BDT)"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = center_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 1
                
                # All deduction types
                for item in (context['regular_deductions'] + context['tax_deductions'] + 
                            context['loan_deductions'] + context['advance_deductions'] + 
                            context['attendance_deductions'] + context['outstanding_deductions']):
                    ws[f'B{row}'] = item['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(item['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    ws[f'C{row}'].number_format = '#,##0.00'
                    row += 1
                
                # Total Deductions
                ws[f'B{row}'] = "Total Deductions"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['total_deductions'])
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 2
                
                # Net Payment
                ws[f'B{row}'] = "Net Payment"
                ws[f'B{row}'].font = Font(bold=True, size=14)
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['net_salary'])
                ws[f'C{row}'].font = Font(bold=True, size=14)
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 5
                
                # HR Signature
                ws[f'C{row}'] = "HR Department"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = left_align
                ws[f'C{row}'].border = Border(top=Side(style='thin', color='000000'))
                row += 1
                
                ws[f'C{row}'] = context['hr_signature']
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = left_align
                row += 1
                
                ws[f'C{row}'] = str(context['hr_name']) if context['hr_name'] else ''
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = left_align
                
                # Set column widths
                ws.column_dimensions['A'].width = 2
                ws.column_dimensions['B'].width = 35
                ws.column_dimensions['C'].width = 18
                ws.column_dimensions['D'].width = 2
                
                return wb
            
            # Get HR designation
            # Designation has no direct department link, so resolve the HR
            # designation via employees assigned to the "HR & Admin" department.
            hr_designation = Designation.objects.filter(
                company=company,
                employeebasicinformation__employee_department__name='HR & Admin',
            ).order_by('-designation_weight').distinct().first()
            
            # Process records
            if len(payroll_records) == 1:
                # Single employee
                record = payroll_records.first()
                
                # Get bank details
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                # Get HR name
                hr_name = ""
                if hr_designation:
                    hr_employee = EmployeeBasicInformation.objects.filter(
                        employee_designation=hr_designation
                    ).first()
                    if hr_employee:
                        hr_name = hr_employee.employee_full_name()
                
                # Build context
                context = {
                    'company_name': company.name,
                    'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                    'month_year': record.payroll_run.pay_period.period_name,
                    'employee_id': record.employee.employee_id,
                    'employee_name': f"{record.employee.employee_full_name()}",
                    'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'bank_name': bank_name,
                    'account_number': account_number,
                    'attendance': get_attendance_data(record),
                    'allowances': extract_json_field_items(record.allowances),
                    'overtime': extract_json_field_items(record.overtime),
                    'bonuses': extract_json_field_items(record.bonuses),
                    'tax_refunds': extract_json_field_items(record.remaining_amount_after_company_tax_policy),
                    'base_salary': record.base_salary,
                    'gross_salary': record.gross_salary,
                    'regular_deductions': extract_json_field_items(record.regular_deductions),
                    'tax_deductions': extract_json_field_items(record.tax_deductions),
                    'loan_deductions': extract_json_field_items(record.loan_deductions),
                    'advance_deductions': extract_json_field_items(record.advance_deductions),
                    'attendance_deductions': extract_json_field_items(record.attendance_deductions),
                    'outstanding_deductions': extract_json_field_items(record.outstanding_deductions),
                    'total_deductions': record.total_deductions,
                    'net_salary': record.net_salary,
                    'total_working_days': record.total_working_days,
                    'days_worked': record.days_worked,
                    'days_absent': record.days_absent,
                    'days_on_leave': record.days_on_leave,
                    'hr_signature': hr_designation.title if hr_designation else '',
                    'hr_name': hr_name,
                }

                if file_format == 'pdf':
                    try:
                        pdf_content = generate_pdf_payroll(context)
                        response = HttpResponse(pdf_content, content_type='application/pdf')
                        filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.pdf"
                        response['Content-Disposition'] = f'attachment; filename="{filename}"'
                        return response
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate PDF: {str(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
                else:  # Excel
                    try:
                        wb = generate_excel_payroll(context)
                        response = HttpResponse(
                            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                        )
                        filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.xlsx"
                        response['Content-Disposition'] = f'attachment; filename="{filename}"'
                        wb.save(response)
                        return response
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate Excel: {str(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
            
            else:
                # Multiple employees - create ZIP
                import zipfile
                from io import BytesIO
                
                zip_buffer = BytesIO()
                
                with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                    for record in payroll_records:
                        # Get bank details
                        try:
                            bank_info = record.employee.employeebankinformation
                            bank_name = bank_info.bank_name or "Not Available"
                            account_number = bank_info.account_number or "Not Available"
                        except:
                            bank_name = "Not Available"
                            account_number = "Not Available"
                        
                        # Get HR name
                        hr_name = ""
                        if hr_designation:
                            hr_employee = EmployeeBasicInformation.objects.filter(
                                employee_designation=hr_designation
                            ).first()
                            if hr_employee:
                                hr_name = hr_employee.employee_full_name()
                        
                        # Build context
                        context = {
                            'company_name': company.name,
                            'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                            'month_year': record.payroll_run.pay_period.period_name,
                            'employee_id': record.employee.employee_id,
                            'employee_name': f"{record.employee.employee_full_name()}",
                            'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                            'department': record.employee.employee_department.name if record.employee.employee_department else '',
                            'bank_name': bank_name,
                            'account_number': account_number,
                            'attendance': get_attendance_data(record),
                            'allowances': extract_json_field_items(record.allowances),
                            'overtime': extract_json_field_items(record.overtime),
                            'bonuses': extract_json_field_items(record.bonuses),
                            'tax_refunds': extract_json_field_items(record.remaining_amount_after_company_tax_policy),
                            'base_salary': record.base_salary,
                            'gross_salary': record.gross_salary,
                            'regular_deductions': extract_json_field_items(record.regular_deductions),
                            'tax_deductions': extract_json_field_items(record.tax_deductions),
                            'loan_deductions': extract_json_field_items(record.loan_deductions),
                            'advance_deductions': extract_json_field_items(record.advance_deductions),
                            'attendance_deductions': extract_json_field_items(record.attendance_deductions),
                            'outstanding_deductions': extract_json_field_items(record.outstanding_deductions),
                            'total_deductions': record.total_deductions,
                            'net_salary': record.net_salary,
                            'total_working_days': record.total_working_days,
                            'days_worked': record.days_worked,
                            'days_absent': record.days_absent,
                            'days_on_leave': record.days_on_leave,
                            'hr_signature': hr_designation.title if hr_designation else '',
                            'hr_name': hr_name,
                        }
                        
                        if file_format == 'pdf':
                            try:
                                pdf_content = generate_pdf_payroll(context)
                                filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.pdf"
                                zip_file.writestr(filename, pdf_content)
                            except Exception as e:
                                continue
                        else:  # Excel
                            try:
                                wb = generate_excel_payroll(context)
                                excel_buffer = BytesIO()
                                wb.save(excel_buffer)
                                filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.xlsx"
                                zip_file.writestr(filename, excel_buffer.getvalue())
                            except Exception as e:
                                continue
                
                zip_buffer.seek(0)
                
                response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
                file_ext = 'pdf' if file_format == 'pdf' else 'xlsx'
                zip_filename = f"payroll_statements_{company.name.replace(' ', '_')}_{calendar.month_name[month]}_{year}_{file_ext}.zip"
                response['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
                
                return response
        
        except Exception as e:
            return Response(
                {"error": f"Failed to export payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['get'])
    def export_my_payroll_doc(self, request):
        """
        The caller's own payroll statement, as a PDF.

        The period may be named three ways, in this order of precedence:
        `payroll_run_id`, `pay_period_id`, or `month` + `year`. `pay_period_id`
        is what the workspace picker sends, because that is what
        `me.payslips` lists -- and listing periods that exist is why the picker
        cannot ask for a statement that was never produced. `month`/`year` is
        kept because older callers send it.

        PDF only. This is an employee's own personal document; the Excel branch
        was removed rather than left as an option.
        """
        try:
            # Get parameters
            month = request.query_params.get('month')
            year = request.query_params.get('year')
            payroll_run_id = request.query_params.get('payroll_run_id')
            pay_period_id = request.query_params.get('pay_period_id')
            file_format = (request.query_params.get('file_format') or 'pdf').lower()

            profile = request.user.employee_profile
            employee_id = profile.employee_id
            company = getattr(profile, 'employee_company', None)
            company_id = company.pk if company else None
            # `getattr`, not `.pk`: both fields are nullable on the model, and
            # dereferencing them unguarded turned "this employee has no working
            # location on file" into a 500 on their own payslip.
            location_id = getattr(profile.employee_working_location, 'pk', None)
            department_id = getattr(profile.employee_department, 'pk', None)

            if not company_id:
                return Response(
                    {"error": "Your employee profile has no company, so there is "
                              "no payroll to export. Please contact HR."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if file_format != 'pdf':
                return Response(
                    {"error": "Your payroll statement is available as PDF only."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            names_a_period = bool(payroll_run_id or pay_period_id)
            if not names_a_period and not all([month, year]):
                return Response(
                    {"error": "Name a period: pay_period_id, payroll_run_id, or "
                              "month and year."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if not names_a_period:
                try:
                    month = int(month)
                    year = int(year)
                    if month < 1 or month > 12:
                        raise ValueError()
                except ValueError:
                    return Response(
                        {"error": "Invalid month or year format"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate company access
            try:
                company = Company.objects.get(id=company_id)
                if company not in companies:
                    return Response(
                        {"error": "You don't have access to this company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            if payroll_run_id:
                # If payroll_run_id is provided, filter by specific run
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id, company=company)
                    query = Q(payroll_run=payroll_run)
                    period = payroll_run.pay_period
                    if period is not None:
                        month, year = period.start_date.month, period.start_date.year
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            elif pay_period_id:
                # Scoped to the caller's own company, so an id from elsewhere
                # resolves to nothing rather than to somebody else's period.
                try:
                    pay_period = PayPeriod.objects.get(id=pay_period_id, company=company)
                except (PayPeriod.DoesNotExist, ValueError):
                    return Response(
                        {"error": "Pay period not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                query = Q(payroll_run__pay_period=pay_period)
                month, year = pay_period.start_date.month, pay_period.start_date.year
            else:
                # Otherwise, filter by month/year (may return multiple runs)
                query = Q(
                    payroll_run__company=company,
                    payroll_run__pay_period__start_date__year=year,
                    payroll_run__pay_period__start_date__month=month
                )
            
            # Filter by location if provided
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                    if location not in user_locations:
                        return Response(
                            {"error": "You don't have access to this location"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    # The payroll location (salary, else working) — the rule the run, the
                    # records sheet, the bank advice and every other payroll export group
                    # by. Filtering these documents on the working location instead put a
                    # transferred employee's payslip under the site they stand at rather
                    # than the one paying them, so the same person appeared under two
                    # locations depending on which document you printed.
                    query &= payroll_location_q([location])
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"error": "Location not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by employee if provided
            if employee_id:
                query &= Q(employee__employee_id=employee_id)
            
            # Get payroll records
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'payroll_run',
                'payroll_run__pay_period'
            )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found for the specified criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            def extract_json_field_items(json_field):
                """Convert JSONField dict to list of {description, amount} items"""
                if not json_field:
                    return []
                
                items = []
                for key, value in json_field.items():
                    items.append({
                        'description': key,
                        'amount': value
                    })
                return items
            
            def calculate_json_field_total(json_field):
                """Calculate total from JSONField"""
                if not json_field:
                    return Decimal('0.00')
                
                total = Decimal('0.00')
                for value in json_field.values():
                    try:
                        total += Decimal(str(value))
                    except (ValueError, TypeError):
                        continue
                return total
            
            def get_attendance_data(record):
                """Extract attendance data from payroll record"""
                return {
                    'present_days': record.days_present or 0,
                    'late_days': record.days_late or 0,
                    'half_days': record.days_half_day or 0,
                    'absent_days': record.days_absent or 0,
                    'leave_days': record.days_on_leave or 0,
                    'casual_leave': 0,  # You may need to add these fields to the model
                    'sick_leave': 0,
                    'deduction_days': 0,
                }
            
            def generate_pdf_payroll(context):
                """Generate PDF payroll statement with simple, clean design"""
                from reportlab.lib.pagesizes import letter, A4
                from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
                import requests
                from PIL import Image as PILImage
                from reportlab.lib.styles import getSampleStyleSheet
                from reportlab.lib import colors
                from reportlab.lib.units import inch
                import io
                
                buffer = io.BytesIO()
                doc = SimpleDocTemplate(buffer, pagesize=A4, 
                                    rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=50)
                
                elements = []

                if context.get('company_logo'):
                    try:
                        logo_path = context['company_logo']
                        if logo_path.startswith('http'):
                            response = requests.get(logo_path)
                            response.raise_for_status()
                            img_buffer = io.BytesIO(response.content)
                            logo = Image(img_buffer, width=90, height=90)
                        else:
                            logo = Image(logo_path, width=90, height=90)
                        logo.hAlign = 'LEFT'
                    except Exception as e:
                        print(f"Logo loading failed: {e}")
                        logo = Spacer(1, 60)
                else:
                    logo = Spacer(1, 60)

                # Load Nexora logo
                nexora_logo = NumberedCanvas.get_nexora_logo(width=50,height=50)

                # Company Header with logos on both sides
                from reportlab.lib.styles import ParagraphStyle
                from reportlab.lib.enums import TA_CENTER

                title_style = ParagraphStyle(
                    'CustomTitle',
                    fontSize=16,
                    alignment=TA_CENTER,
                    textColor=colors.black,
                    fontName='Helvetica-Bold'
                )

                company_name = Paragraph(context['company_name'], title_style)

                # Create header table with logo, title, and nexora logo
                header_table = Table(
                    [[logo, company_name, nexora_logo]],
                    colWidths=[90, doc.width - 180, 90]
                )
                header_table.setStyle(TableStyle([
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
                    ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
                    ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                    ('BACKGROUND', (1, 0), (1, 0), colors.white),
                    ('LEFTPADDING', (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ('TOPPADDING', (0, 0), (-1, -1), 12),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
                    ('GRID', (1, 0), (1, 0), 1, colors.white),
                ]))
                elements.append(header_table)
                
                # Title
                title_data = [[f"Salary Calculation Sheet for {context['month_year']}"]]
                title_table = Table(title_data, colWidths=[7.5*inch])
                title_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                elements.append(title_table)
                
                # Employee Information
                emp_data = [
                    ['ID No', ':', context['employee_id']],
                    ['Name of Employee', ':', context['employee_name']],
                    ['Designation', ':', context['designation']],
                ]
                
                emp_table = Table(emp_data, colWidths=[2.5*inch, 0.3*inch, 4.7*inch])
                emp_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(emp_table)
                
                # Leave Information
                leave_data = [
                    ['Casual Leave', str(context['attendance'].get('casual_leave', 0))],
                    ['Sick Leave', str(context['attendance'].get('sick_leave', 0))],
                    ['Absent /Non duty days', str(context['attendance']['absent_days'])],
                    ['Annual Leave', str(context['attendance']['leave_days'])],
                    ['Deduction Day', str(context['attendance'].get('deduction_days', 0))],
                ]
                
                leave_table = Table(leave_data, colWidths=[5.5*inch, 2*inch])
                leave_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(leave_table)
                
                # Salary & Allowances Header
                sal_header_data = [['Gross Salary & Allowances', f"{float(context['gross_salary']):,.0f}"]]
                sal_header_table = Table(sal_header_data, colWidths=[5.5*inch, 2*inch])
                sal_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(sal_header_table)
                
                # Particulars Header
                particulars_header_data = [['Particulars', 'Amount BDT']]
                particulars_header_table = Table(particulars_header_data, colWidths=[5.5*inch, 2*inch])
                particulars_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(particulars_header_table)
                
                # Salary details
                sal_data = []
                
                # Base salary
                sal_data.append(['Base Salary', f"{float(context['base_salary']):,.0f}"])
                
                # Allowances, Overtime, Bonuses
                for item in context['allowances'] + context['overtime'] + context['bonuses'] + context['tax_refunds']:
                    sal_data.append([item['description'], f"{float(item['amount']):,.0f}"])
                
                if sal_data:
                    sal_table = Table(sal_data, colWidths=[5.5*inch, 2*inch])
                    sal_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(sal_table)
                
                # Total Salary row
                total_sal_data = [['Total Salary', f"{float(context['gross_salary']):,.0f}"]]
                total_sal_table = Table(total_sal_data, colWidths=[5.5*inch, 2*inch])
                total_sal_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(total_sal_table)
                
                # Deductions Header
                deduction_header_data = [['Deduction', 'Amount BDT']]
                deduction_header_table = Table(deduction_header_data, colWidths=[5.5*inch, 2*inch])
                deduction_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(deduction_header_table)
                
                # Deduction details
                ded_data = []
                
                # All deduction types
                for item in (context['regular_deductions'] + context['tax_deductions'] + 
                            context['loan_deductions'] + context['advance_deductions'] + 
                            context['attendance_deductions'] + context['outstanding_deductions']):
                    ded_data.append([item['description'], f"{float(item['amount']):,.0f}"])
                
                if ded_data:
                    ded_table = Table(ded_data, colWidths=[5.5*inch, 2*inch])
                    ded_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(ded_table)
                
                # Total Deduction row
                total_ded_data = [['Total Deduction', f"{float(context['total_deductions']):,.0f}"]]
                total_ded_table = Table(total_ded_data, colWidths=[5.5*inch, 2*inch])
                total_ded_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(total_ded_table)
                
                # Net Payment
                net_data = [['Net Payment', f"{float(context['net_salary']):,.0f}"]]
                net_table = Table(net_data, colWidths=[5.5*inch, 2*inch])
                net_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                ]))
                elements.append(net_table)
                
                # Build PDF
                doc.build(elements,canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
                
                buffer.seek(0)
                return buffer.getvalue()
            
            def generate_excel_payroll(context):
                import openpyxl
                from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
                from openpyxl.utils import get_column_letter
                
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Payroll Statement"
                
                # Define styles
                title_font = Font(bold=True, size=16, color="FFFFFF")
                header_font = Font(bold=True, size=12, color="000000")
                bold_font = Font(bold=True, size=10)
                normal_font = Font(size=10)
                
                # Colors
                blue_fill = PatternFill(start_color="3366CC", end_color="3366CC", fill_type="solid")
                gray_fill = PatternFill(start_color="E6E6E6", end_color="E6E6E6", fill_type="solid")
                
                # Borders
                border = Border(
                    left=Side(style='thin', color='000000'),
                    right=Side(style='thin', color='000000'),
                    top=Side(style='thin', color='000000'),
                    bottom=Side(style='thin', color='000000')
                )
                
                # Alignments
                center_align = Alignment(horizontal='center', vertical='center')
                left_align = Alignment(horizontal='left', vertical='center')
                right_align = Alignment(horizontal='right', vertical='center')
                
                row = 2
                
                # Company Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = context['company_name']
                ws[f'B{row}'].font = title_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = blue_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Title
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = f"Salary Calculation Sheet for {context['month_year']}"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 2
                
                # Employee Information
                employee_info = [
                    ('ID No:', context['employee_id']),
                    ('Name of Employee:', context['employee_name']),
                    ('Designation:', context['designation']),
                    ('Department:', context['department']),
                    ('Bank Name:', context['bank_name']),
                    ('Account No:', context['account_number'])
                ]
                
                for label, value in employee_info:
                    ws[f'B{row}'] = label
                    ws[f'B{row}'].font = bold_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = value
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = left_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                row += 1

                # Attendance Summary Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = "Attendance Summary"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Attendance data
                attendance_data = [
                    ('Present Days:', context['attendance']['present_days']),
                    ('Late Days:', context['attendance']['late_days']),
                    ('Half Days:', context['attendance']['half_days']),
                    ('Absent Days:', context['attendance']['absent_days']),
                    ('Leave Days:', context['attendance']['leave_days']),
                    ('Total Working Days:', context['total_working_days'])
                ]
                
                for label, value in attendance_data:
                    ws[f'B{row}'] = label
                    ws[f'B{row}'].font = bold_font if 'Total' in label else normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = str(value)
                    ws[f'C{row}'].font = bold_font if 'Total' in label else normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                row += 1
                
                # Salary Components Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = "Salary Components"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Particulars Header
                ws[f'B{row}'] = "Particulars"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = "Amount (BDT)"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = center_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 1
                
                # Base Salary
                ws[f'B{row}'] = "Base Salary"
                ws[f'B{row}'].font = normal_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['base_salary'])
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 1
                
                # All earning components
                for item in context['allowances'] + context['overtime'] + context['bonuses'] + context['tax_refunds']:
                    ws[f'B{row}'] = item['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(item['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    ws[f'C{row}'].number_format = '#,##0.00'
                    row += 1
                
                # Gross Salary
                ws[f'B{row}'] = "Gross Salary"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['gross_salary'])
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 2
                
                # Deductions Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = "Deductions"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Deductions column headers
                ws[f'B{row}'] = "Deductions"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = "Amount (BDT)"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = center_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 1
                
                # All deduction types
                for item in (context['regular_deductions'] + context['tax_deductions'] + 
                            context['loan_deductions'] + context['advance_deductions'] + 
                            context['attendance_deductions'] + context['outstanding_deductions']):
                    ws[f'B{row}'] = item['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(item['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    ws[f'C{row}'].number_format = '#,##0.00'
                    row += 1
                
                # Total Deductions
                ws[f'B{row}'] = "Total Deductions"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['total_deductions'])
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 2
                
                # Net Payment
                ws[f'B{row}'] = "Net Payment"
                ws[f'B{row}'].font = Font(bold=True, size=14)
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['net_salary'])
                ws[f'C{row}'].font = Font(bold=True, size=14)
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                ws[f'C{row}'].number_format = '#,##0.00'
                row += 5
                
                # HR Signature
                ws[f'C{row}'] = "HR Department"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = left_align
                ws[f'C{row}'].border = Border(top=Side(style='thin', color='000000'))
                row += 1
                
                ws[f'C{row}'] = context['hr_signature']
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = left_align
                row += 1
                
                ws[f'C{row}'] = str(context['hr_name']) if context['hr_name'] else ''
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = left_align
                
                # Set column widths
                ws.column_dimensions['A'].width = 2
                ws.column_dimensions['B'].width = 35
                ws.column_dimensions['C'].width = 18
                ws.column_dimensions['D'].width = 2
                
                return wb
            
            # Get HR designation
            # Designation has no direct department link, so resolve the HR
            # designation via employees assigned to the "HR & Admin" department.
            hr_designation = Designation.objects.filter(
                company=company,
                employeebasicinformation__employee_department__name='HR & Admin',
            ).order_by('-designation_weight').distinct().first()
            
            # Process records
            if len(payroll_records) == 1:
                # Single employee
                record = payroll_records.first()
                
                # Get bank details
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                # Get HR name
                hr_name = ""
                if hr_designation:
                    hr_employee = EmployeeBasicInformation.objects.filter(
                        employee_designation=hr_designation
                    ).first()
                    if hr_employee:
                        hr_name = hr_employee.employee_full_name()
                
                # Build context
                context = {
                    'company_name': company.name,
                    'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                    'month_year': record.payroll_run.pay_period.period_name,
                    'employee_id': record.employee.employee_id,
                    'employee_name': f"{record.employee.employee_full_name()}",
                    'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'bank_name': bank_name,
                    'account_number': account_number,
                    'attendance': get_attendance_data(record),
                    'allowances': extract_json_field_items(record.allowances),
                    'overtime': extract_json_field_items(record.overtime),
                    'bonuses': extract_json_field_items(record.bonuses),
                    'tax_refunds': extract_json_field_items(record.remaining_amount_after_company_tax_policy),
                    'base_salary': record.base_salary,
                    'gross_salary': record.gross_salary,
                    'regular_deductions': extract_json_field_items(record.regular_deductions),
                    'tax_deductions': extract_json_field_items(record.tax_deductions),
                    'loan_deductions': extract_json_field_items(record.loan_deductions),
                    'advance_deductions': extract_json_field_items(record.advance_deductions),
                    'attendance_deductions': extract_json_field_items(record.attendance_deductions),
                    'outstanding_deductions': extract_json_field_items(record.outstanding_deductions),
                    'total_deductions': record.total_deductions,
                    'net_salary': record.net_salary,
                    'total_working_days': record.total_working_days,
                    'days_worked': record.days_worked,
                    'days_absent': record.days_absent,
                    'days_on_leave': record.days_on_leave,
                    'hr_signature': hr_designation.title if hr_designation else '',
                    'hr_name': hr_name,
                }

                if file_format == 'pdf':
                    try:
                        pdf_content = generate_pdf_payroll(context)
                        response = HttpResponse(pdf_content, content_type='application/pdf')
                        filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.pdf"
                        response['Content-Disposition'] = f'attachment; filename="{filename}"'
                        return response
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate PDF: {str(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
                else:  # Excel
                    try:
                        wb = generate_excel_payroll(context)
                        response = HttpResponse(
                            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
                        )
                        filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.xlsx"
                        response['Content-Disposition'] = f'attachment; filename="{filename}"'
                        wb.save(response)
                        return response
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate Excel: {str(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
            
            else:
                # Multiple employees - create ZIP
                import zipfile
                from io import BytesIO
                
                zip_buffer = BytesIO()
                
                with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                    for record in payroll_records:
                        # Get bank details
                        try:
                            bank_info = record.employee.employeebankinformation
                            bank_name = bank_info.bank_name or "Not Available"
                            account_number = bank_info.account_number or "Not Available"
                        except:
                            bank_name = "Not Available"
                            account_number = "Not Available"
                        
                        # Get HR name
                        hr_name = ""
                        if hr_designation:
                            hr_employee = EmployeeBasicInformation.objects.filter(
                                employee_designation=hr_designation
                            ).first()
                            if hr_employee:
                                hr_name = hr_employee.employee_full_name()
                        
                        # Build context
                        context = {
                            'company_name': company.name,
                            'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                            'month_year': record.payroll_run.pay_period.period_name,
                            'employee_id': record.employee.employee_id,
                            'employee_name': f"{record.employee.employee_full_name()}",
                            'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                            'department': record.employee.employee_department.name if record.employee.employee_department else '',
                            'bank_name': bank_name,
                            'account_number': account_number,
                            'attendance': get_attendance_data(record),
                            'allowances': extract_json_field_items(record.allowances),
                            'overtime': extract_json_field_items(record.overtime),
                            'bonuses': extract_json_field_items(record.bonuses),
                            'tax_refunds': extract_json_field_items(record.remaining_amount_after_company_tax_policy),
                            'base_salary': record.base_salary,
                            'gross_salary': record.gross_salary,
                            'regular_deductions': extract_json_field_items(record.regular_deductions),
                            'tax_deductions': extract_json_field_items(record.tax_deductions),
                            'loan_deductions': extract_json_field_items(record.loan_deductions),
                            'advance_deductions': extract_json_field_items(record.advance_deductions),
                            'attendance_deductions': extract_json_field_items(record.attendance_deductions),
                            'outstanding_deductions': extract_json_field_items(record.outstanding_deductions),
                            'total_deductions': record.total_deductions,
                            'net_salary': record.net_salary,
                            'total_working_days': record.total_working_days,
                            'days_worked': record.days_worked,
                            'days_absent': record.days_absent,
                            'days_on_leave': record.days_on_leave,
                            'hr_signature': hr_designation.title if hr_designation else '',
                            'hr_name': hr_name,
                        }
                        
                        if file_format == 'pdf':
                            try:
                                pdf_content = generate_pdf_payroll(context)
                                filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.pdf"
                                zip_file.writestr(filename, pdf_content)
                            except Exception as e:
                                continue
                        else:  # Excel
                            try:
                                wb = generate_excel_payroll(context)
                                excel_buffer = BytesIO()
                                wb.save(excel_buffer)
                                filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.xlsx"
                                zip_file.writestr(filename, excel_buffer.getvalue())
                            except Exception as e:
                                continue
                
                zip_buffer.seek(0)
                
                response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
                file_ext = 'pdf' if file_format == 'pdf' else 'xlsx'
                zip_filename = f"payroll_statements_{company.name.replace(' ', '_')}_{calendar.month_name[month]}_{year}_{file_ext}.zip"
                response['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
                
                return response
        
        except Exception as e:
            return Response(
                {"error": f"Failed to export payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-record-management'],['export'])
    @action(detail=False, methods=['get'])
    def export_payroll_batch_doc(self, request):
        """Export all employee payroll statements for a payroll run into a single PDF"""
        try:
            # Get parameters
            company_id = request.query_params.get('company')
            payroll_run_id = request.query_params.get('payroll_run_id')
            location_id = request.query_params.get('location')
            department_id = request.query_params.get('department')
            
            # Validate required parameters
            if not all([company_id, payroll_run_id]):
                return Response(
                    {"error": "company and payroll_run_id parameters are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate company access
            try:
                company = Company.objects.get(id=company_id)
                if company not in companies:
                    return Response(
                        {"error": "You don't have access to this company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Validate and get payroll run
            try:
                payroll_run = PayrollRun.objects.get(id=payroll_run_id, company=company)
            except PayrollRun.DoesNotExist:
                return Response(
                    {"error": "Payroll run not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Build query for payroll records
            query = Q(payroll_run=payroll_run)
            
            # Filter by location if provided
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                    if location not in user_locations:
                        return Response(
                            {"error": "You don't have access to this location"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    # The payroll location (salary, else working) — the rule the run, the
                    # records sheet, the bank advice and every other payroll export group
                    # by. Filtering these documents on the working location instead put a
                    # transferred employee's payslip under the site they stand at rather
                    # than the one paying them, so the same person appeared under two
                    # locations depending on which document you printed.
                    query &= payroll_location_q([location])
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"error": "Location not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Get payroll records ordered by employee ID
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'payroll_run',
                'payroll_run__pay_period'
            ).order_by('employee__employee_id')
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found for the specified criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            def extract_json_field_items(json_field):
                """Convert JSONField dict to list of {description, amount} items"""
                if not json_field:
                    return []
                return [{'description': key, 'amount': value} for key, value in json_field.items()]
            
            def get_attendance_data(record):
                """Extract attendance data from payroll record"""
                return {
                    'present_days': record.days_present or 0,
                    'late_days': record.days_late or 0,
                    'half_days': record.days_half_day or 0,
                    'absent_days': record.days_absent or 0,
                    'leave_days': record.days_on_leave or 0,
                    'casual_leave': 0,
                    'sick_leave': 0,
                    'deduction_days': 0,
                }
            
            def add_employee_statement_to_pdf(elements, context, is_last=False):
                """Add a single employee's payroll statement to the PDF elements list"""
                from reportlab.lib.pagesizes import A4
                from reportlab.platypus import Table, TableStyle, Spacer, Image, PageBreak
                from reportlab.lib import colors
                from reportlab.lib.units import inch
                import io
                import requests
                
                if context.get('company_logo'):
                    try:
                        logo_path = context['company_logo']
                        if logo_path.startswith('http'):
                            response = requests.get(logo_path)
                            response.raise_for_status()
                            img_buffer = io.BytesIO(response.content)
                            logo = Image(img_buffer, width=90, height=90)
                        else:
                            logo = Image(logo_path, width=90, height=90)
                        logo.hAlign = 'LEFT'
                    except Exception as e:
                        print(f"Logo loading failed: {e}")
                        logo = Spacer(1, 60)
                else:
                    logo = Spacer(1, 60)

                # Load Nexora logo
                from django.conf import settings
                import os
                nexora_logo = NumberedCanvas.get_nexora_logo(width=50,height=50)

                # Company Header with logos on both sides
                from reportlab.lib.styles import ParagraphStyle
                from reportlab.lib.enums import TA_CENTER

                title_style = ParagraphStyle(
                    'CustomTitle',
                    fontSize=16,
                    alignment=TA_CENTER,
                    textColor=colors.black,
                    fontName='Helvetica-Bold'
                )

                from reportlab.platypus import Paragraph
                company_name = Paragraph(context['company_name'], title_style)

                # Create header table with logo, title, and nexora logo
                # Note: Using a fixed width calculation for A4 page (7.5 inches usable width)
                header_table = Table(
                    [[logo, company_name, nexora_logo]],
                    colWidths=[90, 7.5*inch - 180, 90],
                    rowHeights=90
                )
                header_table.setStyle(TableStyle([
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
                    ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
                    ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                    ('BACKGROUND', (1, 0), (1, 0), colors.white),
                    ('LEFTPADDING', (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ('TOPPADDING', (0, 0), (-1, -1), 12),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
                    ('GRID', (1, 0), (1, 0), 1, colors.white),
                ]))
                elements.append(header_table)
                
                # Title
                title_data = [[f"Salary Calculation Sheet for {context['month_year']}"]]
                title_table = Table(title_data, colWidths=[7.5*inch])
                title_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                elements.append(title_table)
                
                # Employee Information
                emp_data = [
                    ['ID No', ':', context['employee_id']],
                    ['Name of Employee', ':', context['employee_name']],
                    ['Designation', ':', context['designation']],
                ]
                emp_table = Table(emp_data, colWidths=[2.5*inch, 0.3*inch, 4.7*inch])
                emp_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(emp_table)
                
                # Leave Information
                leave_data = [
                    ['Casual Leave', str(context['attendance'].get('casual_leave', 0))],
                    ['Sick Leave', str(context['attendance'].get('sick_leave', 0))],
                    ['Absent /Non duty days', str(context['attendance']['absent_days'])],
                    ['Annual Leave', str(context['attendance']['leave_days'])],
                    ['Deduction Day', str(context['attendance'].get('deduction_days', 0))],
                ]
                leave_table = Table(leave_data, colWidths=[5.5*inch, 2*inch])
                leave_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(leave_table)
                
                # Salary & Allowances Header
                sal_header_data = [['Gross Salary & Allowances', f"{float(context['gross_salary']):,.0f}"]]
                sal_header_table = Table(sal_header_data, colWidths=[5.5*inch, 2*inch])
                sal_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(sal_header_table)
                
                # Particulars Header
                particulars_header_data = [['Particulars', 'Amount BDT']]
                particulars_header_table = Table(particulars_header_data, colWidths=[5.5*inch, 2*inch])
                particulars_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(particulars_header_table)
                
                # Salary details
                sal_data = [['Base Salary', f"{float(context['base_salary']):,.0f}"]]
                for item in context['allowances'] + context['overtime'] + context['bonuses'] + context['tax_refunds']:
                    sal_data.append([item['description'], f"{float(item['amount']):,.0f}"])
                
                if sal_data:
                    sal_table = Table(sal_data, colWidths=[5.5*inch, 2*inch])
                    sal_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(sal_table)
                
                # Total Salary
                total_sal_data = [['Total Salary', f"{float(context['gross_salary']):,.0f}"]]
                total_sal_table = Table(total_sal_data, colWidths=[5.5*inch, 2*inch])
                total_sal_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(total_sal_table)
                
                # Deductions Header
                deduction_header_data = [['Deduction', 'Amount BDT']]
                deduction_header_table = Table(deduction_header_data, colWidths=[5.5*inch, 2*inch])
                deduction_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(deduction_header_table)
                
                # Deduction details
                ded_data = []
                for item in (context['regular_deductions'] + context['tax_deductions'] + 
                            context['loan_deductions'] + context['advance_deductions'] + 
                            context['attendance_deductions'] + context['outstanding_deductions']):
                    ded_data.append([item['description'], f"{float(item['amount']):,.0f}"])
                
                if ded_data:
                    ded_table = Table(ded_data, colWidths=[5.5*inch, 2*inch])
                    ded_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(ded_table)
                
                # Total Deduction
                total_ded_data = [['Total Deduction', f"{float(context['total_deductions']):,.0f}"]]
                total_ded_table = Table(total_ded_data, colWidths=[5.5*inch, 2*inch])
                total_ded_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(total_ded_table)
                
                # Net Payment
                net_data = [['Net Payment', f"{float(context['net_salary']):,.0f}"]]
                net_table = Table(net_data, colWidths=[5.5*inch, 2*inch])
                net_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                ]))
                elements.append(net_table)
                
                # Add page break unless it's the last employee
                if not is_last:
                    elements.append(PageBreak())
            
            # Generate combined PDF
            from reportlab.lib.pagesizes import A4
            from reportlab.platypus import SimpleDocTemplate
            import io
            
            buffer = io.BytesIO()
            doc = SimpleDocTemplate(buffer, pagesize=A4, 
                                rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=50)
            
            elements = []
            
            # Get HR designation once
            # Designation has no direct department link, so resolve the HR
            # designation via employees assigned to the "HR & Admin" department.
            hr_designation = Designation.objects.filter(
                company=company,
                employeebasicinformation__employee_department__name='HR & Admin',
            ).order_by('-designation_weight').distinct().first()
            
            hr_name = ""
            if hr_designation:
                hr_employee = EmployeeBasicInformation.objects.filter(
                    employee_designation=hr_designation
                ).first()
                if hr_employee:
                    hr_name = hr_employee.employee_full_name()
            
            # Process each employee record
            total_records = payroll_records.count()
            for index, record in enumerate(payroll_records):
                is_last = (index == total_records - 1)
                
                # Get bank details
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                # Build context for this employee
                context = {
                    'company_name': company.name,
                    'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                    'month_year': record.payroll_run.pay_period.period_name,
                    'employee_id': record.employee.employee_id,
                    'employee_name': f"{record.employee.employee_full_name()}",
                    'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'bank_name': bank_name,
                    'account_number': account_number,
                    'attendance': get_attendance_data(record),
                    'allowances': extract_json_field_items(record.allowances),
                    'overtime': extract_json_field_items(record.overtime),
                    'bonuses': extract_json_field_items(record.bonuses),
                    'tax_refunds': extract_json_field_items(record.remaining_amount_after_company_tax_policy),
                    'base_salary': record.base_salary,
                    'gross_salary': record.gross_salary,
                    'regular_deductions': extract_json_field_items(record.regular_deductions),
                    'tax_deductions': extract_json_field_items(record.tax_deductions),
                    'loan_deductions': extract_json_field_items(record.loan_deductions),
                    'advance_deductions': extract_json_field_items(record.advance_deductions),
                    'attendance_deductions': extract_json_field_items(record.attendance_deductions),
                    'outstanding_deductions': extract_json_field_items(record.outstanding_deductions),
                    'total_deductions': record.total_deductions,
                    'net_salary': record.net_salary,
                    'total_working_days': record.total_working_days,
                    'days_worked': record.days_worked,
                    'days_absent': record.days_absent,
                    'days_on_leave': record.days_on_leave,
                    'hr_signature': hr_designation.title if hr_designation else '',
                    'hr_name': hr_name,
                }
                
                # Add this employee's statement to the PDF
                add_employee_statement_to_pdf(elements, context, is_last)
            
            # Build the PDF
            doc.build(elements,canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
            buffer.seek(0)
            
            # Create response
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            filename = f"Payroll_Batch_{company.name.replace(' ', '_')}_{payroll_run.run_name.replace(' ', '_')}.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
        
        except Exception as e:
            return Response(
                {"error": f"Failed to export batch payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    

