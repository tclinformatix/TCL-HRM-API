from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData
from django.core.exceptions import ValidationError as DjangoValidationError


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

    @action(detail=False, methods=['put'])
    def update_payroll_record(self, request):
        try:
            payroll_records_data = request.data.get('payroll_records', [])
            updated_data = []

            with transaction.atomic():
                for record_data in payroll_records_data:
                    pk = record_data.get('id')
                    if not pk:
                        raise serializers.ValidationError(f"Missing 'id' in record: {record_data}")

                    payroll_record = get_object_or_404(PayrollRecord, pk=pk)

                    # Check if payroll record can be updated
                    if payroll_record.payroll_run.status in ['FINALIZED', 'PAID']:
                        raise serializers.ValidationError(
                            f"Cannot update record {pk}: Payroll run is finalized or paid."
                        )

                    old_data = PayrollRecordSerializer(payroll_record).data

                    serializer = PayrollRecordSerializer(
                        payroll_record,
                        data=record_data,
                        partial=True
                    )

                    if not serializer.is_valid():
                        raise serializers.ValidationError({
                            "record_id": pk,
                            "errors": serializer.errors
                        })

                    updated_record = serializer.save()
                    self._recalculate_payroll_run_totals(updated_record.payroll_run)

                    new_data = PayrollRecordSerializer(updated_record).data
                    changes = self._get_changes(old_data, new_data)

                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRecord',
                        record_id=str(pk),
                        changes=changes
                    )

                    updated_data.append(new_data)

            return Response(updated_data, status=status.HTTP_200_OK)

        except serializers.ValidationError as ve:
            return Response({"error": str(ve)}, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            print(f"Exception occurred: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response(
                {"error": f"Failed to update payroll records: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def _recalculate_payroll_run_totals(self,payroll_run):
        records = payroll_run.payroll_records.all()
        payroll_run.total_employees = records.count()
        payroll_run.total_gross_pay = sum(record.gross_salary for record in records)
        payroll_run.total_deductions = sum(record.total_deductions for record in records)
        payroll_run.total_net_pay = sum(record.net_salary for record in records)
        payroll_run.save()