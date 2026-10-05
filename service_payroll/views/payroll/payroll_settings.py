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
        payroll_settings = PayrollSettings.objects.get(company__id=company_id)
        serializer = PayrollSettingsSerializer(payroll_settings)
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='all'
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    # TODO: REMOVE
    @require_permission(['payroll-run-management','payroll-settings'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll settings"""
        queryset = self.get_queryset(request)
        serializer = PayrollSettingsListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='all'
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    # TODO: REMOVE
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_payroll_settings(self, request, pk=None):
        """Fetch payroll settings by ID"""
        try:
            payroll_settings = get_object_or_404(PayrollSettings, id=pk)
            serializer = PayrollSettingsSerializer(payroll_settings)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollSettings',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Payroll settings not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
    # TODO: REMOVE
    @require_permission(['tax-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch payroll settings by company ID"""
        company_id = request.query_params.get('company_id')

        if not company_id:
            return Response(
                {"error": "company_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            payroll_settings = get_object_or_404(PayrollSettings, company_id=company_id)
            serializer = PayrollSettingsSerializer(payroll_settings)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollSettings',
                record_id=f"company_{company_id}"
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Payroll settings not found for this company"},
                status=status.HTTP_404_NOT_FOUND
            )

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
        
    # TODO: REMOVE
    @require_permission(['payroll-settings'],['view'])
    @action(detail=False, methods=['get'])
    def get_frequency_choices(self, request):
        """Get available payroll frequency choices"""
        choices = PayrollSettings.PAYROLL_FREQUENCY_CHOICES

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='frequency_choices'
        )

        return Response({
            "choices": [{"value": choice[0], "label": choice[1]} for choice in choices]
        }, status=status.HTTP_200_OK)

    # TODO: REMOVE
    @require_permission(['payroll-settings'],['view'])
    @action(detail=False, methods=['get'])
    def get_currency_choices(self, request):
        """Get available currency choices"""
        choices = PayrollSettings.CURRENCY_CHOICES

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='currency_choices'
        )

        return Response({
            "choices": [{"value": choice[0], "label": choice[1]} for choice in choices]
        }, status=status.HTTP_200_OK)

    # TODO: REMOVE
    @require_permission(['payroll-settings'],['view'])
    @action(detail=False, methods=['get'])
    def get_companies_without_settings(self, request):
        """Get companies that don't have payroll settings configured"""
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        company_ids= [id.pk for id in companies]
        if request.user.is_superuser:
            companies_with_settings = PayrollSettings.objects.values_list('company_id', flat=True)
            companies_without_settings = Company.objects.exclude(
                id__in=companies_with_settings
            ).values('id', 'name', 'short_name')
        else:
            companies_without_settings = Company.objects.filter(id__in=company_ids).values('id','name','short_name')
             
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='companies_without_settings'
        )

        return Response(list(companies_without_settings), status=status.HTTP_200_OK)

    # TODO: REMOVE/ NOT SURE IF WANT THIS FEATURE
    @require_permission(['payroll-settings'],['create'])
    @action(detail=False, methods=['post'])
    def clone_settings(self, request, pk=None):
        """Clone payroll settings to another company"""
        try:
            source_settings = get_object_or_404(PayrollSettings, id=pk)
            target_company_id = request.data.get('target_company_id')

            if not target_company_id:
                return Response(
                    {"error": "target_company_id is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            target_company = get_object_or_404(Company, id=target_company_id)

            # Check if target company already has settings
            if PayrollSettings.objects.filter(company=target_company).exists():
                return Response(
                    {"error": f"Company '{target_company.name}' already has payroll settings"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Clone the settings
                new_settings = PayrollSettings.objects.create(
                    company=target_company,
                    payroll_frequency=source_settings.payroll_frequency,
                    currency=source_settings.currency,
                    pay_period_start_day=source_settings.pay_period_start_day,
                    pay_period_end_day=source_settings.pay_period_end_day,
                    default_payment_date=source_settings.default_payment_date,
                    overtime_calculation_enabled=source_settings.overtime_calculation_enabled,
                    standard_working_hours_per_day=source_settings.standard_working_hours_per_day,
                    overtime_multiplier=source_settings.overtime_multiplier,
                    tax_calculation_enabled=source_settings.tax_calculation_enabled,
                    auto_calculate_statutory_deductions=source_settings.auto_calculate_statutory_deductions,
                    allow_negative_pay=source_settings.allow_negative_pay,
                    round_to_nearest_cent=source_settings.round_to_nearest_cent,
                )

                serializer = PayrollSettingsSerializer(new_settings)

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='PayrollSettings',
                    record_id=str(new_settings.pk),
                    changes={
                        'action': 'CLONE',
                        'source_id': str(pk),
                        'source_company': source_settings.company.name,
                        'target_company': target_company.name,
                        **serializer.data
                    }
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {"error": str(e)},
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