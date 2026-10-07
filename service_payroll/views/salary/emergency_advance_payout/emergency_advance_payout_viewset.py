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
from ....utils.utils_emergency_advance_payout.emergency_advance_payout import (
    EmergencyAdvancePayoutUtils,
)


class EmergencyAdvancePayoutViewSet(AuditLogMixin, viewsets.ViewSet):
    """Emergency Advance & Early Payouts — see ``emergency_advance_payout.py``."""

    permission_classes = [IsAuthenticated]
    permission = 'emergency-advance-payout'

    def _run(self, fn, ok=status.HTTP_200_OK):
        try:
            return Response(fn(), status=ok)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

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
    def period_state(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).period_state())

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def fetch_all(self, request):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).fetch_all())

    @require_permission([permission], ['view'])
    @action(detail=True, methods=['GET'])
    def fetch(self, request, pk=None):
        return self._run(lambda: EmergencyAdvancePayoutUtils(request).fetch(pk))

    @require_permission([permission], ['create'])
    @action(detail=False, methods=['POST'])
    def create_record(self, request):
        def create():
            data = EmergencyAdvancePayoutUtils(request).create_not_migrated()
            self.log_action(request=request, action='CREATE',
                            model_name='EmergencyAdvancePayout', record_id=str(data['id']))
            return data
        return self._run(create, ok=status.HTTP_201_CREATED)

    @require_permission([permission], ['disburse'])
    @action(detail=False, methods=['POST'])
    def disburse(self, request):
        """Pay the approved salary now. Refusals (ERP, validation) are 400s: nothing was
        paid and the message says what to fix."""
        try:
            data = EmergencyAdvancePayoutUtils(request).disburse()
            return Response(data, status=status.HTTP_201_CREATED)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to disburse: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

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
                label='Emergency Advance / Early Payout',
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
