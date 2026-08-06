from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class PaymentMethodViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee payment methods with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PaymentMethod.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related('employee')

    @require_permission(['payment-method-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payment methods"""
        try:
            queryset = self.get_queryset(request)

            # Filter by employee if provided
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            serializer = PaymentMethodSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PaymentMethod',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payment methods: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_payment_method(self, request, pk=None):
        """Fetch a single payment method"""
        try:
            payment_method = get_object_or_404(PaymentMethod, pk=pk)
            serializer = PaymentMethodSerializer(payment_method)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PaymentMethod',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Payment method not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['payment-method-management'],['create'])
    @action(detail=False, methods=['post'])
    def create_payment_method(self, request):
        """Create a new payment method"""
        try:
            serializer = PaymentMethodSerializer(data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    payment_method = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='PaymentMethod',
                        record_id=str(payment_method.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to create payment method: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payment-method-management'],['update'])
    @action(detail=True, methods=['put'])
    def update_payment_method(self, request, pk=None):
        """Update a payment method"""
        try:
            payment_method = get_object_or_404(PaymentMethod, pk=pk)
            old_data = PaymentMethodSerializer(payment_method).data
            serializer = PaymentMethodSerializer(payment_method, data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PaymentMethod',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to update payment method: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payment-method-management'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_payment_method(self, request, pk=None):
        """Delete a payment method"""
        try:
            payment_method = get_object_or_404(PaymentMethod, pk=pk)
            payment_method_data = PaymentMethodSerializer(payment_method).data

            with transaction.atomic():
                payment_method.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='PaymentMethod',
                    record_id=str(pk),
                    changes=payment_method_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response(
                {"error": f"Failed to delete payment method: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payment-method-management'],['assign'])
    @action(detail=True, methods=['post'])
    def set_as_primary(self, request, pk=None):
        """Set a payment method as primary"""
        try:
            payment_method = get_object_or_404(PaymentMethod, pk=pk)

            with transaction.atomic():
                # Remove primary status from other payment methods for this employee
                PaymentMethod.objects.filter(
                    employee=payment_method.employee,
                    is_primary=True
                ).exclude(pk=pk).update(is_primary=False)

                # Set this payment method as primary
                payment_method.is_primary = True
                payment_method.save()

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PaymentMethod',
                    record_id=str(pk),
                    changes={
                        'action': 'SET_AS_PRIMARY',
                        'is_primary': True
                    }
                )

                return Response({
                    'message': 'Payment method set as primary successfully',
                    'id': payment_method.id,
                    'is_primary': True
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to set payment method as primary: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )