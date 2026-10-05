from django.db import transaction
from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from service_payroll.utils.utils_payroll.utils_payperiod import PayPeriodUtils
from system_manager.utils.error_handler import flatten_error
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError



class PayPeriodViewSet(viewsets.ViewSet):
    """
    ViewSet for managing pay periods.
    Handles payroll period management and processing.
    """
    permission_classes = [IsAuthenticated]

    @property
    def payperiod_utils(self):
        return PayPeriodUtils(self.request)

    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def utils(self,request):
        try:
            return Response(self.payperiod_utils.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f"{flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)

    # TODO: REMOVE later
    @require_permission(['overtime-records','bonus-records','salary-advance-management','loan-repayments','pay-period','payroll-run-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all pay periods"""
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        queryset = PayPeriod.objects.filter(company__in=companies)
        serializer = PayPeriodListSerializer(queryset, many=True)

        # Every other read on this viewset writes an audit entry; this one did not, so a
        # read of every pay period the user can see left no trace at all. Logged through
        # the utils object because that is what carries AuditLogMixin.
        self.payperiod_utils.log_action(
            request=request,
            action='READ',
            model_name='PayPeriod',
            record_id='all',
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def fetch(self, request):
        try:
            return Response(self.payperiod_utils.fetch_pay_periods(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f"{flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_pay_period(self, request, pk=None):
        try:
            return Response(self.payperiod_utils.details(pk), status=status.HTTP_200_OK)
        except (Http404, PayPeriod.DoesNotExist):
            # A missing pay period was being flattened into a 400, so "it isn't there"
            # reported as "your request was malformed". details() raises DoesNotExist and
            # the delete path raises Http404, so both are caught.
            return Response({"error": f"Pay period '{pk}' does not exist."},
                            status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['pay-period'],['create'])
    @action(detail=False, methods=['post'])
    def create_pay_period(self, request):
        try:
            return Response(self.payperiod_utils.create(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error':f"{flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['pay-period'],['update'])
    @action(detail=True, methods=['put'])
    def update_pay_period(self, request, pk=None):
        try:
            return Response(self.payperiod_utils.update(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['pay-period'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_pay_period(self, request, pk=None):
        try:
            return Response(self.payperiod_utils.delete(pk),status=status.HTTP_200_OK)
        except (Http404, PayPeriod.DoesNotExist):
            return Response({"error": f"Pay period '{pk}' does not exist."},
                            status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, DRFValidationError) as e:
            # "Cannot delete pay period with status 'PROCESSING'" is a refusal, and was
            # reported as 404 — which reads as "it isn't there" rather than "it is, and
            # you may not delete it".
            return Response({"error": f"{flatten_error(e)}"},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @require_permission(['pay-period'],['create'])
    @action(detail=False, methods=['post'])
    def generate_periods(self, request):
        try:

            created_periods = self.payperiod_utils.generate_periods()
            return Response({
                "message": f"Generated {len(created_periods)} pay periods",
                "periods": created_periods
            }, status=status.HTTP_201_CREATED)

        except (DjangoValidationError, DRFValidationError) as e:
            # "Company ID is required" and friends are the caller's to fix. As a 500 with
            # str(e) the operator got a raw ErrorDetail repr and a server-error toast.
            return Response({"error": f"{flatten_error(e)}"},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['pay-period'],['update'])
    @action(detail=False, methods=['patch'])
    def bulk_status_update(self, request):
        try:
            updated_periods = self.payperiod_utils.bulk_status_update()
            return Response({
                "message": f"Updated {len(updated_periods)} pay periods",
                "updated_periods": updated_periods
            }, status=status.HTTP_200_OK)
        except PayPeriod.DoesNotExist:
            return Response({"error": "One or more pay periods do not exist."},
                            status=status.HTTP_404_NOT_FOUND)
        except (DjangoValidationError, DRFValidationError) as e:
            return Response({"error": f"{flatten_error(e)}"},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['pay-period'],['audit-view'])
    @action(detail=False, methods=['get'])
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.PayPeriod', company='company', model_name='PayPeriod',record_id=pk,label='Pay Period')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['pay-period'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_model_history(self, request):
        try:
            from service_payroll.models import PayPeriod
            history = get_model_history(PayPeriod,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching pay period model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )