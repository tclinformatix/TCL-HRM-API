"""
Payroll Disbursement — the page where salaries are paid, part-paid and held.

    GET   payroll/disbursement/utils/                   filter dropdowns
    GET   payroll/disbursement/runs/                    runs with anyone left to pay
    GET   payroll/disbursement/summary/                 KPI totals for the same filters
    GET   payroll/disbursement/settings/                the company's disbursement defaults
    GET   payroll/disbursement/hold-categories/         choices for the hold form
    GET   payroll/disbursement/holds/                   the hold register
    POST  payroll/disbursement/holds/release/           release one or more holds
    GET   payroll/disbursement/<run_id>/                one run's disbursement position
    GET   payroll/disbursement/<run_id>/records/        its records, by payment state
    GET   payroll/disbursement/<run_id>/payments/       every payment made against it
    POST  payroll/disbursement/<run_id>/disburse/       pay (all or part of) a batch
    POST  payroll/disbursement/<run_id>/hold/           hold employees' salaries

**Permissions.** Reading and paying accept ``payroll-disbursement`` — this page's own
feature — *or* ``payroll-run-management``, where paying lived before this page existed,
so nobody who could disburse a run has lost the ability (the same OR the bank advice
endpoints use). Holding and releasing a salary are ``hold`` and ``release-hold`` on
``payroll-disbursement`` only: they are new powers, granted deliberately, and separate so
that the person who stops a salary need not be the person who restarts it.

Paying goes through ``PayrollUtils.mark_as_paid``, the same code the old ``mark-paid``
endpoint calls, so the voucher, the idempotency and every refusal are identical whichever
screen the money is paid from.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import PayrollRun
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingError,
)
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
    DISBURSEMENT_FEATURES, HOLD_FEATURES,
)
from service_payroll.utils.utils_payroll.utils_payroll_disbursement_workspace import (
    PayrollDisbursementWorkspaceUtils,
)
from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils

logger = logging.getLogger(__name__)

#: Refusals the user can act on — answered 400 with the message intact.
REFUSALS = (ERPAccountingError, DjangoValidationError, DRFValidationError)


class PayrollDisbursementViewSet(AuditLogMixin, viewsets.ViewSet):

    def _handle(self, fn, label):
        try:
            return fn()
        except PayrollRun.DoesNotExist:
            return Response({'error': 'Payroll run not found.'},
                            status=status.HTTP_404_NOT_FOUND)
        except REFUSALS as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error in %s: %s', label, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _workspace(self, request):
        return PayrollDisbursementWorkspaceUtils(request)

    # ── reading ─────────────────────────────────────────────────────────────

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'])
    def utils(self, request):
        """The filter dropdowns — companies, locations, pay periods — under this page's own
        gate. The run list's ``utils/`` needs ``payroll-run-management``, which a user granted
        only this page would not have."""
        return self._handle(
            lambda: Response(PayrollUtils(request).utils(), status=status.HTTP_200_OK),
            'disbursement utils')

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'])
    def runs(self, request):
        return self._handle(
            lambda: Response(self._workspace(request).runs(), status=status.HTTP_200_OK),
            'disbursement runs')

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'])
    def summary(self, request):
        return self._handle(
            lambda: Response(self._workspace(request).summary(), status=status.HTTP_200_OK),
            'disbursement summary')

    # Not named `settings`: that would shadow ``APIView.settings``, the DRF api-settings
    # object every request dispatch reads, and break every action on this viewset.
    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'], url_path='settings')
    def read_settings(self, request):
        """Read-only disbursement defaults. The settings page itself needs
        ``payroll-settings``, which a disburser should not need to open the pay window."""
        return self._handle(
            lambda: Response(self._workspace(request).settings(), status=status.HTTP_200_OK),
            'disbursement settings')

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'], url_path='hold-categories')
    def hold_categories(self, request):
        return Response(PayrollDisbursementWorkspaceUtils.hold_categories(),
                        status=status.HTTP_200_OK)

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=False, methods=['get'])
    def holds(self, request):
        return self._handle(
            lambda: Response(self._workspace(request).holds(), status=status.HTTP_200_OK),
            'disbursement holds')

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=True, methods=['get'])
    def run_detail(self, request, pk=None):
        return self._handle(
            lambda: Response(self._workspace(request).run_detail(pk),
                             status=status.HTTP_200_OK),
            'disbursement run detail')

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=True, methods=['get'])
    def records(self, request, pk=None):
        return self._handle(
            lambda: Response(self._workspace(request).records(pk), status=status.HTTP_200_OK),
            'disbursement records')

    @require_permission(DISBURSEMENT_FEATURES, ['view'])
    @action(detail=True, methods=['get'])
    def payments(self, request, pk=None):
        return self._handle(
            lambda: Response(self._workspace(request).payments(pk),
                             status=status.HTTP_200_OK),
            'disbursement payments')

    # ── paying ──────────────────────────────────────────────────────────────

    @require_permission(DISBURSEMENT_FEATURES, ['mark-as-pay'])
    @action(detail=True, methods=['post'])
    def disburse(self, request, pk=None):
        """
        Pay a batch. Body as ``payroll-runs/<pk>/mark-paid/``, plus ``amounts``.

        ``employee_ids`` (empty means everyone payable), ``payment_date``,
        ``send_emails``, ``disbursement`` (method, accounts, cheque, overrides, advice) and
        ``amounts`` — ``{employee_id: amount}`` for anyone paid only part of what they are
        owed this time.
        """
        def run():
            payroll_run = (PayrollRun.objects.select_related('company', 'pay_period')
                           .prefetch_related('location').get(pk=pk))
            PrivateUserData.can_action(request, payroll_run.company_id)
            if payroll_run.status != 'APPROVED':
                raise DRFValidationError(
                    f'{payroll_run.run_name} is {payroll_run.get_status_display()}. Only an '
                    f'approved payroll run can be disbursed.')
            payment_date = self._payment_date(request.data.get('payment_date'))
            summary = PayrollUtils(request).mark_as_paid(
                request, payroll_run,
                request.data.get('employee_ids') or [],
                payment_date,
                request.data.get('send_emails', True),
                disbursement=request.data.get('disbursement'),
                amounts=request.data.get('amounts') or None,
            )
            if summary is None:
                raise DRFValidationError(
                    'Nobody in this batch is left to pay: everyone selected has been paid '
                    'in full or has their salary on hold.')
            payroll_run.refresh_from_db(fields=['status'])
            return Response({
                'message': self._paid_message(summary),
                'payment_date': str(payment_date),
                'run_status': payroll_run.status,
                **summary,
            }, status=status.HTTP_200_OK)
        return self._handle(run, 'disburse')

    @staticmethod
    def _payment_date(raw):
        """
        The date a batch is paid on: today when blank, never later than today.

        It becomes the voucher date, so a future date would post to a ledger day that has not
        happened yet and number the voucher in a month that has not started.
        """
        today = timezone.localdate()
        if not raw:
            return today
        try:
            payment_date = parse_date(str(raw))
        except ValueError:
            payment_date = None
        if payment_date is None:
            raise DRFValidationError('The payment date must be a date in YYYY-MM-DD format.')
        if payment_date > today:
            raise DRFValidationError('The payment date cannot be in the future.')
        return payment_date

    @staticmethod
    def _paid_message(summary):
        parts = []
        if summary['paid']:
            parts.append(f"{len(summary['paid'])} paid in full")
        if summary['part_paid']:
            parts.append(f"{len(summary['part_paid'])} paid in part")
        message = 'Disbursed: ' + ' and '.join(parts) + '.'
        if summary['skipped_on_hold']:
            message += (f" {len(summary['skipped_on_hold'])} held salary(ies) were left "
                        f"out.")
        return message

    # ── holding ─────────────────────────────────────────────────────────────

    @require_permission(HOLD_FEATURES, ['hold'])
    @action(detail=True, methods=['post'])
    def hold(self, request, pk=None):
        """Body: ``employee_ids``, ``category``, ``reason``."""
        def run():
            payroll_run = PayrollRun.objects.select_related('company').get(pk=pk)
            holds = PayrollHoldUtils(request).place(
                payroll_run,
                request.data.get('employee_ids') or [],
                request.data.get('category'),
                request.data.get('reason'),
            )
            return Response({
                'message': f'{len(holds)} salary(ies) put on hold.',
                'holds': [PayrollDisbursementWorkspaceUtils.hold_row(h) for h in holds],
            }, status=status.HTTP_201_CREATED)
        return self._handle(run, 'hold salary')

    @require_permission(HOLD_FEATURES, ['release-hold'])
    @action(detail=False, methods=['post'], url_path='holds/release')
    def release_holds(self, request):
        """Body: ``hold_ids``, ``note``."""
        def run():
            holds = PayrollHoldUtils(request).release(
                request.data.get('hold_ids') or [], request.data.get('note'))
            return Response({
                'message': f'{len(holds)} salary hold(s) released.',
                'holds': [PayrollDisbursementWorkspaceUtils.hold_row(h) for h in holds],
            }, status=status.HTTP_200_OK)
        return self._handle(run, 'release salary hold')
