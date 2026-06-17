from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission



class PayPeriodViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing pay periods.
    Handles payroll period management and processing.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayPeriod.objects.filter(company__in=companies).select_related('company')

    @require_permission(['overtime-records','bonus-records','salary-advance-management',
                         'loan-repayments','pay-period','payroll-run-management'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all pay periods"""
        queryset = self.get_queryset(request)
        serializer = PayPeriodListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayPeriod',
            record_id='all'
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_pay_period(self, request, pk=None):
        """Fetch pay period by ID"""
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)
            serializer = PayPeriodSerializer(pay_period)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayPeriod',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Pay period not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch pay periods by company ID"""
        company_id = request.query_params.get('company_id')

        if not company_id:
            return Response(
                {"error": "company_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = PayPeriod.objects.filter(company_id=company_id).select_related('company')
            serializer = PayPeriodListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayPeriod',
                record_id=f"company_{company_id}"
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Failed to fetch pay periods for company"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_status(self, request):
        """Fetch pay periods by status"""
        status_filter = request.query_params.get('status')
        company_id = request.query_params.get('company_id')

        if not status_filter:
            return Response(
                {"error": "status parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = PayPeriod.objects.filter(status=status_filter).select_related('company')

            if company_id:
                queryset = queryset.filter(company_id=company_id)

            serializer = PayPeriodListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayPeriod',
                record_id=f"status_{status_filter}" + (f"_company_{company_id}" if company_id else "")
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Failed to fetch pay periods by status"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['pay-period'],['create'])
    @action(detail=False, methods=['post'])
    def create_pay_period(self, request):
        """Create new pay period"""
        serializer = PayPeriodSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    pay_period = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='PayPeriod',
                        record_id=str(pay_period.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except ValidationError as e:
                return Response(
                    {"error": str(e)},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except Exception as e:
                return Response(
                    {"error": "Failed to create pay period"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['pay-period'],['update'])
    @action(detail=True, methods=['put'])
    def update_pay_period(self, request, pk=None):
        """Update pay period"""
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)

            # Get old data for change tracking
            old_data = PayPeriodSerializer(pay_period).data

            serializer = PayPeriodSerializer(pay_period, data=request.data)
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
                        model_name='PayPeriod',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Pay period not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['pay-period'],['update'])
    @action(detail=True, methods=['patch'])
    def partial_update_pay_period(self, request, pk=None):
        """Partially update pay period"""
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)

            # Get old data for change tracking
            old_data = PayPeriodSerializer(pay_period).data

            serializer = PayPeriodSerializer(pay_period, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = PayPeriodSerializer(pay_period).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayPeriod',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Pay period not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['pay-period'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_pay_period(self, request, pk=None):
        """Delete pay period"""
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)

            # Check if pay period can be deleted
            if pay_period.status in ['PROCESSING', 'CLOSED', 'FINALIZED']:
                return Response(
                    {"error": f"Cannot delete pay period with status '{pay_period.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            pay_period_data = PayPeriodSerializer(pay_period).data

            with transaction.atomic():
                pay_period.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='PayPeriod',
                    record_id=str(pk),
                    changes=pay_period_data
                )

                return Response(
                    {"message": "Pay period deleted successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )
        except Exception as e:
            return Response(
                {"error": "Pay period not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['pay-period'],['update'])
    @action(detail=True, methods=['post'])
    def update_status(self, request, pk=None):
        """Update pay period status with validation"""
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)

            # Get old data for change tracking
            old_data = PayPeriodSerializer(pay_period).data

            serializer = PayPeriodStatusUpdateSerializer(pay_period, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = PayPeriodSerializer(pay_period).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayPeriod',
                        record_id=str(pk),
                        changes={
                            'action': 'STATUS_UPDATE',
                            **changes  # type: ignore
                        }
                    )

                    return Response(PayPeriodSerializer(pay_period).data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Pay period not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def get_status_choices(self, request):
        """Get available status choices"""
        choices = PayPeriod.STATUS_CHOICES

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayPeriod',
            record_id='status_choices'
        )

        return Response({
            "choices": [{"value": choice[0], "label": choice[1]} for choice in choices]
        }, status=status.HTTP_200_OK)

    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def get_active_periods(self, request):
        """Get active (OPEN) pay periods"""
        companies,locations = PrivateUserData._get_user_company_and_location(request)

        queryset = PayPeriod.objects.filter(status='OPEN').select_related('company')
        queryset = queryset.filter(company__in=companies)

        serializer = PayPeriodListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayPeriod',
            record_id='active_periods'
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['pay-period'],['view'])
    @action(detail=False, methods=['get'])
    def get_current_period(self, request):
        """Get current pay period for a company"""
        company_id = request.query_params.get('company_id')

        if not company_id:
            return Response(
                {"error": "company_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            current_date = timezone.now().date()

            # Find pay period that contains current date
            pay_period = PayPeriod.objects.filter(
                company_id=company_id,
                start_date__lte=current_date,
                end_date__gte=current_date
            ).select_related('company').first()

            if pay_period:
                serializer = PayPeriodSerializer(pay_period)

                # Log the read action
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='PayPeriod',
                    record_id=f"current_period_company_{company_id}"
                )

                return Response(serializer.data, status=status.HTTP_200_OK)
            else:
                return Response(
                    {"error": "No current pay period found for this company"},
                    status=status.HTTP_404_NOT_FOUND
                )
        except Exception as e:
            return Response(
                {"error": "Failed to fetch current pay period"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['pay-period'],['create'])
    @action(detail=False, methods=['post'])
    def generate_periods(self, request):
        """Generate pay periods for a company based on payroll settings"""
        import datetime  # Local import to avoid conflicts

        company_id = request.data.get('company_id')
        start_date = request.data.get('start_date')
        periods_count = request.data.get('periods_count', 12)

        if not company_id:
            return Response(
                {"error": "company_id is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not start_date:
            return Response(
                {"error": "start_date is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            company = get_object_or_404(Company, id=company_id)

            # Get company's payroll settings
            try:
                payroll_settings = PayrollSettings.objects.get(company=company)
            except PayrollSettings.DoesNotExist:
                return Response(
                    {"error": "Company does not have payroll settings configured"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            created_periods = []

            try:
                current_start = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
                current_start_day = current_start.day
            except ValueError:
                return Response(
                    {"error": "Invalid start_date format. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                for i in range(periods_count):
                    try:
                        # Calculate period dates based on frequency
                        if payroll_settings.payroll_frequency == 'WEEKLY':
                            period_end = current_start + datetime.timedelta(days=6)  # 7 days total
                            period_name = f"Week {i + 1} - {current_start.year}"
                            payment_date = period_end + datetime.timedelta(days=3)

                        elif payroll_settings.payroll_frequency == 'BI_WEEKLY':
                            period_end = current_start + datetime.timedelta(days=13)  # 14 days total
                            period_name = f"Bi-Week {i + 1} - {current_start.year}"
                            payment_date = period_end + datetime.timedelta(days=3)

                        elif payroll_settings.payroll_frequency in ['MONTHLY', 'SEMI_MONTHLY']:
                            # Monthly period - go to end of current month
                            if current_start.month == 12:
                                next_month_start = current_start.replace(year=current_start.year + 1, month=1, day=current_start_day-1)
                            else:
                                next_month_start = current_start.replace(month=current_start.month + 1, day=current_start_day-1)

                            period_end = next_month_start - datetime.timedelta(days=1)
                            period_name = current_start.strftime('%B %Y')
                            payment_date = period_end + datetime.timedelta(days=payroll_settings.default_payment_date)

                        else:
                            # Default to monthly for other frequencies
                            if current_start.month == 12:
                                next_month_start = current_start.replace(year=current_start.year + 1, month=1, day=1)
                            else:
                                next_month_start = current_start.replace(month=current_start.month + 1, day=1)

                            period_end = next_month_start - datetime.timedelta(days=1)
                            period_name = current_start.strftime('%B %Y')
                            payment_date = period_end + datetime.timedelta(days=5)

                        # Check if period already exists
                        if not PayPeriod.objects.filter(company=company, period_name=period_name).exists():
                            pay_period = PayPeriod.objects.create(
                                company=company,
                                period_name=period_name,
                                start_date=current_start,
                                end_date=period_end,
                                payment_date=payment_date,
                                status='OPEN'
                            )
                            created_periods.append(PayPeriodSerializer(pay_period).data)

                        # Move to next period
                        if payroll_settings.payroll_frequency in ['MONTHLY', 'SEMI_MONTHLY']:
                            current_start = next_month_start  # type: ignore
                        else:
                            current_start = period_end + datetime.timedelta(days=1)

                    except Exception as e:
                        # Log individual period creation errors but continue
                        continue

            # Log the create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='PayPeriod',
                record_id=f"bulk_generate_company_{company_id}",
                changes={
                    'action': 'GENERATE_PERIODS',
                    'company_id': company_id,
                    'periods_created': len(created_periods),
                    'start_date': start_date,
                    'periods_count': periods_count
                }
            )

            return Response({
                "message": f"Generated {len(created_periods)} pay periods",
                "periods": created_periods
            }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['pay-period'],['update'])
    @action(detail=False, methods=['post'])
    def bulk_status_update(self, request):
        """Bulk update status of multiple pay periods"""
        period_ids = request.data.get('period_ids', [])
        new_status = request.data.get('status')

        if not period_ids:
            return Response(
                {"error": "period_ids list is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not new_status:
            return Response(
                {"error": "status is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            updated_periods = []

            with transaction.atomic():
                for period_id in period_ids:
                    try:
                        pay_period = PayPeriod.objects.get(id=period_id)

                        # Get old data for change tracking
                        old_data = PayPeriodSerializer(pay_period).data

                        # Update status with validation
                        serializer = PayPeriodStatusUpdateSerializer(
                            pay_period,
                            data={'status': new_status},
                            partial=True
                        )

                        if serializer.is_valid():
                            serializer.save()

                            # Get new data and compare for changes
                            new_data = PayPeriodSerializer(pay_period).data
                            changes = self._get_changes(old_data, new_data)

                            # Log individual updates
                            self.log_action(
                                request=request,
                                action='UPDATE',
                                model_name='PayPeriod',
                                record_id=str(period_id),
                                changes={
                                    'action': 'BULK_STATUS_UPDATE',
                                    **changes  # type: ignore
                                }
                            )

                            updated_periods.append(new_data)
                        else:
                            return Response(
                                {"error": f"Validation failed for period {period_id}: {serializer.errors}"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    except PayPeriod.DoesNotExist:
                        return Response(
                            {"error": f"Pay period {period_id} not found"},
                            status=status.HTTP_404_NOT_FOUND
                        )

            return Response({
                "message": f"Updated {len(updated_periods)} pay periods",
                "updated_periods": updated_periods
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )