from datetime import datetime,date
from django.db.models import Q,Max,Min
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import IntegrityError, transaction
from django.core.exceptions import ValidationError
from .audit_utils import AuditLogMixin
from .models import *
from .serializers import *
from business_company.models import Company
from .utils import SalaryStructureUtils,PayrollCalculationUtils,SalaryStructureValidator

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
                            **changes # type: ignore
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
                            current_start = next_month_start # type: ignore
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
                                    **changes # type: ignore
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
class SalaryGradeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary grades.
    Handles company-specific compensation level management.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return SalaryGrade.objects.select_related('company').all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary grades"""
        queryset = self.get_queryset()
        serializer = SalaryGradeListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryGrade',
            record_id='all'
        )
        
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['get'])
    def fetch_salary_grade(self, request, pk=None):
        """Fetch salary grade by ID"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)
            serializer = SalaryGradeSerializer(salary_grade)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=str(pk)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch salary grades by company ID"""
        company_id = request.query_params.get('company_id')
        
        if not company_id:
            return Response(
                {"error": "company_id parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            queryset = SalaryGrade.objects.filter(company_id=company_id).select_related('company')
            serializer = SalaryGradeListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=f"company_{company_id}"
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Failed to fetch salary grades for company"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_active_grades(self, request):
        """Fetch active salary grades"""
        company_id = request.query_params.get('company_id')
        
        queryset = SalaryGrade.objects.filter(is_active=True).select_related('company')
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        
        serializer = SalaryGradeListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryGrade',
            record_id='active_grades' + (f"_company_{company_id}" if company_id else "")
        )
        
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['get'])
    def fetch_by_salary_range(self, request):
        """Fetch salary grades by salary range"""
        company_id = request.query_params.get('company_id')
        min_salary = request.query_params.get('min_salary')
        max_salary = request.query_params.get('max_salary')
        
        queryset = SalaryGrade.objects.select_related('company')
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        
        if min_salary:
            try:
                min_sal = float(min_salary)
                queryset = queryset.filter(min_salary__gte=min_sal)
            except ValueError:
                return Response(
                    {"error": "Invalid min_salary value"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        if max_salary:
            try:
                max_sal = float(max_salary)
                queryset = queryset.filter(max_salary__lte=max_sal)
            except ValueError:
                return Response(
                    {"error": "Invalid max_salary value"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        serializer = SalaryGradeListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryGrade',
            record_id=f"salary_range_{min_salary}_{max_salary}" + (f"_company_{company_id}" if company_id else "")
        )
        
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['post'])
    def create_salary_grade(self, request):
        """Create new salary grade"""
        serializer = SalaryGradeSerializer(data=request.data)
        
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    salary_grade = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryGrade',
                        record_id=str(salary_grade.id),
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
                    {"error": "Failed to create salary grade"}, 
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_salary_grade(self, request, pk=None):
        """Update salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)
            
            # Get old data for change tracking
            old_data = SalaryGradeSerializer(salary_grade).data
            
            serializer = SalaryGradeSerializer(salary_grade, data=request.data)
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
                        model_name='SalaryGrade',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['patch'])
    def partial_update_salary_grade(self, request, pk=None):
        """Partially update salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)
            
            # Get old data for change tracking
            old_data = SalaryGradeSerializer(salary_grade).data
            
            serializer = SalaryGradeSerializer(salary_grade, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = SalaryGradeSerializer(salary_grade).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryGrade',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['delete'])
    def delete_salary_grade(self, request, pk=None):
        """Delete salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)
            
            # Get data for logging before deleting
            salary_grade_data = SalaryGradeSerializer(salary_grade).data
            
            with transaction.atomic():
                salary_grade.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryGrade',
                    record_id=str(pk),
                    changes=salary_grade_data
                )
                
                return Response(
                    {"message": "Salary grade deleted successfully"}, 
                    status=status.HTTP_204_NO_CONTENT
                )
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['post'])
    def toggle_status(self, request, pk=None):
        """Toggle active/inactive status of salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)
            
            # Get old data for change tracking
            old_data = SalaryGradeSerializer(salary_grade).data
            
            # Toggle status
            salary_grade.is_active = not salary_grade.is_active
            salary_grade.save()
            
            # Get new data and compare for changes
            new_data = SalaryGradeSerializer(salary_grade).data
            changes = self._get_changes(old_data, new_data)
            
            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='SalaryGrade',
                record_id=str(pk),
                changes={
                    'action': 'TOGGLE_STATUS',
                    **changes
                }
            )
            
            return Response(new_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['post'])
    def bulk_status_update(self, request):
        """Bulk update status of multiple salary grades"""
        grade_ids = request.data.get('grade_ids', [])
        is_active = request.data.get('is_active')
        
        if not grade_ids:
            return Response(
                {"error": "grade_ids list is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if is_active is None:
            return Response(
                {"error": "is_active status is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            updated_grades = []
            
            with transaction.atomic():
                for grade_id in grade_ids:
                    try:
                        salary_grade = SalaryGrade.objects.get(id=grade_id)
                        
                        # Get old data for change tracking
                        old_data = SalaryGradeSerializer(salary_grade).data
                        
                        # Update status
                        salary_grade.is_active = is_active
                        salary_grade.save()
                        
                        # Get new data and compare for changes
                        new_data = SalaryGradeSerializer(salary_grade).data
                        changes = self._get_changes(old_data, new_data)
                        
                        # Log individual updates
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='SalaryGrade',
                            record_id=str(grade_id),
                            changes={
                                'action': 'BULK_STATUS_UPDATE',
                                **changes
                            }
                        )
                        
                        updated_grades.append(new_data)
                    except SalaryGrade.DoesNotExist:
                        return Response(
                            {"error": f"Salary grade {grade_id} not found"}, 
                            status=status.HTTP_404_NOT_FOUND
                        )
            
            return Response({
                "message": f"Updated {len(updated_grades)} salary grades",
                "updated_grades": updated_grades
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": str(e)}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def get_grade_statistics(self, request):
        """Get salary grade statistics for a company"""
        company_id = request.query_params.get('company_id')
        
        if not company_id:
            return Response(
                {"error": "company_id parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            grades = SalaryGrade.objects.filter(company_id=company_id)
            
            stats = {
                'total_grades': grades.count(),
                'active_grades': grades.filter(is_active=True).count(),
                'inactive_grades': grades.filter(is_active=False).count(),
                'min_salary_range': grades.aggregate(
                    min_salary=Min('min_salary'),
                    max_salary=Max('max_salary')
                )
            }
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=f"statistics_company_{company_id}"
            )
            
            return Response(stats, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Failed to fetch statistics"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def clone_grade(self, request):
        """Clone salary grade to another company or within same company"""
        source_grade_id = request.data.get('source_grade_id')
        target_company_id = request.data.get('target_company_id')
        new_grade_code = request.data.get('new_grade_code')
        new_grade_name = request.data.get('new_grade_name')
        
        if not source_grade_id:
            return Response(
                {"error": "source_grade_id is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not target_company_id:
            return Response(
                {"error": "target_company_id is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not new_grade_code:
            return Response(
                {"error": "new_grade_code is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            source_grade = get_object_or_404(SalaryGrade, id=source_grade_id)
            target_company = get_object_or_404(Company, id=target_company_id)
            
            # Check if grade code already exists in target company
            if SalaryGrade.objects.filter(company=target_company, grade_code=new_grade_code).exists():
                return Response(
                    {"error": f"Grade code '{new_grade_code}' already exists in target company"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                # Clone the grade
                new_grade = SalaryGrade.objects.create(
                    company=target_company,
                    grade_name=new_grade_name or source_grade.grade_name,
                    grade_code=new_grade_code,
                    min_salary=source_grade.min_salary,
                    max_salary=source_grade.max_salary,
                    description=source_grade.description,
                    is_active=source_grade.is_active
                )
                
                serializer = SalaryGradeSerializer(new_grade)
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryGrade',
                    record_id=str(new_grade.id),
                    changes={
                        'action': 'CLONE',
                        'source_id': str(source_grade_id),
                        'source_company': source_grade.company.name,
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
    
    @action(detail=False, methods=['get'])
    def search_grades(self, request):
        """Search salary grades by name or code"""
        search_term = request.query_params.get('search')
        company_id = request.query_params.get('company_id')
        
        if not search_term:
            return Response(
                {"error": "search parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            queryset = SalaryGrade.objects.select_related('company')
            
            if company_id:
                queryset = queryset.filter(company_id=company_id)
            
            # Search in grade_name and grade_code
            queryset = queryset.filter(
                Q(grade_name__icontains=search_term) | 
                Q(grade_code__icontains=search_term)
            )
            
            serializer = SalaryGradeListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=f"search_{search_term}" + (f"_company_{company_id}" if company_id else "")
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Search failed"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
class AllowanceTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing allowance types.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return AllowanceType.objects.all().select_related('company')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all allowance types"""
        try:
            queryset = self.get_queryset()
            serializer = AllowanceTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch allowance types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_allowance_type(self, request, pk=None):
        """Fetch a single allowance type"""
        try:
            allowance_type = get_object_or_404(AllowanceType, pk=pk)
            serializer = AllowanceTypeSerializer(allowance_type)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id=str(pk)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Allowance type not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch allowance types by company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset().filter(company_id=company_id)
            serializer = AllowanceTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id=f'company_{company_id}'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch allowance types for company: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_active(self, request):
        """Fetch only active allowance types"""
        try:
            queryset = self.get_queryset().filter(is_active=True)
            serializer = AllowanceTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id='active_only'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch active allowance types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_allowance_type(self, request):
        """Create a new allowance type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid JSON data"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            serializer = AllowanceTypeSerializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    allowance_type = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='AllowanceType',
                        record_id=str(allowance_type.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid JSON data"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate allowance code for this company"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to create allowance type: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['put'])
    def update_allowance_type(self, request, pk=None):
        """Update an allowance type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            allowance_type = get_object_or_404(AllowanceType, pk=pk)
            
            # Get old data for change tracking
            old_data = AllowanceTypeSerializer(allowance_type).data
            
            serializer = AllowanceTypeSerializer(allowance_type, data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    updated_allowance_type = serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = AllowanceTypeSerializer(updated_allowance_type).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='AllowanceType',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate allowance code for this company"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update allowance type: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['patch'])
    def partial_update_allowance_type(self, request, pk=None):
        """Partially update an allowance type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            allowance_type = get_object_or_404(AllowanceType, pk=pk)
            
            # Get old data for change tracking
            old_data = AllowanceTypeSerializer(allowance_type).data
            
            serializer = AllowanceTypeSerializer(allowance_type, data=request.data, partial=True)
            
            if serializer.is_valid():
                with transaction.atomic():
                    updated_allowance_type = serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = AllowanceTypeSerializer(updated_allowance_type).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='AllowanceType',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate allowance code for this company"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update allowance type: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['delete'])
    def delete_allowance_type(self, request, pk=None):
        """Delete an allowance type"""
        try:
            allowance_type = get_object_or_404(AllowanceType, pk=pk)
            
            # Get data for logging before deleting
            allowance_type_data = AllowanceTypeSerializer(allowance_type).data
            
            with transaction.atomic():
                allowance_type.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='AllowanceType',
                    record_id=str(pk),
                    changes=allowance_type_data
                )
                
                return Response(
                    {"message": "Allowance type deleted successfully"}, 
                    status=status.HTTP_204_NO_CONTENT
                )
                
        except Exception as e:
            return Response(
                {"error": f"Failed to delete allowance type: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle active status of an allowance type"""
        try:
            allowance_type = get_object_or_404(AllowanceType, pk=pk)
            
            # Get old data for change tracking
            old_data = AllowanceTypeSerializer(allowance_type).data
            
            with transaction.atomic():
                allowance_type.is_active = not allowance_type.is_active
                allowance_type.save()
                
                # Get new data and compare for changes
                new_data = AllowanceTypeSerializer(allowance_type).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='AllowanceType',
                    record_id=str(pk),
                    changes=changes
                )
                
                return Response(
                    {
                        "message": f"Allowance type {'activated' if allowance_type.is_active else 'deactivated'} successfully",
                        "is_active": allowance_type.is_active
                    }, 
                    status=status.HTTP_200_OK
                )
                
        except Exception as e:
            return Response(
                {"error": f"Failed to toggle allowance type status: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """Bulk create allowance types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            if not isinstance(request.data, list):
                return Response(
                    {"error": "Expected a list of allowance type data"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            created_allowance_types = []
            errors = []
            
            with transaction.atomic():
                for i, allowance_type_data in enumerate(request.data):
                    serializer = AllowanceTypeSerializer(data=allowance_type_data)
                    
                    if serializer.is_valid():
                        allowance_type = serializer.save()
                        created_allowance_types.append(serializer.data)
                        
                        # Log individual create actions
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='AllowanceType',
                            record_id=str(allowance_type.id),
                            changes=serializer.data
                        )
                    else:
                        errors.append({
                            "index": i,
                            "errors": serializer.errors
                        })
                
                if errors:
                    return Response(
                        {
                            "error": "Some allowance types could not be created",
                            "created": created_allowance_types,
                            "errors": errors
                        }, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                return Response(
                    {
                        "message": f"Successfully created {len(created_allowance_types)} allowance types",
                        "created": created_allowance_types
                    }, 
                    status=status.HTTP_201_CREATED
                )
                
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk create allowance types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['patch'])
    def bulk_update_status(self, request):
        """Bulk update active status of allowance types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            allowance_type_ids = request.data.get('allowance_type_ids', [])
            is_active = request.data.get('is_active', True)
            
            if not allowance_type_ids:
                return Response(
                    {"error": "allowance_type_ids is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            updated_count = 0
            
            with transaction.atomic():
                for allowance_type_id in allowance_type_ids:
                    try:
                        allowance_type = AllowanceType.objects.get(pk=allowance_type_id)
                        old_data = AllowanceTypeSerializer(allowance_type).data
                        
                        allowance_type.is_active = is_active
                        allowance_type.save()
                        
                        new_data = AllowanceTypeSerializer(allowance_type).data
                        changes = self._get_changes(old_data, new_data)
                        
                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='AllowanceType',
                            record_id=str(allowance_type_id),
                            changes=changes
                        )
                        
                        updated_count += 1
                        
                    except AllowanceType.DoesNotExist:
                        continue
                
                return Response(
                    {
                        "message": f"Successfully updated {updated_count} allowance types",
                        "updated_count": updated_count,
                        "is_active": is_active
                    }, 
                    status=status.HTTP_200_OK
                )
                
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk update allowance types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
class DeductionTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing deduction types.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return DeductionType.objects.all().select_related('company')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all deduction types"""
        try:
            queryset = self.get_queryset()
            serializer = DeductionTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch deduction types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_deduction_type(self, request, pk=None):
        """Fetch a single deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            serializer = DeductionTypeSerializer(deduction_type)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id=str(pk)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Deduction type not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch deduction types by company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset().filter(company_id=company_id)
            serializer = DeductionTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id=f'company_{company_id}'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch deduction types for company: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_active(self, request):
        """Fetch only active deduction types"""
        try:
            queryset = self.get_queryset().filter(is_active=True)
            serializer = DeductionTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id='active_only'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch active deduction types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_category(self, request):
        """Fetch deduction types by category"""
        try:
            category = request.query_params.get('category')
            if not category:
                return Response(
                    {"error": "category parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset().filter(category=category)
            serializer = DeductionTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id=f'category_{category}'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch deduction types for category: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_mandatory(self, request):
        """Fetch only mandatory deduction types"""
        try:
            queryset = self.get_queryset().filter(is_mandatory=True)
            serializer = DeductionTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id='mandatory_only'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch mandatory deduction types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_deduction_type(self, request):
        """Create a new deduction type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid JSON data"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            serializer = DeductionTypeSerializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    deduction_type = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='DeductionType',
                        record_id=str(deduction_type.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid JSON data"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate deduction code for this company"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to create deduction type: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['put'])
    def update_deduction_type(self, request, pk=None):
        """Update a deduction type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            
            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data
            
            serializer = DeductionTypeSerializer(deduction_type, data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    updated_deduction_type = serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = DeductionTypeSerializer(updated_deduction_type).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DeductionType',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate deduction code for this company"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update deduction type: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['patch'])
    def partial_update_deduction_type(self, request, pk=None):
        """Partially update a deduction type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            
            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data
            
            serializer = DeductionTypeSerializer(deduction_type, data=request.data, partial=True)
            
            if serializer.is_valid():
                with transaction.atomic():
                    updated_deduction_type = serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = DeductionTypeSerializer(updated_deduction_type).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DeductionType',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate deduction code for this company"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update deduction type: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['delete'])
    def delete_deduction_type(self, request, pk=None):
        """Delete a deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            
            # Get data for logging before deleting
            deduction_type_data = DeductionTypeSerializer(deduction_type).data
            
            with transaction.atomic():
                deduction_type.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='DeductionType',
                    record_id=str(pk),
                    changes=deduction_type_data
                )
                
                return Response(
                    {"message": "Deduction type deleted successfully"}, 
                    status=status.HTTP_204_NO_CONTENT
                )
                
        except Exception as e:
            return Response(
                {"error": f"Failed to delete deduction type: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle active status of a deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            
            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data
            
            with transaction.atomic():
                deduction_type.is_active = not deduction_type.is_active
                deduction_type.save()
                
                # Get new data and compare for changes
                new_data = DeductionTypeSerializer(deduction_type).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='DeductionType',
                    record_id=str(pk),
                    changes=changes
                )
                
                return Response(
                    {
                        "message": f"Deduction type {'activated' if deduction_type.is_active else 'deactivated'} successfully",
                        "is_active": deduction_type.is_active
                    }, 
                    status=status.HTTP_200_OK
                )
                
        except Exception as e:
            return Response(
                {"error": f"Failed to toggle deduction type status: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=True, methods=['patch'])
    def toggle_mandatory_status(self, request, pk=None):
        """Toggle mandatory status of a deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            
            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data
            
            with transaction.atomic():
                deduction_type.is_mandatory = not deduction_type.is_mandatory
                deduction_type.save()
                
                # Get new data and compare for changes
                new_data = DeductionTypeSerializer(deduction_type).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='DeductionType',
                    record_id=str(pk),
                    changes=changes
                )
                
                return Response(
                    {
                        "message": f"Deduction type marked as {'mandatory' if deduction_type.is_mandatory else 'non-mandatory'} successfully",
                        "is_mandatory": deduction_type.is_mandatory
                    }, 
                    status=status.HTTP_200_OK
                )
                
        except Exception as e:
            return Response(
                {"error": f"Failed to toggle deduction type mandatory status: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """Bulk create deduction types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            if not isinstance(request.data, list):
                return Response(
                    {"error": "Expected a list of deduction type data"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            created_deduction_types = []
            errors = []
            
            with transaction.atomic():
                for i, deduction_type_data in enumerate(request.data):
                    serializer = DeductionTypeSerializer(data=deduction_type_data)
                    
                    if serializer.is_valid():
                        deduction_type = serializer.save()
                        created_deduction_types.append(serializer.data)
                        
                        # Log individual create actions
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='DeductionType',
                            record_id=str(deduction_type.id),
                            changes=serializer.data
                        )
                    else:
                        errors.append({
                            "index": i,
                            "errors": serializer.errors
                        })
                
                if errors:
                    return Response(
                        {
                            "error": "Some deduction types could not be created",
                            "created": created_deduction_types,
                            "errors": errors
                        }, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                return Response(
                    {
                        "message": f"Successfully created {len(created_deduction_types)} deduction types",
                        "created": created_deduction_types
                    }, 
                    status=status.HTTP_201_CREATED
                )
                
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk create deduction types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['patch'])
    def bulk_update_status(self, request):
        """Bulk update active status of deduction types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            deduction_type_ids = request.data.get('deduction_type_ids', [])
            is_active = request.data.get('is_active', True)
            
            if not deduction_type_ids:
                return Response(
                    {"error": "deduction_type_ids is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            updated_count = 0
            
            with transaction.atomic():
                for deduction_type_id in deduction_type_ids:
                    try:
                        deduction_type = DeductionType.objects.get(pk=deduction_type_id)
                        old_data = DeductionTypeSerializer(deduction_type).data
                        
                        deduction_type.is_active = is_active
                        deduction_type.save()
                        
                        new_data = DeductionTypeSerializer(deduction_type).data
                        changes = self._get_changes(old_data, new_data)
                        
                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='DeductionType',
                            record_id=str(deduction_type_id),
                            changes=changes
                        )
                        
                        updated_count += 1
                        
                    except DeductionType.DoesNotExist:
                        continue
                
                return Response(
                    {
                        "message": f"Successfully updated {updated_count} deduction types",
                        "updated_count": updated_count,
                        "is_active": is_active
                    }, 
                    status=status.HTTP_200_OK
                )
                
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk update deduction types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['patch'])
    def bulk_update_mandatory_status(self, request):
        """Bulk update mandatory status of deduction types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
                
            deduction_type_ids = request.data.get('deduction_type_ids', [])
            is_mandatory = request.data.get('is_mandatory', True)
            
            if not deduction_type_ids:
                return Response(
                    {"error": "deduction_type_ids is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            updated_count = 0
            
            with transaction.atomic():
                for deduction_type_id in deduction_type_ids:
                    try:
                        deduction_type = DeductionType.objects.get(pk=deduction_type_id)
                        old_data = DeductionTypeSerializer(deduction_type).data
                        
                        deduction_type.is_mandatory = is_mandatory
                        deduction_type.save()
                        
                        new_data = DeductionTypeSerializer(deduction_type).data
                        changes = self._get_changes(old_data, new_data)
                        
                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='DeductionType',
                            record_id=str(deduction_type_id),
                            changes=changes
                        )
                        
                        updated_count += 1
                        
                    except DeductionType.DoesNotExist:
                        continue
                
                return Response(
                    {
                        "message": f"Successfully updated {updated_count} deduction types",
                        "updated_count": updated_count,
                        "is_mandatory": is_mandatory
                    }, 
                    status=status.HTTP_200_OK
                )
                
        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk update deduction types: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

class SalaryStructureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structures.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return SalaryStructure.objects.select_related('company', 'salary_grade').all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary structures"""
        queryset = self.get_queryset()
        serializer = SalaryStructureSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryStructure',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_salary_structure(self, request, pk=None):
        """Fetch a single salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)
            serializer = SalaryStructureDetailSerializer(salary_structure)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_salary_structure(self, request):
        """Create a new salary structure"""
        serializer = SalaryStructureSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                salary_structure = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=str(salary_structure.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_salary_structure(self, request, pk=None):
        """Update a salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)
            
            # Get old data for change tracking
            old_data = SalaryStructureSerializer(salary_structure).data
            
            serializer = SalaryStructureSerializer(salary_structure, data=request.data)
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
                        model_name='SalaryStructure',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_salary_structure(self, request, pk=None):
        """Delete a salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)
            
            # Get data for logging before deleting
            salary_structure_data = SalaryStructureSerializer(salary_structure).data
            
            with transaction.atomic():
                salary_structure.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes=salary_structure_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def get_related_data(self, request):
        """Get related data for salary structure creation/editing"""
        try:
            # Get companies
            companies = Company.objects.filter(status='ACTIVE')
            companies_data = CompanyListSerializer(companies, many=True).data
            
            # Get salary grades
            salary_grades = SalaryGrade.objects.filter(is_active=True)
            salary_grades_data = SalaryGradeListSerializer(salary_grades, many=True).data
            
            data = {
                'companies': companies_data,
                'salary_grades': salary_grades_data
            }
            
            return Response(data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class SalaryStructureAllowanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structure allowances.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return SalaryStructureAllowance.objects.select_related(
            'salary_structure', 'allowance_type'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary structure allowances"""
        queryset = self.get_queryset()
        serializer = SalaryStructureAllowanceSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryStructureAllowance',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def fetch_by_structure(self, request):
        """Fetch allowances for a specific salary structure"""
        structure_id = request.query_params.get('structure_id')
        if not structure_id:
            return Response({"error": "structure_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = self.get_queryset().filter(salary_structure_id=structure_id)
            serializer = SalaryStructureAllowanceSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructureAllowance',
                record_id=f'structure_{structure_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['get'])
    def fetch_allowance(self, request, pk=None):
        """Fetch a single salary structure allowance"""
        try:
            allowance = get_object_or_404(SalaryStructureAllowance, pk=pk)
            serializer = SalaryStructureAllowanceSerializer(allowance)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructureAllowance',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_allowance(self, request):
        """Create a new salary structure allowance"""
        serializer = SalaryStructureAllowanceSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                allowance = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructureAllowance',
                    record_id=str(allowance.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_allowance(self, request, pk=None):
        """Update a salary structure allowance"""
        try:
            allowance = get_object_or_404(SalaryStructureAllowance, pk=pk)
            
            # Get old data for change tracking
            old_data = SalaryStructureAllowanceSerializer(allowance).data
            
            serializer = SalaryStructureAllowanceSerializer(allowance, data=request.data)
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
                        model_name='SalaryStructureAllowance',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_allowance(self, request, pk=None):
        """Delete a salary structure allowance"""
        try:
            allowance = get_object_or_404(SalaryStructureAllowance, pk=pk)
            
            # Get data for logging before deleting
            allowance_data = SalaryStructureAllowanceSerializer(allowance).data
            
            with transaction.atomic():
                allowance.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructureAllowance',
                    record_id=pk,
                    changes=allowance_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def get_allowance_types(self, request):
        """Get available allowance types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            allowance_types = AllowanceType.objects.filter(
                company_id=company_id, 
                is_active=True
            )
            serializer = AllowanceTypeListSerializer(allowance_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class SalaryStructureDeductionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structure deductions.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return SalaryStructureDeduction.objects.select_related(
            'salary_structure', 'deduction_type'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary structure deductions"""
        queryset = self.get_queryset()
        serializer = SalaryStructureDeductionSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryStructureDeduction',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def fetch_by_structure(self, request):
        """Fetch deductions for a specific salary structure"""
        structure_id = request.query_params.get('structure_id')
        if not structure_id:
            return Response({"error": "structure_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = self.get_queryset().filter(salary_structure_id=structure_id)
            serializer = SalaryStructureDeductionSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructureDeduction',
                record_id=f'structure_{structure_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['get'])
    def fetch_deduction(self, request, pk=None):
        """Fetch a single salary structure deduction"""
        try:
            deduction = get_object_or_404(SalaryStructureDeduction, pk=pk)
            serializer = SalaryStructureDeductionSerializer(deduction)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructureDeduction',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_deduction(self, request):
        """Create a new salary structure deduction"""
        serializer = SalaryStructureDeductionSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                deduction = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructureDeduction',
                    record_id=str(deduction.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_deduction(self, request, pk=None):
        """Update a salary structure deduction"""
        try:
            deduction = get_object_or_404(SalaryStructureDeduction, pk=pk)
            
            # Get old data for change tracking
            old_data = SalaryStructureDeductionSerializer(deduction).data
            
            serializer = SalaryStructureDeductionSerializer(deduction, data=request.data)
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
                        model_name='SalaryStructureDeduction',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_deduction(self, request, pk=None):
        """Delete a salary structure deduction"""
        try:
            deduction = get_object_or_404(SalaryStructureDeduction, pk=pk)
            
            # Get data for logging before deleting
            deduction_data = SalaryStructureDeductionSerializer(deduction).data
            
            with transaction.atomic():
                deduction.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructureDeduction',
                    record_id=pk,
                    changes=deduction_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def get_deduction_types(self, request):
        """Get available deduction types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            deduction_types = DeductionType.objects.filter(
                company_id=company_id, 
                is_active=True
            )
            serializer = DeductionTypeListSerializer(deduction_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class SalaryStructureAdvancedViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Advanced operations for salary structures including copying, calculations, and bulk operations.
    """
    permission_classes = [IsAuthenticated]
    
    @action(detail=True, methods=['post'])
    def copy_structure(self, request, pk=None):
        """Copy an existing salary structure with all its components"""
        try:
            source_structure = get_object_or_404(SalaryStructure, pk=pk)
            
            # Get parameters from request
            new_name = request.data.get('new_name')
            company_id = request.data.get('company_id')
            copy_allowances = request.data.get('copy_allowances', True)
            copy_deductions = request.data.get('copy_deductions', True)
            
            if not new_name:
                return Response(
                    {"error": "new_name is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get company if company_id is provided
            company = None
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                except Company.DoesNotExist:
                    return Response(
                        {"error": "Company not found"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Check if structure with same name exists
            target_company = company or source_structure.company
            if SalaryStructure.objects.filter(
                company=target_company, 
                structure_name=new_name
            ).exists():
                return Response(
                    {"error": "A salary structure with this name already exists"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                
                # Copy the structure
                new_structure = SalaryStructureUtils.copy_salary_structure(
                    source_structure=source_structure,
                    new_name=new_name,
                    company=company,
                    copy_allowances=copy_allowances,
                    copy_deductions=copy_deductions
                )
                
                # Log the action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=str(new_structure.id),
                    changes={
                        'action': 'copy_structure',
                        'source_structure_id': source_structure.id,
                        'new_name': new_name,
                        'copy_allowances': copy_allowances,
                        'copy_deductions': copy_deductions
                    }
                )
                
                # Return the new structure
                serializer = SalaryStructureDetailSerializer(new_structure)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=True, methods=['get'])
    def calculate_salary_breakdown(self, request, pk=None):
        """Calculate detailed salary breakdown for a structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            
            # Get custom base salary if provided
            custom_base_salary = request.query_params.get('base_salary')
            if custom_base_salary:
                try:
                    custom_base_salary = Decimal(custom_base_salary)
                except:
                    return Response(
                        {"error": "Invalid base_salary value"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Calculate breakdown
            breakdown = PayrollCalculationUtils.get_salary_breakdown_for_employee(
                structure=structure,
                custom_base_salary=custom_base_salary
            )
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'calculate_salary_breakdown'}
            )
            
            return Response(breakdown)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['get'])
    def validate_structure(self, request, pk=None):
        """Validate if a salary structure is complete and ready for use"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            
            # Validate structure
            validation_result = SalaryStructureValidator.validate_structure_completeness(structure)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'validate_structure'}
            )
            
            return Response(validation_result)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['put'])
    def bulk_update_allowances(self, request, pk=None):
        """Bulk update allowances for a salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            allowances_data = request.data.get('allowances', [])
            
            if not isinstance(allowances_data, list):
                return Response(
                    {"error": "allowances must be a list"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                # Bulk update allowances
                new_allowances = SalaryStructureUtils.bulk_update_allowances(
                    structure=structure,
                    allowances_data=allowances_data
                )
                
                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'bulk_update_allowances',
                        'allowances_count': len(new_allowances),
                        'allowances_data': allowances_data
                    }
                )
                
                # Return updated structure
                serializer = SalaryStructureDetailSerializer(structure)
                return Response(serializer.data)
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def bulk_update_deductions(self, request, pk=None):
        """Bulk update deductions for a salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            deductions_data = request.data.get('deductions', [])
            
            if not isinstance(deductions_data, list):
                return Response(
                    {"error": "deductions must be a list"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                # Bulk update deductions
                new_deductions = SalaryStructureUtils.bulk_update_deductions(
                    structure=structure,
                    deductions_data=deductions_data
                )
                
                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'bulk_update_deductions',
                        'deductions_count': len(new_deductions),
                        'deductions_data': deductions_data
                    }
                )
                
                # Return updated structure
                serializer = SalaryStructureDetailSerializer(structure)
                return Response(serializer.data)
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'])
    def compare_structures(self, request):
        """Compare multiple salary structures"""
        try:
            structure_ids = request.data.get('structure_ids', [])
            custom_base_salary = request.data.get('base_salary')
            
            if not structure_ids or len(structure_ids) < 2:
                return Response(
                    {"error": "At least 2 structure IDs are required for comparison"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if custom_base_salary:
                try:
                    custom_base_salary = Decimal(custom_base_salary)
                except:
                    return Response(
                        {"error": "Invalid base_salary value"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get structures and calculate breakdowns
            comparison_data = []
            
            for structure_id in structure_ids:
                try:
                    structure = SalaryStructure.objects.get(pk=structure_id)
                    breakdown = PayrollCalculationUtils.get_salary_breakdown_for_employee(
                        structure=structure,
                        custom_base_salary=custom_base_salary
                    )
                    
                    comparison_data.append({
                        'structure_id': structure.id,
                        'structure_name': structure.structure_name,
                        'company_name': structure.company.name,
                        'breakdown': breakdown
                    })
                    
                except SalaryStructure.DoesNotExist:
                    return Response(
                        {"error": f"Salary structure with ID {structure_id} not found"}, 
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id='comparison',
                changes={
                    'action': 'compare_structures',
                    'structure_ids': structure_ids,
                    'custom_base_salary': str(custom_base_salary) if custom_base_salary else None
                }
            )
            
            return Response({
                'comparison': comparison_data,
                'base_salary_used': str(custom_base_salary) if custom_base_salary else 'structure_default'
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['get'])
    def get_company_structures_summary(self, request):
        """Get summary of all salary structures for a company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            structures = SalaryStructure.objects.filter(company_id=company_id).select_related('salary_grade')
            
            summary_data = []
            for structure in structures:
                breakdown = SalaryStructureUtils.calculate_net_salary(structure)
                summary_data.append({
                    'id': structure.id,
                    'structure_name': structure.structure_name,
                    'salary_grade': structure.salary_grade.grade_name if structure.salary_grade else None,
                    'base_salary': structure.base_salary,
                    'gross_salary': breakdown['gross_salary'],
                    'net_salary': breakdown['net_salary'],
                    'allowances_count': structure.salarystructureallowance_set.count(),
                    'deductions_count': structure.salarystructurededuction_set.count(),
                    'is_active': structure.is_active,
                    'created_at': structure.created_at
                })
            
            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=f'company_{company_id}',
                changes={'action': 'get_company_structures_summary'}
            )
            
            return Response({
                'company_id': company_id,
                'structures': summary_data,
                'total_structures': len(summary_data)
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class EmployeeSalaryStructureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee salary structure assignments.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeSalaryStructure.objects.select_related(
            'employee', 'salary_structure', 'salary_structure__company', 'salary_structure__salary_grade'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee salary structure assignments"""
        queryset = self.get_queryset()
        serializer = EmployeeSalaryStructureSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeSalaryStructure',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_assignment(self, request, pk=None):
        """Fetch a single employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)
            serializer = EmployeeSalaryStructureDetailSerializer(assignment)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch salary structure assignments for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = self.get_queryset().filter(employee_id=employee_id)
            serializer = EmployeeSalaryStructureSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'employee_{employee_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_current_assignment(self, request):
        """Fetch current active salary structure assignment for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            today = timezone.now().date()
            assignment = self.get_queryset().filter(
                employee_id=employee_id,
                effective_from__lte=today,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
            ).first()
            
            if not assignment:
                return Response({"error": "No active salary structure assignment found"}, 
                              status=status.HTTP_404_NOT_FOUND)
            
            serializer = EmployeeSalaryStructureDetailSerializer(assignment)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'current_employee_{employee_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def create_assignment(self, request):
        """Create a new employee salary structure assignment"""
        serializer = EmployeeSalaryStructureSerializer(data=request.data)
        
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    # Validate that no overlapping assignments exist
                    employee_id = serializer.validated_data['employee'].employee_id
                    effective_from = serializer.validated_data['effective_from']
                    effective_to = serializer.validated_data.get('effective_to')
                    
                    # Check for overlapping assignments
                    overlapping = EmployeeSalaryStructure.objects.filter(
                        employee_id=employee_id,
                        is_active=True,
                        effective_from__lte=effective_to if effective_to else date.max,
                    ).filter(
                        models.Q(effective_to__isnull=True) | 
                        models.Q(effective_to__gte=effective_from)
                    )
                    
                    if overlapping.exists():
                        return Response(
                            {"error": "Overlapping salary structure assignment exists"}, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    assignment = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='EmployeeSalaryStructure',
                        record_id=str(assignment.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
                    
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_assignment(self, request, pk=None):
        """Update an employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)
            
            # Get old data for change tracking
            old_data = EmployeeSalaryStructureSerializer(assignment).data
            
            serializer = EmployeeSalaryStructureSerializer(assignment, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    # Validate no overlapping assignments (excluding current one)
                    employee_id = serializer.validated_data['employee'].employee_id
                    effective_from = serializer.validated_data['effective_from']
                    effective_to = serializer.validated_data.get('effective_to')
                    
                    overlapping = EmployeeSalaryStructure.objects.filter(
                        employee_id=employee_id,
                        is_active=True,
                        effective_from__lte=effective_to if effective_to else date.max,
                    ).filter(
                        models.Q(effective_to__isnull=True) | 
                        models.Q(effective_to__gte=effective_from)
                    ).exclude(pk=pk)
                    
                    if overlapping.exists():
                        return Response(
                            {"error": "Overlapping salary structure assignment exists"}, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeSalaryStructure',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_assignment(self, request, pk=None):
        """Delete an employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)
            
            # Get data for logging before deleting
            assignment_data = EmployeeSalaryStructureSerializer(assignment).data
            
            with transaction.atomic():
                assignment.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeSalaryStructure',
                    record_id=pk,
                    changes=assignment_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['post'])
    def deactivate_assignment(self, request, pk=None):
        """Deactivate an employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)
            effective_to = request.data.get('effective_to')
            
            if not effective_to:
                return Response(
                    {"error": "effective_to date is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                effective_to_date = datetime.strptime(effective_to, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if effective_to_date < assignment.effective_from:
                return Response(
                    {"error": "Effective to date cannot be before effective from date"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            old_data = EmployeeSalaryStructureSerializer(assignment).data
            
            with transaction.atomic():
                assignment.effective_to = effective_to_date
                assignment.is_active = False
                assignment.save()
                
                new_data = EmployeeSalaryStructureSerializer(assignment).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeSalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'deactivate_assignment',
                        'changes': changes
                    }
                )
                
                return Response(new_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def get_assignment_history(self, request):
        """Get salary structure assignment history for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            assignments = self.get_queryset().filter(
                employee_id=employee_id
            ).order_by('-effective_from')
            
            serializer = EmployeeSalaryStructureSerializer(assignments, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'history_employee_{employee_id}'
            )
            
            return Response({
                'employee_id': employee_id,
                'assignments': serializer.data,
                'total_assignments': len(serializer.data)
            })
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['get'])
    def get_related_data(self, request):
        """Get related data for salary structure assignment creation/editing"""
        try:
            company_id = request.query_params.get('company_id')
            
            # Get active employees
            employees_queryset = EmployeeBasicInformation.objects.filter(employee_status='Active')
            if company_id:
                employees_queryset = employees_queryset.filter(employee_company_id=company_id)
            employees_data = EmployeeListSerializer(employees_queryset, many=True).data
            
            # Get active salary structures
            structures_queryset = SalaryStructure.objects.filter(is_active=True)
            if company_id:
                structures_queryset = structures_queryset.filter(company_id=company_id)
            structures_data = SalaryStructureListSerializer(structures_queryset, many=True).data
            
            data = {
                'employees': employees_data,
                'salary_structures': structures_data
            }
            
            return Response(data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class EmployeeAllowanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee allowances.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeAllowance.objects.select_related(
            'employee', 'allowance_type', 'allowance_type__allowance_type__company'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee allowances"""
        queryset = self.get_queryset()
        serializer = EmployeeAllowanceSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeAllowance',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_allowance(self, request, pk=None):
        """Fetch a single employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)
            serializer = EmployeeAllowanceSerializer(allowance)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch allowances for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        active_only = request.query_params.get('active_only', 'false').lower() == 'true'
        
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = self.get_queryset().filter(employee_id=employee_id)
            
            if active_only:
                today = timezone.now().date()
                queryset = queryset.filter(
                    effective_from__lte=today,
                    is_active=True
                ).filter(
                    models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
                )
            
            serializer = EmployeeAllowanceSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id=f'employee_{employee_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_allowance(self, request):
        """Create a new employee allowance"""
        serializer = EmployeeAllowanceSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                allowance = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeAllowance',
                    record_id=str(allowance.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_allowance(self, request, pk=None):
        """Update an employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)
            
            # Get old data for change tracking
            old_data = EmployeeAllowanceSerializer(allowance).data
            
            serializer = EmployeeAllowanceSerializer(allowance, data=request.data)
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
                        model_name='EmployeeAllowance',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_allowance(self, request, pk=None):
        """Delete an employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)
            
            # Get data for logging before deleting
            allowance_data = EmployeeAllowanceSerializer(allowance).data
            
            with transaction.atomic():
                allowance.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeAllowance',
                    record_id=pk,
                    changes=allowance_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def bulk_create_allowances(self, request):
        """Bulk create allowances for multiple employees"""
        allowances_data = request.data.get('allowances', [])
        
        if not isinstance(allowances_data, list):
            return Response(
                {"error": "allowances must be a list"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        created_allowances = []
        errors = []
        
        with transaction.atomic():
            for idx, allowance_data in enumerate(allowances_data):
                serializer = EmployeeAllowanceSerializer(data=allowance_data)
                if serializer.is_valid():
                    allowance = serializer.save()
                    created_allowances.append(serializer.data)
                else:
                    errors.append({
                        'index': idx,
                        'data': allowance_data,
                        'errors': serializer.errors
                    })
            
            if errors:
                transaction.set_rollback(True)
                return Response(
                    {"error": "Validation errors", "details": errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Log the bulk create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='EmployeeAllowance',
                record_id='bulk',
                changes={
                    'action': 'bulk_create_allowances',
                    'count': len(created_allowances),
                    'allowances': created_allowances
                }
            )
            
            return Response({
                'message': f'Successfully created {len(created_allowances)} allowances',
                'allowances': created_allowances
            }, status=status.HTTP_201_CREATED)
    
    @action(detail=False, methods=['get'])
    def get_allowance_types(self, request):
        """Get available allowance types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            allowance_types = AllowanceType.objects.filter(
                company_id=company_id, 
                is_active=True
            )
            serializer = AllowanceTypeListSerializer(allowance_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class EmployeeDeductionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee deductions.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeDeduction.objects.select_related(
            'employee', 'deduction_type', 'deduction_type__deduction_type__company'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee deductions"""
        queryset = self.get_queryset()
        serializer = EmployeeDeductionSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeDeduction',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_deduction(self, request, pk=None):
        """Fetch a single employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)
            serializer = EmployeeDeductionSerializer(deduction)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch deductions for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        active_only = request.query_params.get('active_only', 'false').lower() == 'true'
        
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = self.get_queryset().filter(employee_id=employee_id)
            
            if active_only:
                today = timezone.now().date()
                queryset = queryset.filter(
                    effective_from__lte=today,
                    is_active=True
                ).filter(
                    models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
                )
            
            serializer = EmployeeDeductionSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=f'employee_{employee_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_deduction(self, request):
        """Create a new employee deduction"""
        serializer = EmployeeDeductionSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                deduction = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeDeduction',
                    record_id=str(deduction.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_deduction(self, request, pk=None):
        """Update an employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)
            
            # Get old data for change tracking
            old_data = EmployeeDeductionSerializer(deduction).data
            
            serializer = EmployeeDeductionSerializer(deduction, data=request.data)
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
                        model_name='EmployeeDeduction',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_deduction(self, request, pk=None):
        """Delete an employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)
            
            # Get data for logging before deleting
            deduction_data = EmployeeDeductionSerializer(deduction).data
            
            with transaction.atomic():
                deduction.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeDeduction',
                    record_id=pk,
                    changes=deduction_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def bulk_create_deductions(self, request):
        """Bulk create deductions for multiple employees"""
        deductions_data = request.data.get('deductions', [])
        
        if not isinstance(deductions_data, list):
            return Response(
                {"error": "deductions must be a list"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        created_deductions = []
        errors = []
        
        with transaction.atomic():
            for idx, deduction_data in enumerate(deductions_data):
                serializer = EmployeeDeductionSerializer(data=deduction_data)
                if serializer.is_valid():
                    deduction = serializer.save()
                    created_deductions.append(serializer.data)
                else:
                    errors.append({
                        'index': idx,
                        'data': deduction_data,
                        'errors': serializer.errors
                    })
            
            if errors:
                transaction.set_rollback(True)
                return Response(
                    {"error": "Validation errors", "details": errors}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Log the bulk create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id='bulk',
                changes={
                    'action': 'bulk_create_deductions',
                    'count': len(created_deductions),
                    'deductions': created_deductions
                }
            )
            
            return Response({
                'message': f'Successfully created {len(created_deductions)} deductions',
                'deductions': created_deductions
            }, status=status.HTTP_201_CREATED)
    
    @action(detail=False, methods=['get'])
    def get_deduction_types(self, request):
        """Get available deduction types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            deduction_types = DeductionType.objects.filter(
                company_id=company_id, 
                is_active=True
            )
            serializer = DeductionTypeListSerializer(deduction_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class EmployeeSalaryManagementViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Advanced operations for employee salary management including salary calculations and reports.
    """
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['get'])
    def get_employee_salary_breakdown(self, request):
        """Get complete salary breakdown for an employee"""
        employee_id = request.query_params.get('employee_id')
        calculation_date = request.query_params.get('date')
        
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, 
                          status=status.HTTP_400_BAD_REQUEST)
        
        try:
            if calculation_date:
                calc_date = datetime.strptime(calculation_date, '%Y-%m-%d').date()
            else:
                calc_date = timezone.now().date()
            
            # Get current salary structure
            salary_assignment = EmployeeSalaryStructure.objects.filter(
                employee_id=employee_id,
                effective_from__lte=calc_date,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=calc_date)
            ).first()
            
            if not salary_assignment:
                return Response(
                    {"error": "No active salary structure found for this employee"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get active allowances
            allowances = EmployeeAllowance.objects.filter(
                employee_id=employee_id,
                effective_from__lte=calc_date,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=calc_date)
            )
            
            # Get active deductions
            deductions = EmployeeDeduction.objects.filter(
                employee_id=employee_id,
                effective_from__lte=calc_date,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=calc_date)
            )
            
            # Calculate breakdown
            base_salary = salary_assignment.actual_base_salary
            total_allowances = sum(allowance.amount for allowance in allowances)
            total_deductions = sum(deduction.amount for deduction in deductions)
            gross_salary = base_salary + total_allowances
            net_salary = gross_salary - total_deductions
            
            breakdown = {
                'employee_id': employee_id,
                'calculation_date': calc_date.isoformat(),
                'salary_structure': {
                    'id': salary_assignment.salary_structure.id,
                    'name': salary_assignment.salary_structure.structure_name,
                    'effective_from': salary_assignment.effective_from.isoformat(),
                    'effective_to': salary_assignment.effective_to.isoformat() if salary_assignment.effective_to else None,
                },
                'base_salary': float(base_salary),
                'allowances': [
                    {
                        'id': allowance.id,
                        'type': allowance.allowance_type.allowance_type.allowance_name,
                        'amount': float(allowance.amount)
                    } for allowance in allowances
                ],
                'deductions': [
                    {
                        'id': deduction.id,
                        'type': deduction.deduction_type.deduction_type.deduction_name,
                        'amount': float(deduction.amount)
                    } for deduction in deductions
                ],
                'totals': {
                    'total_allowances': float(total_allowances),
                    'total_deductions': float(total_deductions),
                    'gross_salary': float(gross_salary),
                    'net_salary': float(net_salary)
                }
            }
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryManagement',
                record_id=f'breakdown_{employee_id}',
                changes={'action': 'get_employee_salary_breakdown'}
            )
            
            return Response(breakdown)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['get'])
    def get_employees_without_salary_structure(self, request):
        """Get employees who don't have active salary structure assignments"""
        company_id = request.query_params.get('company_id')
        
        try:
            today = timezone.now().date()
            
            # Get employees with active salary structures
            employees_with_structures = EmployeeSalaryStructure.objects.filter(
                effective_from__lte=today,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
            ).values_list('employee_id', flat=True)
            
            # Get employees without structures
            employees_query = EmployeeBasicInformation.objects.filter(
                employee_status='Active'
            ).exclude(employee_id__in=employees_with_structures)
            
            if company_id:
                employees_query = employees_query.filter(employee_company_id=company_id)
            
            serializer = EmployeeListSerializer(employees_query, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryManagement',
                record_id='employees_without_structures',
                changes={'action': 'get_employees_without_salary_structure'}
            )
            
            return Response({
                'employees': serializer.data,
                'count': len(serializer.data)
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['post'])
    def assign_salary_structure_to_employees(self, request):
        """Bulk assign salary structure to multiple employees"""
        employee_ids = request.data.get('employee_ids', [])
        salary_structure_id = request.data.get('salary_structure_id')
        effective_from = request.data.get('effective_from')
        custom_base_salary = request.data.get('custom_base_salary')
        
        if not employee_ids or not salary_structure_id or not effective_from:
            return Response(
                {"error": "employee_ids, salary_structure_id, and effective_from are required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            effective_from_date = datetime.strptime(effective_from, '%Y-%m-%d').date()
            salary_structure = get_object_or_404(SalaryStructure, pk=salary_structure_id)
            
            created_assignments = []
            errors = []
            
            with transaction.atomic():
                for employee_id in employee_ids:
                    try:
                        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                        
                        # Check for overlapping assignments
                        overlapping = EmployeeSalaryStructure.objects.filter(
                            employee_id=employee_id,
                            is_active=True,
                            effective_from__lte=effective_from_date,
                        ).filter(
                            models.Q(effective_to__isnull=True) | 
                            models.Q(effective_to__gte=effective_from_date)
                        )
                        
                        if overlapping.exists():
                            errors.append({
                                'employee_id': employee_id,
                                'error': 'Overlapping salary structure assignment exists'
                            })
                            continue
                        
                        assignment = EmployeeSalaryStructure.objects.create(
                            employee=employee,
                            salary_structure=salary_structure,
                            effective_from=effective_from_date,
                            custom_base_salary=Decimal(custom_base_salary) if custom_base_salary else None,
                            is_active=True
                        )
                        
                        created_assignments.append({
                            'id': assignment.id,
                            'employee_id': employee_id,
                            'salary_structure_id': salary_structure_id,
                            'effective_from': effective_from
                        })
                        
                    except EmployeeBasicInformation.DoesNotExist:
                        errors.append({
                            'employee_id': employee_id,
                            'error': 'Employee not found'
                        })
                
                if errors and not created_assignments:
                    transaction.set_rollback(True)
                    return Response(
                        {"error": "No assignments could be created", "details": errors}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Log the bulk action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeSalaryStructure',
                    record_id='bulk_assign',
                    changes={
                        'action': 'assign_salary_structure_to_employees',
                        'assignments_created': len(created_assignments),
                        'errors': len(errors),
                        'assignments': created_assignments,
                        'errors_detail': errors
                    }
                )
                
                return Response({
                    'message': f'Successfully created {len(created_assignments)} assignments',
                    'assignments': created_assignments,
                    'errors': errors
                }, status=status.HTTP_201_CREATED)
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

class TaxBracketViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing tax brackets with comprehensive audit logging.
    
    Tax brackets are used for progressive tax calculation and are company-specific.
    All operations are logged for compliance and audit purposes.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        """Get base queryset for tax brackets"""
        return TaxBracket.objects.select_related('company').all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """
        Fetch all tax brackets with optional filtering
        
        Query Parameters:
        - company: Filter by company ID
        - is_active: Filter by active status (true/false)
        - effective_date: Filter by effective date (YYYY-MM-DD)
        """
        try:
            queryset = self.get_queryset()
            
            # Apply filters
            company_id = request.query_params.get('company')
            if company_id:
                queryset = queryset.filter(company_id=company_id)
            
            is_active = request.query_params.get('is_active')
            if is_active is not None:
                is_active_bool = is_active.lower() == 'true'
                queryset = queryset.filter(is_active=is_active_bool)
            
            effective_date = request.query_params.get('effective_date')
            if effective_date:
                queryset = queryset.filter(
                    effective_from__lte=effective_date,
                    effective_to__gte=effective_date
                ) | queryset.filter(
                    effective_from__lte=effective_date,
                    effective_to__isnull=True
                )
            
            # Order by company and min_amount
            queryset = queryset.order_by('company__name', 'min_amount')
            
            serializer = TaxBracketListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TaxBracket',
                record_id='all',
                changes={'filters': request.query_params.dict(), 'count': queryset.count()}
            )
            
            return Response({
                'count': queryset.count(),
                'results': serializer.data
            })
            
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch tax brackets: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_tax_bracket(self, request, pk=None):
        """Fetch a single tax bracket by ID"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            serializer = TaxBracketDetailSerializer(tax_bracket)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TaxBracket',
                record_id=str(pk)
            )
            
            return Response(serializer.data)
            
        except Exception as e:
            return Response(
                {'error': f'Tax bracket not found: {str(e)}'}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_company_tax_brackets(self, request):
        """
        Fetch tax brackets for a specific company
        
        Query Parameters:
        - company_id: Required company ID
        - active_only: Filter only active brackets (default: true)
        """
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {'error': 'company_id parameter is required'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            company = get_object_or_404(Company, id=company_id)
            
            queryset = TaxBracket.objects.filter(company=company)
            
            # Filter active only by default
            active_only = request.query_params.get('active_only', 'true').lower() == 'true'
            if active_only:
                queryset = queryset.filter(is_active=True)
            
            # Order by min_amount for proper bracket sequence
            queryset = queryset.order_by('min_amount')
            
            serializer = TaxBracketSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TaxBracket',
                record_id=f'company_{company_id}',
                changes={'company_id': company_id, 'active_only': active_only, 'count': queryset.count()}
            )
            
            return Response({
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'count': queryset.count(),
                'tax_brackets': serializer.data
            })
            
        except Exception as e:
            return Response(
                {'error': f'Failed to fetch company tax brackets: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_tax_bracket(self, request):
        """Create a new tax bracket"""
        try:
            serializer = TaxBracketCreateUpdateSerializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    tax_bracket = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='TaxBracket',
                        record_id=str(tax_bracket.id),
                        changes=serializer.data
                    )
                    
                    # Return detailed data
                    response_serializer = TaxBracketDetailSerializer(tax_bracket)
                    return Response(response_serializer.data, status=status.HTTP_201_CREATED)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response(
                {'error': f'Failed to create tax bracket: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['put'])
    def update_tax_bracket(self, request, pk=None):
        """Update an existing tax bracket"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            
            # Get old data for change tracking
            old_data = TaxBracketSerializer(tax_bracket).data
            
            serializer = TaxBracketCreateUpdateSerializer(tax_bracket, data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    updated_tax_bracket = serializer.save()
                    updated_tax_bracket.updated_at = timezone.now()
                    updated_tax_bracket.save()
                    
                    # Get new data and compare for changes
                    new_data = TaxBracketSerializer(updated_tax_bracket).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='TaxBracket',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    # Return detailed data
                    response_serializer = TaxBracketDetailSerializer(updated_tax_bracket)
                    return Response(response_serializer.data)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response(
                {'error': f'Failed to update tax bracket: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['delete'])
    def delete_tax_bracket(self, request, pk=None):
        """Delete a tax bracket"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            
            # Get data for logging before deleting
            tax_bracket_data = TaxBracketSerializer(tax_bracket).data
            
            # Check if tax bracket is being used in any active payroll calculations
            # This is a safety check to prevent deletion of tax brackets in use
            # You might want to add more business logic here based on your requirements
            
            with transaction.atomic():
                tax_bracket.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='TaxBracket',
                    record_id=str(pk),
                    changes=tax_bracket_data
                )
                
                return Response(
                    {'message': 'Tax bracket deleted successfully'}, 
                    status=status.HTTP_204_NO_CONTENT
                )
                
        except Exception as e:
            return Response(
                {'error': f'Failed to delete tax bracket: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle the active status of a tax bracket"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            
            # Get old data for change tracking
            old_data = TaxBracketSerializer(tax_bracket).data
            
            with transaction.atomic():
                # Toggle active status
                tax_bracket.is_active = not tax_bracket.is_active
                tax_bracket.updated_at = timezone.now()
                tax_bracket.save()
                
                # Get new data and compare for changes
                new_data = TaxBracketSerializer(tax_bracket).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='TaxBracket',
                    record_id=str(pk),
                    changes=changes
                )
                
                # Return updated data
                response_serializer = TaxBracketDetailSerializer(tax_bracket)
                return Response(response_serializer.data)
                
        except Exception as e:
            return Response(
                {'error': f'Failed to toggle tax bracket status: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def bulk_create_tax_brackets(self, request):
        """
        Create multiple tax brackets at once
        
        Expected data format:
        {
            "tax_brackets": [
                {
                    "company": 1,
                    "bracket_name": "Low Income",
                    "min_amount": 0,
                    "max_amount": 50000,
                    "tax_rate": 10.0,
                    "effective_from": "2025-01-01"
                },
                ...
            ]
        }
        """
        try:
            tax_brackets_data = request.data.get('tax_brackets', [])
            
            if not tax_brackets_data:
                return Response(
                    {'error': 'tax_brackets list is required'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            created_brackets = []
            errors = []
            
            with transaction.atomic():
                for idx, bracket_data in enumerate(tax_brackets_data):
                    serializer = TaxBracketCreateUpdateSerializer(data=bracket_data)
                    
                    if serializer.is_valid():
                        tax_bracket = serializer.save()
                        created_brackets.append(tax_bracket)
                        
                        # Log individual create action
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='TaxBracket',
                            record_id=str(tax_bracket.id),
                            changes={**serializer.data, 'bulk_create_index': idx}
                        )
                    else:
                        errors.append({
                            'index': idx,
                            'errors': serializer.errors,
                            'data': bracket_data
                        })
                
                if errors:
                    # Rollback transaction if any errors
                    transaction.set_rollback(True)
                    return Response(
                        {'error': 'Bulk creation failed', 'details': errors}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Return created brackets
            response_serializer = TaxBracketSerializer(created_brackets, many=True)
            
            # Log the bulk create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='TaxBracket',
                record_id='bulk_create',
                changes={'created_count': len(created_brackets), 'bracket_ids': [b.id for b in created_brackets]}
            )
            
            return Response({
                'message': f'Successfully created {len(created_brackets)} tax brackets',
                'created_count': len(created_brackets),
                'tax_brackets': response_serializer.data
            }, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response(
                {'error': f'Failed to bulk create tax brackets: {str(e)}'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

class OvertimeTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing overtime types.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return OvertimeType.objects.all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all overtime types"""
        queryset = self.get_queryset()
        
        # Filter by company if provided
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        
        # Filter by active status if provided
        is_active = request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        
        # Search functionality
        search = request.query_params.get('search')
        if search:
            queryset = queryset.filter(
                Q(overtime_name__icontains=search) |
                Q(overtime_code__icontains=search) |
                Q(description__icontains=search)
            )
        
        serializer = OvertimeTypeSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeType',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_overtime_type(self, request, pk=None):
        """Fetch a single overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            serializer = OvertimeTypeSerializer(overtime_type)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='OvertimeType',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_overtime_type(self, request):
        """Create a new overtime type"""
        serializer = OvertimeTypeSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                overtime_type = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='OvertimeType',
                    record_id=overtime_type.pk,
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_overtime_type(self, request, pk=None):
        """Update an overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            
            # Get old data for change tracking
            old_data = OvertimeTypeSerializer(overtime_type).data
            
            serializer = OvertimeTypeSerializer(overtime_type, data=request.data)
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
                        model_name='OvertimeType',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_overtime_type(self, request, pk=None):
        """Delete an overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            
            # Check if overtime type is being used in any overtime records
            if overtime_type.overtimerecord_set.exists():
                return Response(
                    {"error": "Cannot delete overtime type that is being used in overtime records."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            overtime_type_data = OvertimeTypeSerializer(overtime_type).data
            
            with transaction.atomic():
                overtime_type.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='OvertimeType',
                    record_id=pk,
                    changes=overtime_type_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['patch'])
    def toggle_active(self, request, pk=None):
        """Toggle active status of overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            
            old_status = overtime_type.is_active
            overtime_type.is_active = not overtime_type.is_active
            overtime_type.save()
            
            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='OvertimeType',
                record_id=pk,
                changes={
                    'is_active': {
                        'old': old_status,
                        'new': overtime_type.is_active
                    }
                }
            )
            
            serializer = OvertimeTypeSerializer(overtime_type)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

class OvertimeRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing overtime records.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return OvertimeRecord.objects.select_related(
            'employee', 'overtime_type', 'pay_period', 'approved_by'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all overtime records with filtering options"""
        queryset = self.get_queryset()
        
        # Filter by employee
        employee_id = request.query_params.get('employee_id')
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        
        # Filter by company
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(overtime_type__company_id=company_id)
        
        # Filter by overtime type
        overtime_type_id = request.query_params.get('overtime_type_id')
        if overtime_type_id:
            queryset = queryset.filter(overtime_type_id=overtime_type_id)
        
        # Filter by status
        status_filter = request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        # Filter by pay period
        pay_period_id = request.query_params.get('pay_period_id')
        if pay_period_id:
            queryset = queryset.filter(pay_period_id=pay_period_id)
        
        # Filter by date range
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(overtime_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(overtime_date__lte=end_date)
        
        # Use list serializer for better performance
        use_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
        if use_detailed:
            serializer = OvertimeRecordSerializer(queryset, many=True)
        else:
            serializer = OvertimeRecordListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeRecord',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_overtime_record(self, request, pk=None):
        """Fetch a single overtime record"""
        try:
            overtime_record = get_object_or_404(
                self.get_queryset(),
                pk=pk
            )
            serializer = OvertimeRecordSerializer(overtime_record)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='OvertimeRecord',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_overtime_record(self, request):
        """Create a new overtime record"""
        serializer = OvertimeRecordSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                overtime_record = serializer.save()
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='OvertimeRecord',
                    record_id=overtime_record.pk,
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_overtime_record(self, request, pk=None):
        """Update an overtime record"""
        try:
            overtime_record = get_object_or_404(OvertimeRecord, pk=pk)
            
            # Check if record can be updated
            if overtime_record.status == 'PAID':
                return Response(
                    {"error": "Cannot update paid overtime records."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = OvertimeRecordSerializer(overtime_record).data
            
            serializer = OvertimeRecordSerializer(overtime_record, data=request.data)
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
                        model_name='OvertimeRecord',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_overtime_record(self, request, pk=None):
        """Delete an overtime record"""
        overtime_record = get_object_or_404(OvertimeRecord, pk=pk)
        
        # Check if record can be deleted
        if overtime_record.status in ['APPROVED', 'PAID']:
            return Response(
                {"error": "Cannot delete approved or paid overtime records."},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Get data for logging before deleting
        overtime_record_data = OvertimeRecordSerializer(overtime_record).data
        
        with transaction.atomic():
            overtime_record.delete()
            
            # Log the delete action
            self.log_action(
                request=request,
                action='DELETE',
                model_name='OvertimeRecord',
                record_id=pk,
                changes=overtime_record_data
            )
        
        return Response(status=status.HTTP_204_NO_CONTENT)
         
    @action(detail=True, methods=['patch'])
    def approve_overtime(self, request, pk=None):
        """Approve or reject an overtime record"""
        overtime_record = get_object_or_404(OvertimeRecord, pk=pk)
        
        # Check if record can be approved
        if overtime_record.status != 'PENDING':
            return Response(
                {"error": "Only pending overtime records can be approved/rejected."},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Get old data for change tracking
        old_data = OvertimeRecordSerializer(overtime_record).data
        
        # Add approved_by to request data
        approval_data = request.data.copy()
        if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
            approval_data['approved_by'] = request.user.employee_profile.pk
        else:
            approval_data['approved_by'] = None
        
        serializer = OvertimeRecordApprovalSerializer(overtime_record, data=approval_data, partial=True)
        if serializer.is_valid():
            with transaction.atomic():
                serializer.save()
                
                # Get new data and compare for changes
                new_data = OvertimeRecordSerializer(overtime_record).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='OvertimeRecord',
                    record_id=pk,
                    changes=changes
                )
                
                return Response(OvertimeRecordSerializer(overtime_record).data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def pending_approvals(self, request):
        """Get overtime records pending approval"""
        queryset = self.get_queryset().filter(status='PENDING')
        
        # Filter by company if user has company context
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(overtime_type__company_id=company_id)
        
        serializer = OvertimeRecordListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeRecord',
            record_id='pending_approvals'
        )
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def employee_overtime_summary(self, request):
        """Get overtime summary for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response(
                {"error": "employee_id parameter is required."},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        queryset = self.get_queryset().filter(employee__employee_id=employee_id)
        
        # Filter by date range if provided
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(overtime_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(overtime_date__lte=end_date)
        
        # Calculate summary
        total_records = queryset.count()
        total_hours = sum(record.hours_worked for record in queryset)
        total_amount = sum(record.total_amount for record in queryset)
        
        summary = {
            'employee_id': employee_id,
            'total_records': total_records,
            'total_hours': total_hours,
            'total_amount': total_amount,
            'status_breakdown': {
                'pending': queryset.filter(status='PENDING').count(),
                'approved': queryset.filter(status='APPROVED').count(),
                'rejected': queryset.filter(status='REJECTED').count(),
                'paid': queryset.filter(status='PAID').count(),
            }
        }
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeRecord',
            record_id=f'employee_summary_{employee_id}'
        )
        
        return Response(summary) 

class BonusTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing bonus types.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return BonusType.objects.all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all bonus types"""
        queryset = self.get_queryset()
        serializer = BonusTypeSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusType',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_bonus_type(self, request, pk=None):
        """Fetch a single bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)
            serializer = BonusTypeSerializer(bonus_type)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusType',
                record_id=str(pk)
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch bonus types by company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = BonusType.objects.filter(company_id=company_id, is_active=True)
            serializer = BonusTypeSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusType',
                record_id=f'company_{company_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'])
    def create_bonus_type(self, request):
        """Create a new bonus type"""
        serializer = BonusTypeSerializer(data=request.data)
        
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    bonus_type = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='BonusType',
                        record_id=str(bonus_type.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
        # Check for specific error types
        if 'bonus_code' in serializer.errors:
            return Response({"error": "Duplicate bonus code for this company"}, status=status.HTTP_400_BAD_REQUEST)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_bonus_type(self, request, pk=None):
        """Update a bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)
            
            # Get old data for change tracking
            old_data = BonusTypeSerializer(bonus_type).data
            
            serializer = BonusTypeSerializer(bonus_type, data=request.data)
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
                        model_name='BonusType',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            
            # Check for specific error types
            if 'bonus_code' in serializer.errors:
                return Response({"error": "Duplicate bonus code for this company"}, status=status.HTTP_400_BAD_REQUEST)
            
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_bonus_type(self, request, pk=None):
        """Delete a bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)
            
            # Check if bonus type is being used in any bonus records
            if BonusRecord.objects.filter(bonus_type=bonus_type).exists():
                return Response(
                    {"error": "Cannot delete bonus type that is being used in bonus records"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            bonus_type_data = BonusTypeSerializer(bonus_type).data
            
            with transaction.atomic():
                bonus_type.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='BonusType',
                    record_id=str(pk),
                    changes=bonus_type_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle active status of a bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)
            
            old_status = bonus_type.is_active
            bonus_type.is_active = not bonus_type.is_active
            bonus_type.save()
            
            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='BonusType',
                record_id=str(pk),
                changes={
                    'is_active': {
                        'old': old_status,
                        'new': bonus_type.is_active
                    }
                }
            )
            
            return Response({
                'id': bonus_type.id,
                'is_active': bonus_type.is_active,
                'message': f"Bonus type {'activated' if bonus_type.is_active else 'deactivated'} successfully"
            })
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)


class BonusRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing bonus records.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return BonusRecord.objects.all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all bonus records"""
        queryset = self.get_queryset().select_related('employee', 'bonus_type', 'bonus_type__company')
        serializer = BonusRecordListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusRecord',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_bonus_record(self, request, pk=None):
        """Fetch a single bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            serializer = BonusRecordSerializer(bonus_record)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=str(pk)
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch bonus records by employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = BonusRecord.objects.filter(employee__employee_id=employee_id).select_related(
                'employee', 'bonus_type', 'bonus_type__company'
            )
            serializer = BonusRecordListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=f'employee_{employee_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def fetch_by_status(self, request):
        """Fetch bonus records by status"""
        status_filter = request.query_params.get('status')
        if not status_filter:
            return Response({"error": "status parameter is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            queryset = BonusRecord.objects.filter(status=status_filter).select_related(
                'employee', 'bonus_type', 'bonus_type__company'
            )
            serializer = BonusRecordListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=f'status_{status_filter}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def fetch_pending_approvals(self, request):
        """Fetch bonus records pending approval"""
        queryset = BonusRecord.objects.filter(status='PENDING').select_related(
            'employee', 'bonus_type', 'bonus_type__company'
        )
        serializer = BonusRecordListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusRecord',
            record_id='pending_approvals'
        )
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['post'])
    def create_bonus_record(self, request):
        """Create a new bonus record"""
        serializer = BonusRecordSerializer(data=request.data)
        
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    bonus_record = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='BonusRecord',
                        record_id=str(bonus_record.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_bonus_record(self, request, pk=None):
        """Update a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            
            # Check if record can be updated
            if bonus_record.status in ['PAID']:
                return Response(
                    {"error": "Cannot update bonus record that has been paid"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = BonusRecordSerializer(bonus_record).data
            
            serializer = BonusRecordSerializer(bonus_record, data=request.data)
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
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['patch'])
    def approve_bonus(self, request, pk=None):
        """Approve a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            
            if bonus_record.status != 'PENDING':
                return Response(
                    {"error": f"Cannot approve bonus record with status '{bonus_record.status}'"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get current user's employee profile
            user_employee = getattr(request.user, 'employee_profile', None)
            if not user_employee:
                return Response(
                    {"error": "User must have an employee profile to approve bonuses"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            serializer = BonusRecordApprovalSerializer(data={'status': 'APPROVED', 'remarks': request.data.get('remarks', '')})
            if serializer.is_valid():
                with transaction.atomic():
                    old_status = bonus_record.status
                    bonus_record.status = 'APPROVED'
                    bonus_record.approved_by = user_employee
                    bonus_record.approved_at = timezone.now()
                    bonus_record.remarks = serializer.validated_data.get('remarks', bonus_record.remarks)
                    bonus_record.save()
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes={
                            'status': {'old': old_status, 'new': 'APPROVED'},
                            'approved_by': user_employee.employee_id,
                            'approved_at': bonus_record.approved_at.isoformat(),
                            'action': 'APPROVED'
                        }
                    )
                    
                    return Response({
                        'id': bonus_record.id,
                        'status': bonus_record.status,
                        'approved_by': user_employee.employee_id,
                        'approved_at': bonus_record.approved_at,
                        'message': 'Bonus record approved successfully'
                    })
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['patch'])
    def reject_bonus(self, request, pk=None):
        """Reject a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            
            if bonus_record.status != 'PENDING':
                return Response(
                    {"error": f"Cannot reject bonus record with status '{bonus_record.status}'"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get current user's employee profile
            user_employee = getattr(request.user, 'employee_profile', None)
            if not user_employee:
                return Response(
                    {"error": "User must have an employee profile to reject bonuses"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            serializer = BonusRecordApprovalSerializer(data={'status': 'REJECTED', 'remarks': request.data.get('remarks', '')})
            if serializer.is_valid():
                with transaction.atomic():
                    old_status = bonus_record.status
                    bonus_record.status = 'REJECTED'
                    bonus_record.approved_by = user_employee
                    bonus_record.approved_at = timezone.now()
                    bonus_record.remarks = serializer.validated_data.get('remarks', bonus_record.remarks)
                    bonus_record.save()
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes={
                            'status': {'old': old_status, 'new': 'REJECTED'},
                            'approved_by': user_employee.employee_id,
                            'approved_at': bonus_record.approved_at.isoformat(),
                            'action': 'REJECTED'
                        }
                    )
                    
                    return Response({
                        'id': bonus_record.id,
                        'status': bonus_record.status,
                        'approved_by': user_employee.employee_id,
                        'approved_at': bonus_record.approved_at,
                        'message': 'Bonus record rejected successfully'
                    })
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['patch'])
    def mark_as_paid(self, request, pk=None):
        """Mark bonus record as paid"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            
            if bonus_record.status != 'APPROVED':
                return Response(
                    {"error": f"Cannot mark bonus record as paid with status '{bonus_record.status}'. Must be approved first."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                old_status = bonus_record.status
                bonus_record.status = 'PAID'
                bonus_record.save()
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='BonusRecord',
                    record_id=str(pk),
                    changes={
                        'status': {'old': old_status, 'new': 'PAID'},
                        'action': 'MARKED_AS_PAID'
                    }
                )
                
                return Response({
                    'id': bonus_record.id,
                    'status': bonus_record.status,
                    'message': 'Bonus record marked as paid successfully'
                })
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_bonus_record(self, request, pk=None):
        """Delete a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            
            # Check if record can be deleted
            if bonus_record.status in ['APPROVED', 'PAID']:
                return Response(
                    {"error": "Cannot delete bonus record that has been approved or paid"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            bonus_record_data = BonusRecordSerializer(bonus_record).data
            
            with transaction.atomic():
                bonus_record.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='BonusRecord',
                    record_id=str(pk),
                    changes=bonus_record_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)