from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import (
    HistoryNotFound, get_model_history, scoped_instance_history,
)
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error

from ....models import EmergencyAdvancePayout
from ....utils._utils_erp_accounting.utils_erp_accounting_client import ERPAccountingError
from ....utils.utils_payroll.utils_payroll_disbursement import DISBURSEMENT_FEATURES
from ....utils.utils_emergency_advance_payout.emergency_advance_payout import (
    EmergencyAdvancePayoutUtils,
)


class EmergencyAdvancePayoutViewSet(AuditLogMixin, viewsets.ViewSet):
    """Emergency Advance & Early Payouts — see ``emergency_advance_payout.py``.

    ``create`` records a request; ``resolve`` acts on one, and each resolving action also
    needs the permission of the flow it runs (payroll disbursement, salary advance).
    """

    permission_classes = [IsAuthenticated]
    permission = 'emergency-advance-payout'

    def _run(self, fn, ok=status.HTTP_200_OK):
        try:
            return Response(fn(), status=ok)
        except Exception as e:
            body = {'error': flatten_error(e)}
            # Structured refusals the screens act on: an amount above the predicted maximum
            # (``code: over_cap`` - ask to confirm), and a bulk create's per-row errors.
            detail = getattr(e, 'detail', None)
            if isinstance(e, DRFValidationError) and isinstance(detail, dict):
                if 'code' in detail:
                    body['code'] = str(detail['code'][0] if isinstance(detail['code'], list)
                                       else detail['code'])
            if getattr(e, 'rows', None) is not None:
                body['rows'] = e.rows
            return Response(body, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def utils(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).utils())

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def employee_context(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).employee_context())

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def creation_state(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).creation_state())

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def fetch_all(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).fetch_all())

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def summary(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).summary())

    @require_permission([permission, 'payroll-run-management', 'payroll-record-management'] + list(DISBURSEMENT_FEATURES), ['view'])
    @action(detail=False, methods=['GET'])
    def for_run(self, request):
        """Emergency records a payroll run should warn about — read from the payroll screens."""
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).for_run())

    @require_permission([permission], ['view'])
    @action(detail=True, methods=['GET'])
    def fetch(self, request, pk=None):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).fetch(pk))

    @require_permission([permission], ['view'])
    @action(detail=True, methods=['GET'])
    def resolution(self, request, pk=None):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).resolution(pk))

    @require_permission([permission], ['resolve'])
    @require_permission(DISBURSEMENT_FEATURES, ['mark-as-pay'])
    @action(detail=True, methods=['POST'])
    def resolve_via_payroll(self, request, pk=None):
        """Pay the record from the approved payroll. Posts the disbursement voucher, so ERP
        refusals are 400s with nothing paid."""
        try:
            return Response(EmergencyAdvancePayoutUtils(request).resolve_via_payroll(pk), status=status.HTTP_200_OK)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to pay from payroll: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission], ['resolve'])
    @require_permission(['salary-advance-management'], ['create'])
    @action(detail=True, methods=['POST'])
    def start_advance(self, request, pk=None):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).start_advance(pk), ok=status.HTTP_201_CREATED)

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def bulk_resolution(self, request):
        """Where each of ``ids`` stands now - what a bulk action on the list acts on."""
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).bulk_resolution())

    @require_permission([permission], ['resolve'])
    @require_permission(DISBURSEMENT_FEATURES, ['mark-as-pay'])
    @action(detail=False, methods=['POST'])
    def bulk_resolve_via_payroll(self, request):
        """Pay several records of one payroll run on one voucher; all or nothing."""
        try:
            return Response(EmergencyAdvancePayoutUtils(request).bulk_resolve_via_payroll(),
                            status=status.HTTP_200_OK)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            body = {'error': flatten_error(e)}
            if getattr(e, 'rows', None) is not None:
                body['rows'] = e.rows
            return Response(body, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to pay from payroll: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission], ['resolve'])
    @require_permission(['salary-advance-management'], ['create'])
    @action(detail=False, methods=['POST'])
    def bulk_start_advance(self, request):
        """Raise the advances of several records; each is raised or reported on its own."""
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).bulk_start_advance())

    @require_permission([permission], ['create'])
    @action(detail=False, methods=['POST'])
    def create_record(self, request):
        def create():
            data = EmergencyAdvancePayoutUtils(request).create()
            self.log_action(request=request, action='CREATE',
                            model_name='EmergencyAdvancePayout', record_id=str(data['id']))
            return data
        return self._run(create, ok=status.HTTP_201_CREATED)

    @require_permission([permission], ['create'])
    @action(detail=False, methods=['POST'])
    def bulk_create(self, request):
        """Several employees and pay periods at once; ``preview=true`` checks without saving."""
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).bulk_create())

    @require_permission([permission], ['update'])
    @action(detail=True, methods=['PATCH'])
    def update_record(self, request, pk=None):
        def update():
            data = EmergencyAdvancePayoutUtils(request).update(pk)
            self.log_action(request=request, action='UPDATE',
                            model_name='EmergencyAdvancePayout', record_id=str(pk))
            return data
        return self._run(update)

    @require_permission([permission], ['delete'])
    @action(detail=True, methods=['DELETE'])
    def delete_record(self, request, pk=None):
        def delete():
            data = EmergencyAdvancePayoutUtils(request).delete(pk)
            self.log_action(request=request, action='DELETE',
                            model_name='EmergencyAdvancePayout', record_id=str(pk))
            return data
        return self._run(delete)

    @require_permission([permission], ['audit-view'])
    @action(detail=True, methods=['GET'])
    def get_instant_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'service_payroll.EmergencyAdvancePayout',
                company='employee__employee_company', location='employee__employee_working_location',
                model_name='EmergencyAdvancePayout', record_id=pk,
                label='Emergency Record',
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['audit-view-model'])
    @action(detail=False, methods=['GET'])
    def get_model_history(self, request):
        try:
            return Response(get_model_history(EmergencyAdvancePayout, request), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
