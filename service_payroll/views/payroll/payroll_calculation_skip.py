from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from employee.models import EmployeeBasicInformation

from ...models import PayrollRun, PayrollRunCalculationSkip
from ...utils.utils_payroll.calculation_skips import dismiss_skip, visible_skips

DISMISS_MODES = {
    'snooze': PayrollRunCalculationSkip.DISMISS_SNOOZED,
    'dismiss': PayrollRunCalculationSkip.DISMISS_PERMANENT,
}


def _serialize(skip):
    return {
        'id': skip.pk,
        'employee_id': skip.employee.employee_id,
        'employee_name': skip.employee.employee_full_name(),
        'reason': skip.reason,
        'dismissal': skip.dismissal,
        'dismissed_until': skip.dismissed_until,
        'created_at': skip.created_at,
        'updated_at': skip.updated_at,
    }


class PayrollCalculationSkipViewSet(viewsets.ViewSet):
    """Employees the last whole-run calculation could not pay, for the run page."""

    permission_classes = [IsAuthenticated]

    @require_permission(['payroll-run-management', 'payroll-record-management'], ['view'])
    @action(detail=False, methods=['GET'])
    def for_run(self, request):
        try:
            run = get_object_or_404(PayrollRun.objects.select_related('company'),
                                    pk=request.query_params.get('payroll_run_id'))
            PrivateUserData.can_action(request, run.company_id)

            run_skips = PayrollRunCalculationSkip.objects.filter(payroll_run=run)
            visible = list(visible_skips(run_skips).select_related('employee')
                           .order_by('employee__employee_id'))
            return Response({
                'payroll_run_id': run.pk,
                'skip_count': len(visible),
                # Snoozed or dismissed by a user: still skipped, just not shown.
                'dismissed_count': run_skips.count() - len(visible),
                'skips': [_serialize(skip) for skip in visible],
            }, status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['payroll-run-management', 'payroll-record-management'], ['update'])
    @action(detail=True, methods=['POST'])
    def dismiss(self, request, pk=None):
        """Hide one skip: ``mode`` "snooze" (24 hours) or "dismiss" (until the next calculation)."""
        try:
            skip = get_object_or_404(
                PayrollRunCalculationSkip.objects.select_related('payroll_run', 'employee'), pk=pk,
            )
            PrivateUserData.can_action(request, skip.payroll_run.company_id)

            mode = DISMISS_MODES.get(str(request.data.get('mode', '')).lower())
            if mode is None:
                return Response({'error': 'mode must be "snooze" or "dismiss".'},
                                status=status.HTTP_400_BAD_REQUEST)

            actor = EmployeeBasicInformation.objects.filter(employee_id=request.user.username).first()
            dismiss_skip(skip, mode, actor)
            return Response(_serialize(skip), status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
