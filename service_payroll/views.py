import datetime
from datetime import timedelta
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.core.exceptions import ValidationError
from .audit_utils import AuditLogMixin
from .models import *
from .serializers import *
from business_company.models import Company

class PayrollSettingsViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing payroll settings.
    Handles company-specific payroll configurations.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return PayrollSettings.objects.select_related('company').all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll settings"""
        queryset = self.get_queryset()
        serializer = PayrollSettingsListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='all'
        )
        
        return Response(serializer.data, status=status.HTTP_200_OK)
    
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
    
    @action(detail=False, methods=['post'])
    def create_payroll_settings(self, request):
        """Create new payroll settings"""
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
                    {"error": str(e)}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            except Exception as e:
                return Response(
                    {"error": "Failed to create payroll settings"}, 
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_payroll_settings(self, request, pk=None):
        """Update payroll settings"""
        try:
            payroll_settings = get_object_or_404(PayrollSettings, id=pk)
            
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
        except Exception as e:
            return Response(
                {"error": "Payroll settings not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['delete'])
    def delete_payroll_settings(self, request, pk=None):
        """Delete payroll settings"""
        try:
            payroll_settings = get_object_or_404(PayrollSettings, id=pk)
            
            # Get data for logging before deleting
            payroll_settings_data = PayrollSettingsSerializer(payroll_settings).data
            
            with transaction.atomic():
                payroll_settings.delete()
                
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
        except Exception as e:
            return Response(
                {"error": "Payroll settings not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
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
    
    @action(detail=False, methods=['get'])
    def get_companies_without_settings(self, request):
        """Get companies that don't have payroll settings configured"""
        companies_with_settings = PayrollSettings.objects.values_list('company_id', flat=True)
        companies_without_settings = Company.objects.exclude(
            id__in=companies_with_settings
        ).values('id', 'name', 'short_name')
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSettings',
            record_id='companies_without_settings'
        )
        
        return Response(list(companies_without_settings), status=status.HTTP_200_OK)
    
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
                    record_id=str(new_settings.id),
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

class PayPeriodViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing pay periods.
    Handles payroll period management and processing.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return PayPeriod.objects.select_related('company').all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all pay periods"""
        queryset = self.get_queryset()
        serializer = PayPeriodListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayPeriod',
            record_id='all'
        )
        
        return Response(serializer.data, status=status.HTTP_200_OK)
    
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
                            **changes
                        }
                    )
                    
                    return Response(PayPeriodSerializer(pay_period).data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Pay period not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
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
    
    @action(detail=False, methods=['get'])
    def get_active_periods(self, request):
        """Get active (OPEN) pay periods"""
        company_id = request.query_params.get('company_id')
        
        queryset = PayPeriod.objects.filter(status='OPEN').select_related('company')
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        
        serializer = PayPeriodListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='PayPeriod',
            record_id='active_periods' + (f"_company_{company_id}" if company_id else "")
        )
        
        return Response(serializer.data, status=status.HTTP_200_OK)
    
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
                            period_name = f"Week {i+1} - {current_start.year}"
                            payment_date = period_end + datetime.timedelta(days=3)
                            
                        elif payroll_settings.payroll_frequency == 'BI_WEEKLY':
                            period_end = current_start + datetime.timedelta(days=13)  # 14 days total
                            period_name = f"Bi-Week {i+1} - {current_start.year}"
                            payment_date = period_end + datetime.timedelta(days=3)
                            
                        elif payroll_settings.payroll_frequency in ['MONTHLY', 'SEMI_MONTHLY']:
                            # Monthly period - go to end of current month
                            if current_start.month == 12:
                                next_month_start = current_start.replace(year=current_start.year + 1, month=1, day=1)
                            else:
                                next_month_start = current_start.replace(month=current_start.month + 1, day=1)
                            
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
                            current_start = next_month_start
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
                                    **changes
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