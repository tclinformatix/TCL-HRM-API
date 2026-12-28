from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from django_celery_beat.models import PeriodicTask
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.metadata_builder import MetadataBuilder
from business_company.serializers import CompanyListSerializer
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from system_manager.utils.error_handler import flatten_error


class PayrollSettingsViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    # TODO: REMOVE
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollSettings.objects.filter(company__in=companies).select_related('company')

    @require_permission(['payroll-settings'], ['view'])
    @action(detail=False, methods=['get'])
    def utils(self,request):
        builder = MetadataBuilder(request)
        static = request.query_params.get('static',"false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            builder.add_choices("frequency_choices",PayrollSettings.PAYROLL_FREQUENCY_CHOICES)
            builder.add_choices("currency_choices",PayrollSettings.CURRENCY_CHOICES)
            builder.add_choices("exemption_choices",PayrollSettings.EXEMPTION_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        return Response(builder.build(),status=status.HTTP_200_OK)

    @require_permission(['payroll-settings'], ['view'])
    @action(detail=False, methods=['get'])
    def fetch_company_payroll_settings(self, request):
        company_id = request.query_params.get("company_id")
        if not company_id:
            return Response({'error':"Company ID is required"},status=status.HTTP_400_BAD_REQUEST)
        PrivateUserData.can_action(self.request,company_id)
        payroll_settings = PayrollSettings.objects.filter(company__id=company_id).first()
        if payroll_settings is None:
            # A new company has none until HR saves them; the page opens an empty form on 404.
            return Response({"error": "Payroll settings not found"}, status=status.HTTP_404_NOT_FOUND)
        serializer = PayrollSettingsSerializer(payroll_settings)
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='all'
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['payroll-settings'],['create'])
    @action(detail=False, methods=['post'])
    def create_payroll_settings(self, request):
        """Create new payroll settings"""
        # Scope-check only a company that was actually named. This ran unconditionally, so
        # a payload that simply omitted `company` was refused with "You do not have
        # permission for this company" — the operator is told they lack access when what
        # they really did was leave a required field out. An absent company now falls
        # through to the serializer, which names the field.
        company_id = request.data.get('company')
        if company_id:
            PrivateUserData.can_action(self.request, company_id)
        serializer = PayrollSettingsSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    payroll_settings = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='PayrollSettings',
                        record_id=str(payroll_settings.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except ValidationError as e:
                return Response(
                    {"error": flatten_error(e)},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except Exception as e:
                return Response(
                    {"error": f"Failed to create payroll settings: {flatten_error(e)}"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['payroll-settings'],['update'])
    @action(detail=True, methods=['patch'])
    def update_payroll_settings(self, request, pk=None):
        """Update payroll settings"""
        try:
            payroll_settings = get_object_or_404(PayrollSettings, id=pk)
            PrivateUserData.can_action(self.request,payroll_settings.company.pk)
            # Get old data for change tracking
            old_data = PayrollSettingsSerializer(payroll_settings).data

            serializer = PayrollSettingsSerializer(payroll_settings, data=request.data)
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
                        model_name='PayrollSettings',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except (Http404, PayrollSettings.DoesNotExist):
            return Response({"error": "Payroll settings not found"},
                            status=status.HTTP_404_NOT_FOUND)
        except DRFValidationError as e:
            # `can_action` refuses with a ValidationError. Reported as 404 it read as
            # "these settings do not exist" rather than "this company is not yours".
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Error updating Payroll settings: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['payroll-settings'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_payroll_settings(self, request, pk=None):
        """Delete payroll settings"""
        try:
            payroll_settings = get_object_or_404(PayrollSettings, id=pk)
            PrivateUserData.can_action(self.request,payroll_settings.company.pk)
            # Get data for logging before deleting
            payroll_settings_data = PayrollSettingsSerializer(payroll_settings).data

            with transaction.atomic():
                payroll_settings.delete()

                fiscal_tasks = PeriodicTask.objects.filter(
                    name__startswith=f"fiscal_year_update_{payroll_settings.company.pk}_"
                )

                fiscal_tasks.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='PayrollSettings',
                    record_id=str(pk),
                    changes=payroll_settings_data
                )

                return Response(
                    {"message": "Payroll settings deleted successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )
        except (Http404, PayrollSettings.DoesNotExist):
            return Response({"error": "Payroll settings not found"},
                            status=status.HTTP_404_NOT_FOUND)
        except DRFValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Error deleting Payroll Settings: {flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['payroll-settings'], ['audit-view'])
    @action(detail=True, methods=['get'])
    def get_payroll_settings_history(self, request, pk=None):
        try:
            history = scoped_instance_history(request, 'service_payroll.PayrollSettings', company='company', model_name='PayrollSettings',record_id=pk,label='Payroll Settings')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {'error': f"Error fetching payroll settings history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['payroll-settings'], ['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_payroll_settings_model_history(self, request):
        try:
            from service_payroll.models import PayrollSettings
            history = get_model_history(PayrollSettings,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching payroll settings model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )