from service_payroll.models import PayPeriod,PayrollSettings
from service_payroll.serializers import PayPeriodListSerializer,PayPeriodSerializer,PayPeriodStatusUpdateSerializer
from rest_framework.exceptions import ValidationError
from system_manager.utils.metadata_builder import MetadataBuilder
from business_company.serializers import CompanyListSerializer
from system_manager.utils.private_user_data import PrivateUserData
from django.db.models import Q
from system_manager.utils.pagination import Pagination
from django.db import transaction
from system_manager.utils.audit_log import AuditLogMixin
from business_company.models import Company
from django.shortcuts import get_object_or_404

class PayPeriodUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        
        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_choices("status",PayPeriod.STATUS_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        

        return builder.build()

    def fetch_pay_periods(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            queryset = PayPeriod.objects.filter(company__id=company_id).order_by('-created_at')
            status = self.request.query_params.get("status")
            search = self.request.query_params.get("search")
            if status:
                queryset = queryset.filter(status=status)
            if search:
                queryset = queryset.filter(
                    Q(period_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = PayPeriodListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='PayPeriod',
                record_id='all'
            )
            
            return data
            
        except Exception:
            raise

    def details(self,pk):
        try:
            pay_period = PayPeriod.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request,pay_period.company.pk)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='PayPeriod',
                record_id=f"{pk}"
            )
            return PayPeriodSerializer(pay_period).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get('company'))
            serializer = PayPeriodSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)

            company = serializer.validated_data.get('company')
            start_date = serializer.validated_data.get('start_date')
            end_date = serializer.validated_data.get('end_date')
            overlapping_exists = PayPeriod.objects.filter(
                company=company,
                start_date__lte=end_date,
                end_date__gte=start_date
            ).exists()
            if overlapping_exists:
                raise ValidationError("A pay period already exists within this date range")

            pay_period = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='PayPeriod',
                record_id=str(pay_period.id),
                changes=serializer.data
            )
            return PayPeriodSerializer(pay_period).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)
            PrivateUserData.can_action(self.request,pay_period.company.pk)
            old_data = PayPeriodSerializer(pay_period).data
            serializer = PayPeriodSerializer(pay_period, data=self.request.data)
            serializer.is_valid(raise_exception=True)

            company = serializer.validated_data.get('company', pay_period.company)
            start_date = serializer.validated_data.get('start_date', pay_period.start_date)
            end_date = serializer.validated_data.get('end_date', pay_period.end_date)
            overlapping_exists = PayPeriod.objects.filter(
                company=company,
                start_date__lte=end_date,
                end_date__gte=start_date
            ).exclude(pk=pay_period.pk).exists()
            if overlapping_exists:
                raise ValidationError("A pay period already exists within this date range")

            serializer.save()
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='PayPeriod',
                record_id=str(pk),
                changes=changes
                )
            return PayPeriodSerializer(pay_period).data
        except Exception:
            raise

    def delete(self,pk):
        try:
            pay_period = get_object_or_404(PayPeriod, id=pk)
            PrivateUserData.can_action(self.request,pay_period.company.pk)
            if pay_period.status in ['PROCESSING', 'CLOSED', 'FINALIZED']:
                raise ValidationError(f"Cannot delete pay period with status '{pay_period.status}'")
            pay_period_data = PayPeriodSerializer(pay_period).data
            pay_period.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='PayPeriod',
                record_id=str(pk),
                changes=pay_period_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise

    @transaction.atomic
    def generate_periods(self):
        try:
            import datetime
            
            company_id = self.request.data.get('company_id')
            start_date = self.request.data.get('start_date')
            periods_count = self.request.data.get('periods_count', 12)
    
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)
            if not start_date:
                raise ValidationError("Start Date is required")
    

            company = get_object_or_404(Company, id=company_id)

            try:
                payroll_settings = PayrollSettings.objects.get(company=company)
            except PayrollSettings.DoesNotExist:
                raise ValidationError("No Payroll Settings exists for current company")

            created_periods = []

            try:
                current_start = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
                current_start_day = current_start.day
            except ValueError:
                raise ValidationError("Invalid start_date format. Use YYYY-MM-DD")

            for i in range(periods_count):
                try:
                    if payroll_settings.payroll_frequency == 'WEEKLY':
                        period_end = current_start + datetime.timedelta(days=6)  
                        period_name = f"Week {i + 1} - {current_start.year}"
                        payment_date = period_end + datetime.timedelta(days=3)

                    elif payroll_settings.payroll_frequency == 'BI_WEEKLY':
                        period_end = current_start + datetime.timedelta(days=13)  
                        period_name = f"Bi-Week {i + 1} - {current_start.year}"
                        payment_date = period_end + datetime.timedelta(days=3)

                    elif payroll_settings.payroll_frequency in ['MONTHLY', 'SEMI_MONTHLY']:
                        if current_start.month == 12:
                            next_month_start = current_start.replace(year=current_start.year + 1, month=1, day=current_start_day)
                        else:
                            next_month_start = current_start.replace(month=current_start.month + 1, day=current_start_day)

                        period_end = next_month_start - datetime.timedelta(days=1)
                        period_name = current_start.strftime('%B %Y')
                        payment_date = period_end + datetime.timedelta(days=payroll_settings.default_payment_date)

                    else:
                        if current_start.month == 12:
                            next_month_start = current_start.replace(year=current_start.year + 1, month=1, day=1)
                        else:
                            next_month_start = current_start.replace(month=current_start.month + 1, day=1)

                        period_end = next_month_start - datetime.timedelta(days=1)
                        period_name = current_start.strftime('%B %Y')
                        payment_date = period_end + datetime.timedelta(days=5)

                    overlapping_exists = PayPeriod.objects.filter(
                        company=company,
                        start_date__lte=period_end,
                        end_date__gte=current_start
                    ).exists()

                    if not overlapping_exists:
                        pay_period = PayPeriod.objects.create(
                            company=company,
                            period_name=period_name,
                            start_date=current_start,
                            end_date=period_end,
                            payment_date=payment_date,
                            status='OPEN'
                        )
                        created_periods.append(PayPeriodSerializer(pay_period).data)

                    if payroll_settings.payroll_frequency in ['MONTHLY', 'SEMI_MONTHLY']:
                        current_start = next_month_start  # type: ignore
                    else:
                        current_start = period_end + datetime.timedelta(days=1)

                except Exception as e:
                    continue

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='PayPeriod',
                record_id=f"bulk_generate_company_{company_id}",
                changes={
                    # Named for what happened, matching CALCULATE_PAYROLL /
                    # BULK_STATUS_UPDATE elsewhere — a bare 'CREATE' in the audit trail
                    # does not distinguish generating twelve periods from adding one.
                    'action': 'GENERATE_PERIODS',
                    'company_id': company_id,
                    'periods_created': len(created_periods),
                    'start_date': start_date,
                    'periods_count': periods_count
                }
            )
            return created_periods
        except Exception:
            raise

    @transaction.atomic
    def bulk_status_update(self):
        try:
            period_ids = self.request.data.get('period_ids', [])
            new_status = self.request.data.get('status')
    
            if not period_ids:
                raise ValidationError("Period Id List is required")
    
            if not new_status:
                raise ValidationError("Status is required")
    
            updated_periods = []
            for period_id in period_ids:
                pay_period = PayPeriod.objects.select_related('company').get(id=period_id)
                PrivateUserData.can_action(self.request,pay_period.company.pk)
                old_data = PayPeriodSerializer(pay_period).data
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
                        request=self.request,
                        action='UPDATE',
                        model_name='PayPeriod',
                        record_id=str(period_id),
                        changes={
                            'action': 'BULK_STATUS_UPDATE',
                            **(changes or {})
                        }
                    )

                    updated_periods.append(new_data)
                else:
                    raise ValidationError(f"Validation failed for period {period_id}: {serializer.errors}")
            return updated_periods
        except Exception:
            raise