from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from system_manager.utils.error_handler import flatten_error

from ....models import PayrollPaymentCollection
from ....utils._utils_erp_accounting.utils_erp_accounting_client import ERPAccountingError
from ....utils.utils_payroll_payment_collection.employee_payroll_payment_collection_requests import (
    EmployeePayrollPaymentCollectionRequestUtils,
)


class EmployeePayrollPaymentCollectionViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]
    permission = 'employee-payroll-payment-collection-request'

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def utils(self, request):
        try:
            data = EmployeePayrollPaymentCollectionRequestUtils(request).utils()
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['view'])
    @action(detail=False, methods=['GET'])
    def fetch_all(self, request):
        try:
            data = EmployeePayrollPaymentCollectionRequestUtils(request).fetch_payroll_payment_collection_requests()
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['view'])
    @action(detail=True, methods=['GET'])
    def fetch(self, request, pk=None):
        try:
            data = EmployeePayrollPaymentCollectionRequestUtils(request).fetch_payroll_payment_collection_request(pk)
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['create'])
    @action(detail=False, methods=['POST'])
    def create_request(self, request):
        try:
            with transaction.atomic():
                data = EmployeePayrollPaymentCollectionRequestUtils(request).create_payroll_payment_collection_request()
                self.log_action(
                    request=request, action='CREATE',
                    model_name='PayrollPaymentCollection', record_id=str(data['id']),
                )
            return Response(data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['update'])
    @action(detail=True, methods=['PATCH'])
    def update_request(self, request, pk=None):
        try:
            with transaction.atomic():
                data = EmployeePayrollPaymentCollectionRequestUtils(request).update_payroll_payment_collection_request(pk)
                self.log_action(
                    request=request, action='UPDATE',
                    model_name='PayrollPaymentCollection', record_id=str(data['id']),
                )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['delete'])
    @action(detail=True, methods=['DELETE'])
    def delete_request(self, request, pk=None):
        try:
            with transaction.atomic():
                data = EmployeePayrollPaymentCollectionRequestUtils(request).delete_payroll_payment_collection_request(pk)
                self.log_action(
                    request=request, action='DELETE',
                    model_name='PayrollPaymentCollection', record_id=str(pk),
                )
            return Response(data, status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['submit'])
    @action(detail=True, methods=['POST'])
    def submit_request(self, request, pk=None):
        try:
            with transaction.atomic():
                data = EmployeePayrollPaymentCollectionRequestUtils(request).submit(pk)
                self.log_action(
                    request=request, action='UPDATE',
                    model_name='PayrollPaymentCollection', record_id=str(data['id']),
                )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['mark-as-pay'])
    @action(detail=True, methods=['POST'])
    def mark_as_paid(self, request, pk=None):
        """Pay the approved request's payroll, through the payroll run's own
        mark-as-paid logic, for this one employee.

        No outer ``transaction.atomic`` here, unlike the siblings above:
        ``PayrollUtils.mark_as_paid`` owns the transaction, and the ordering
        it guarantees - ERP voucher posted before anything is marked paid, the
        whole thing rolled back if ERP refuses - is the point of it.
        """
        try:
            data = EmployeePayrollPaymentCollectionRequestUtils(request).mark_as_paid(pk)
            return Response(data, status=status.HTTP_200_OK)
        except (ERPAccountingError, DjangoValidationError, DRFValidationError) as e:
            # A refusal, not a server fault: nothing was paid and the message
            # says what to fix. ERP's own text names the account to configure
            # or the employee to assign, so it is passed through unwrapped.
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {'error': f"Failed to mark payroll as paid: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission], ['export'])
    @action(detail=True, methods=['GET'])
    def download_application(self, request, pk=None):
        try:
            return EmployeePayrollPaymentCollectionRequestUtils(request).download_application(
                pk, request.query_params.get('template_id'),
            )
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['view'])
    @action(detail=True, methods=['GET'])
    def application_templates(self, request, pk=None):
        try:
            data = EmployeePayrollPaymentCollectionRequestUtils(request).application_template_options(pk)
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['audit-view'])
    @action(detail=True, methods=['GET'])
    def get_instant_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'service_payroll.PayrollPaymentCollection', company='employee__employee_company', location='employee__employee_working_location',
                model_name='PayrollPaymentCollection',
                record_id=pk,
                label='Payroll Payment Collection',
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission], ['audit-view-model'])
    @action(detail=False, methods=['GET'])
    def get_mode_history(self, request):
        try:
            history = get_model_history(PayrollPaymentCollection, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
