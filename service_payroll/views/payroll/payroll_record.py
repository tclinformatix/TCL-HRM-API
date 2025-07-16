from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData


class PayrollRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing individual payroll records with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollRecord.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'payroll_run', 'employee'
        ).prefetch_related('line_items')

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll records"""
        try:
            queryset = self.get_queryset(request)

            # Filter by payroll run if provided
            payroll_run_id = request.query_params.get('payroll_run_id')
            if payroll_run_id:
                queryset = queryset.filter(payroll_run_id=payroll_run_id)

            # Filter by employee if provided
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            serializer = PayrollRecordSerializer(queryset, many=True)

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

    @action(detail=True, methods=['get'])
    def fetch_payroll_record(self, request, pk=None):
        """Fetch a single payroll record with full details"""
        try:
            payroll_record = get_object_or_404(PayrollRecord, pk=pk)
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

    @action(detail=True, methods=['put'])
    def update_payroll_record(self, request, pk=None):
        """Update a payroll record and adjust PayrollRun totals"""
        try:
            payroll_record = get_object_or_404(PayrollRecord, pk=pk)

            # Check if payroll record can be updated
            if payroll_record.payroll_run.status in ['FINALIZED', 'PAID']:
                return Response(
                    {"error": "Cannot update payroll record for finalized or paid payroll run"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Capture old values before update
            old_data = PayrollRecordSerializer(payroll_record).data
            old_gross_salary = payroll_record.gross_salary
            old_total_deductions = payroll_record.total_deductions
            old_net_salary = payroll_record.net_salary
            
            serializer = PayrollRecordSerializer(payroll_record, data=request.data, partial=True)

            if serializer.is_valid():
                with transaction.atomic():
                    # Save the updated record (this will automatically recalculate totals)
                    updated_record = serializer.save()
                    
                    # Calculate differences for PayrollRun adjustment
                    gross_diff = updated_record.gross_salary - old_gross_salary
                    deductions_diff = updated_record.total_deductions - old_total_deductions
                    net_diff = updated_record.net_salary - old_net_salary
                    
                    # Update PayrollRun totals if there are changes
                    if gross_diff != 0 or deductions_diff != 0 or net_diff != 0:
                        payroll_run = updated_record.payroll_run
                        payroll_run.total_gross_pay += gross_diff
                        payroll_run.total_deductions += deductions_diff
                        payroll_run.total_net_pay += net_diff
                        payroll_run.save(update_fields=['total_gross_pay', 'total_deductions', 'total_net_pay'])

                    # Get new data and compare for changes
                    new_data = PayrollRecordSerializer(updated_record).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRecord',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(new_data, status=status.HTTP_200_OK)
            
            print("Serializer errors:")
            print(serializer.errors)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            print(f"Exception occurred: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Failed to update payroll record: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )