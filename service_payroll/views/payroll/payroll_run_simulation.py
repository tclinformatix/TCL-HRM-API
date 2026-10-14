"""
Payroll run simulations: preview what a run would pay, and keep the ones worth keeping.

Simulating creates no payroll run and no payroll record — see
``utils_payroll.simulation`` for how the real calculation is run and rolled back. Every
endpoint here is gated on ``payroll-run-management:simulate``, so the ability to preview
pay is granted separately from the ability to create runs.
"""
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error

from ...utils.utils_payroll.simulation import PayrollSimulationUtils

REFUSALS = (DjangoValidationError, DRFValidationError)


class PayrollRunSimulationViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def utils(self):
        return PayrollSimulationUtils(self.request)

    @require_permission(['payroll-run-management'], ['simulate'])
    @action(detail=False, methods=['post'])
    def simulate(self, request):
        try:
            return Response(self.utils.simulate(), status=status.HTTP_200_OK)
        except REFUSALS as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to simulate payroll: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['payroll-run-management'], ['simulate'])
    @action(detail=False, methods=['post'])
    def save_simulation(self, request):
        try:
            simulation, totals_changed = self.utils.save()
            self.log_action(
                request=request,
                action='CREATE',
                model_name='PayrollRunSimulation',
                record_id=str(simulation.pk),
                changes={'name': simulation.name, 'pay_period': simulation.pay_period_id},
            )
            return Response({
                'message': 'Simulation saved.',
                'totals_changed': totals_changed,
                **self.utils.detail(simulation.pk),
            }, status=status.HTTP_201_CREATED)
        except REFUSALS as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to save simulation: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['payroll-run-management'], ['simulate'])
    @action(detail=False, methods=['get'])
    def list_simulations(self, request):
        try:
            # The project's Pagination returns a plain dict, not a Response.
            return Response(self.utils.list(), status=status.HTTP_200_OK)
        except REFUSALS as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to fetch simulations: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['payroll-run-management'], ['simulate'])
    @action(detail=True, methods=['get'])
    def simulation_detail(self, request, pk=None):
        try:
            return Response(self.utils.detail(pk), status=status.HTTP_200_OK)
        except REFUSALS as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': f'Failed to fetch simulation: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['payroll-run-management'], ['simulate'])
    @action(detail=True, methods=['delete'])
    def delete_simulation(self, request, pk=None):
        try:
            name = self.utils.delete(pk)
            self.log_action(
                request=request,
                action='DELETE',
                model_name='PayrollRunSimulation',
                record_id=str(pk),
                changes={'name': name},
            )
            return Response({'message': 'Simulation deleted.'}, status=status.HTTP_200_OK)
        except REFUSALS as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Failed to delete simulation: {flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
