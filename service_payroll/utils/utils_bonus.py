import django_filters
from django.db.models import Q, Sum, Count, Avg, F, Min, Max
from django_filters import rest_framework as filters
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from django.utils import timezone
from decimal import Decimal
from datetime import date, timedelta
from service_payroll.models import BonusType, BonusRecord


class StandardResultsSetPagination(PageNumberPagination):
    """Standard pagination class for bonus management"""
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100
    
    def get_paginated_response(self, data):
        return Response({
            'links': {
                'next': self.get_next_link(),
                'previous': self.get_previous_link()
            },
            'count': self.page.paginator.count,
            'total_pages': self.page.paginator.num_pages,
            'current_page': self.page.number,
            'page_size': self.page_size,
            'results': data
        })


class BonusTypeFilter(django_filters.FilterSet):
    """Filter class for BonusType model"""
    
    # Basic filters
    company = django_filters.NumberFilter(field_name='company__id')
    company_name = django_filters.CharFilter(
        field_name='company__name', 
        lookup_expr='icontains'
    )
    bonus_name = django_filters.CharFilter(lookup_expr='icontains')
    bonus_code = django_filters.CharFilter(lookup_expr='icontains')
    calculation_type = django_filters.ChoiceFilter(
        choices=BonusType.CALCULATION_TYPE_CHOICES
    )
    is_active = django_filters.BooleanFilter()
    is_taxable = django_filters.BooleanFilter()
    
    # Range filters
    default_amount_min = django_filters.NumberFilter(
        field_name='default_amount', 
        lookup_expr='gte'
    )
    default_amount_max = django_filters.NumberFilter(
        field_name='default_amount', 
        lookup_expr='lte'
    )
    
    # Date filters
    created_after = django_filters.DateFilter(
        field_name='created_at', 
        lookup_expr='gte'
    )
    created_before = django_filters.DateFilter(
        field_name='created_at', 
        lookup_expr='lte'
    )
    
    # Search filter
    search = django_filters.CharFilter(method='filter_search')
    
    class Meta:
        model = BonusType
        fields = [
            'company', 'company_name', 'bonus_name', 'bonus_code', 
            'calculation_type', 'is_active', 'is_taxable'
        ]
    
    def filter_search(self, queryset, name, value):
        """Search across multiple fields"""
        return queryset.filter(
            Q(bonus_name__icontains=value) |
            Q(bonus_code__icontains=value) |
            Q(description__icontains=value) |
            Q(company__name__icontains=value)
        )


class BonusRecordFilter(django_filters.FilterSet):
    """Filter class for BonusRecord model"""
    
    # Basic filters
    employee = django_filters.NumberFilter(field_name='employee__id')
    employee_id = django_filters.CharFilter(
        field_name='employee__employee_id', 
        lookup_expr='exact'
    )
    employee_name = django_filters.CharFilter(method='filter_employee_name')
    
    bonus_type = django_filters.NumberFilter(field_name='bonus_type__id')
    bonus_type_name = django_filters.CharFilter(
        field_name='bonus_type__bonus_name', 
        lookup_expr='icontains'
    )
    
    company = django_filters.NumberFilter(
        field_name='bonus_type__company__id'
    )
    company_name = django_filters.CharFilter(
        field_name='bonus_type__company__name', 
        lookup_expr='icontains'
    )
    
    department = django_filters.NumberFilter(
        field_name='employee__employee_department__id'
    )
    department_name = django_filters.CharFilter(
        field_name='employee__employee_department__name', 
        lookup_expr='icontains'
    )
    
    pay_period = django_filters.NumberFilter(field_name='pay_period__id')
    status = django_filters.ChoiceFilter(choices=BonusRecord.STATUS_CHOICES)
    
    approved_by = django_filters.NumberFilter(field_name='approved_by__id')
    approved_by_id = django_filters.CharFilter(
        field_name='approved_by__employee_id', 
        lookup_expr='exact'
    )
    
    # Range filters
    bonus_amount_min = django_filters.NumberFilter(
        field_name='bonus_amount', 
        lookup_expr='gte'
    )
    bonus_amount_max = django_filters.NumberFilter(
        field_name='bonus_amount', 
        lookup_expr='lte'
    )
    
    # Date filters
    bonus_date_after = django_filters.DateFilter(
        field_name='bonus_date', 
        lookup_expr='gte'
    )
    bonus_date_before = django_filters.DateFilter(
        field_name='bonus_date', 
        lookup_expr='lte'
    )
    
    created_after = django_filters.DateFilter(
        field_name='created_at', 
        lookup_expr='gte'
    )
    created_before = django_filters.DateFilter(
        field_name='created_at', 
        lookup_expr='lte'
    )
    
    approved_after = django_filters.DateTimeFilter(
        field_name='approved_at', 
        lookup_expr='gte'
    )
    approved_before = django_filters.DateTimeFilter(
        field_name='approved_at', 
        lookup_expr='lte'
    )
    
    # Multiple status filter
    status_in = django_filters.CharFilter(method='filter_status_in')
    
    # Search filter
    search = django_filters.CharFilter(method='filter_search')
    
    class Meta:
        model = BonusRecord
        fields = [
            'employee', 'employee_id', 'bonus_type', 'company', 
            'department', 'pay_period', 'status', 'approved_by'
        ]
    
    def filter_employee_name(self, queryset, name, value):
        """Filter by employee name (first, middle, or last)"""
        return queryset.filter(
            Q(employee__employee_first_name__icontains=value) |
            Q(employee__employee_middle_name__icontains=value) |
            Q(employee__employee_last_name__icontains=value)
        )
    
    def filter_status_in(self, queryset, name, value):
        """Filter by multiple statuses (comma-separated)"""
        statuses = [status.strip() for status in value.split(',')]
        return queryset.filter(status__in=statuses)
    
    def filter_search(self, queryset, name, value):
        """Search across multiple fields"""
        return queryset.filter(
            Q(employee__employee_id__icontains=value) |
            Q(employee__employee_first_name__icontains=value) |
            Q(employee__employee_last_name__icontains=value) |
            Q(bonus_type__bonus_name__icontains=value) |
            Q(bonus_type__bonus_code__icontains=value) |
            Q(remarks__icontains=value)
        )


class BonusReportGenerator:
    """Utility class for generating bonus reports"""
    
    @staticmethod
    def get_bonus_summary_by_company(company_id=None, start_date=None, end_date=None):
        """Generate bonus summary report by company"""
        queryset = BonusRecord.objects.all()
        
        if company_id:
            queryset = queryset.filter(bonus_type__company_id=company_id)
        
        if start_date:
            queryset = queryset.filter(bonus_date__gte=start_date)
        
        if end_date:
            queryset = queryset.filter(bonus_date__lte=end_date)
        
        summary = queryset.aggregate(
            total_bonuses=Count('id'),
            total_amount=Sum('bonus_amount'),
            average_bonus=Avg('bonus_amount'),
            pending_count=Count('id', filter=Q(status='PENDING')),
            approved_count=Count('id', filter=Q(status='APPROVED')),
            paid_count=Count('id', filter=Q(status='PAID')),
            rejected_count=Count('id', filter=Q(status='REJECTED')),
            pending_amount=Sum('bonus_amount', filter=Q(status='PENDING')),
            approved_amount=Sum('bonus_amount', filter=Q(status='APPROVED')),
            paid_amount=Sum('bonus_amount', filter=Q(status='PAID'))
        )
        
        # Handle None values
        for key, value in summary.items():
            if value is None:
                summary[key] = 0 if 'count' in key or 'amount' in key else 0
        
        return summary
    
    @staticmethod
    def get_bonus_summary_by_department(company_id=None, start_date=None, end_date=None):
        """Generate bonus summary report by department"""
        queryset = BonusRecord.objects.select_related(
            'employee__employee_department'
        )
        
        if company_id:
            queryset = queryset.filter(bonus_type__company_id=company_id)
        
        if start_date:
            queryset = queryset.filter(bonus_date__gte=start_date)
        
        if end_date:
            queryset = queryset.filter(bonus_date__lte=end_date)
        
        department_summary = queryset.values(
            'employee__employee_department__name'
        ).annotate(
            department_name=F('employee__employee_department__name'),
            total_bonuses=Count('id'),
            total_amount=Sum('bonus_amount'),
            average_bonus=Avg('bonus_amount'),
            pending_count=Count('id', filter=Q(status='PENDING')),
            approved_count=Count('id', filter=Q(status='APPROVED')),
            paid_count=Count('id', filter=Q(status='PAID'))
        ).order_by('-total_amount')
        
        return list(department_summary)
    
    @staticmethod
    def get_bonus_summary_by_employee(company_id=None, start_date=None, end_date=None):
        """Generate bonus summary report by employee"""
        queryset = BonusRecord.objects.select_related('employee')
        
        if company_id:
            queryset = queryset.filter(bonus_type__company_id=company_id)
        
        if start_date:
            queryset = queryset.filter(bonus_date__gte=start_date)
        
        if end_date:
            queryset = queryset.filter(bonus_date__lte=end_date)
        
        employee_summary = queryset.values(
            'employee__employee_id',
            'employee__employee_first_name',
            'employee__employee_last_name'
        ).annotate(
            total_bonuses=Count('id'),
            total_amount=Sum('bonus_amount'),
            average_bonus=Avg('bonus_amount'),
            pending_count=Count('id', filter=Q(status='PENDING')),
            approved_count=Count('id', filter=Q(status='APPROVED')),
            paid_count=Count('id', filter=Q(status='PAID'))
        ).order_by('-total_amount')
        
        return list(employee_summary)
    
    @staticmethod
    def get_bonus_trends(company_id=None, period='month'):
        """Generate bonus trends over time"""
        from django.db.models.functions import TruncMonth, TruncQuarter, TruncYear
        
        queryset = BonusRecord.objects.all()
        
        if company_id:
            queryset = queryset.filter(bonus_type__company_id=company_id)
        
        # Choose truncation function based on period
        trunc_func = {
            'month': TruncMonth,
            'quarter': TruncQuarter,
            'year': TruncYear
        }.get(period, TruncMonth)
        
        trends = queryset.annotate(
            period=trunc_func('bonus_date')
        ).values('period').annotate(
            total_bonuses=Count('id'),
            total_amount=Sum('bonus_amount'),
            average_bonus=Avg('bonus_amount')
        ).order_by('period')
        
        return list(trends)
    
    @staticmethod
    def get_bonus_analytics(company_id=None, year=None):
        """Generate comprehensive bonus analytics"""
        queryset = BonusRecord.objects.select_related(
            'employee', 'bonus_type', 'employee__employee_department'
        )
        
        if company_id:
            queryset = queryset.filter(bonus_type__company_id=company_id)
        
        if year:
            queryset = queryset.filter(bonus_date__year=year)
        
        # Overall statistics
        overall_stats = queryset.aggregate(
            total_bonuses=Count('id'),
            total_amount=Sum('bonus_amount'),
            average_bonus=Avg('bonus_amount'),
            min_bonus=Min('bonus_amount'),
            max_bonus=Max('bonus_amount')
        )
        
        # Status distribution
        status_distribution = queryset.values('status').annotate(
            count=Count('id'),
            total_amount=Sum('bonus_amount')
        )
        
        # Top bonus types
        top_bonus_types = queryset.values(
            'bonus_type__bonus_name'
        ).annotate(
            count=Count('id'),
            total_amount=Sum('bonus_amount')
        ).order_by('-total_amount')[:10]
        
        # Top departments
        top_departments = queryset.values(
            'employee__employee_department__name'
        ).annotate(
            count=Count('id'),
            total_amount=Sum('bonus_amount')
        ).order_by('-total_amount')[:10]
        
        return {
            'overall_stats': overall_stats,
            'status_distribution': list(status_distribution),
            'top_bonus_types': list(top_bonus_types),
            'top_departments': list(top_departments)
        }


class BonusBulkOperations:
    """Utility class for bulk operations on bonus records"""
    
    @staticmethod
    def bulk_approve(bonus_record_ids, approved_by, remarks=None):
        """Bulk approve bonus records"""
        updated_count = BonusRecord.objects.filter(
            id__in=bonus_record_ids,
            status='PENDING'
        ).update(
            status='APPROVED',
            approved_by=approved_by,
            approved_at=timezone.now(),
            remarks=remarks or ''
        )
        
        return updated_count
    
    @staticmethod
    def bulk_reject(bonus_record_ids, approved_by, remarks=None):
        """Bulk reject bonus records"""
        updated_count = BonusRecord.objects.filter(
            id__in=bonus_record_ids,
            status='PENDING'
        ).update(
            status='REJECTED',
            approved_by=approved_by,
            approved_at=timezone.now(),
            remarks=remarks or ''
        )
        
        return updated_count
    
    @staticmethod
    def bulk_mark_as_paid(bonus_record_ids):
        """Bulk mark bonus records as paid"""
        updated_count = BonusRecord.objects.filter(
            id__in=bonus_record_ids,
            status='APPROVED'
        ).update(status='PAID')
        
        return updated_count
    
    @staticmethod
    def bulk_update_bonus_amount(bonus_record_ids, new_amount):
        """Bulk update bonus amounts for pending records"""
        updated_count = BonusRecord.objects.filter(
            id__in=bonus_record_ids,
            status='PENDING'
        ).update(bonus_amount=new_amount)
        
        return updated_count
    
    @staticmethod
    def bulk_update_bonus_date(bonus_record_ids, new_date):
        """Bulk update bonus dates for pending records"""
        updated_count = BonusRecord.objects.filter(
            id__in=bonus_record_ids,
            status='PENDING'
        ).update(bonus_date=new_date)
        
        return updated_count
    
    @staticmethod
    def bulk_delete_pending(bonus_record_ids):
        """Bulk delete pending bonus records"""
        deleted_count, _ = BonusRecord.objects.filter(
            id__in=bonus_record_ids,
            status='PENDING'
        ).delete()
        
        return deleted_count


class BonusValidationUtils:
    """Utility class for bonus validation"""
    
    @staticmethod
    def validate_bonus_eligibility(employee, bonus_type, bonus_date):
        """Validate if employee is eligible for the bonus"""
        errors = []
        
        # Check if employee belongs to the same company as bonus type
        if employee.employee_company != bonus_type.company:
            errors.append("Employee and bonus type must belong to the same company")
        
        # Check if bonus type is active
        if not bonus_type.is_active:
            errors.append("Bonus type is not active")
        
        # Check if employee is active
        if employee.employee_status != 'Active':
            errors.append("Employee is not active")
        
        # Check if bonus date is not in the future
        if bonus_date > date.today():
            errors.append("Bonus date cannot be in the future")
        
        # Check if employee has been with company for minimum period (if required)
        # This is a business rule that can be customized
        min_tenure_days = 90  # 3 months
        if employee.employee_joining_date:
            tenure_days = (date.today() - employee.employee_joining_date).days
            if tenure_days < min_tenure_days:
                errors.append(f"Employee must have minimum {min_tenure_days} days tenure")
        
        return errors
    
    @staticmethod
    def calculate_bonus_amount(employee, bonus_type, base_amount=None):
        """Calculate bonus amount based on bonus type and employee"""
        if bonus_type.calculation_type == 'FIXED':
            return base_amount or bonus_type.default_amount
        
        elif bonus_type.calculation_type == 'PERCENTAGE':
            # This would require salary information from payroll system
            # For now, using a placeholder logic
            try:
                # Try to get employee's current salary (would need to be implemented)
                employee_salary = getattr(employee, 'current_salary', Decimal('50000'))
                percentage = base_amount or bonus_type.default_amount
                return (employee_salary * percentage) / 100
            except (AttributeError, TypeError):
                return bonus_type.default_amount
        
        elif bonus_type.calculation_type == 'PERFORMANCE':
            # This would require performance rating from performance management system
            try:
                performance_rating = getattr(employee, 'performance_rating', Decimal('1.0'))
                base = base_amount or bonus_type.default_amount
                return base * performance_rating
            except (AttributeError, TypeError):
                return bonus_type.default_amount
        
        elif bonus_type.calculation_type == 'VARIABLE':
            return base_amount or bonus_type.default_amount
        
        return bonus_type.default_amount
    
    @staticmethod
    def validate_bonus_amount(amount, bonus_type, employee=None):
        """Validate bonus amount based on business rules"""
        errors = []
        
        # Check if amount is positive
        if amount <= 0:
            errors.append("Bonus amount must be greater than zero")
        
        # Check maximum bonus limit (business rule)
        max_bonus_limit = Decimal('100000.00')  # Can be made configurable
        if amount > max_bonus_limit:
            errors.append(f"Bonus amount cannot exceed {max_bonus_limit}")
        
        # For percentage-based bonuses, validate percentage range
        if bonus_type.calculation_type == 'PERCENTAGE':
            if amount > 100:
                errors.append("Percentage bonus cannot exceed 100%")
        
        # Additional validation based on employee level (if needed)
        if employee:
            # Check if bonus amount is reasonable for employee's designation
            designation_weight = getattr(
                employee.employee_designation, 
                'designation_weight', 
                100
            )
            max_allowed = bonus_type.default_amount * (designation_weight / 100) * 2
            if amount > max_allowed:
                errors.append(f"Bonus amount too high for employee designation")
        
        return errors
    
    @staticmethod
    def check_duplicate_bonus(employee, bonus_type, bonus_date, exclude_id=None):
        """Check for duplicate bonus in the same period"""
        # Define period based on bonus type (can be customized)
        period_days = 365  # One year period for annual bonuses
        
        start_date = bonus_date - timedelta(days=period_days // 2)
        end_date = bonus_date + timedelta(days=period_days // 2)
        
        queryset = BonusRecord.objects.filter(
            employee=employee,
            bonus_type=bonus_type,
            bonus_date__range=[start_date, end_date],
            status__in=['PENDING', 'APPROVED', 'PAID']
        )
        
        if exclude_id:
            queryset = queryset.exclude(id=exclude_id)
        
        return queryset.exists()


class BonusExportUtils:
    """Utility class for exporting bonus data"""
    
    @staticmethod
    def export_bonus_records_csv(queryset, filename=None):
        """Export bonus records to CSV format"""
        import csv
        from django.http import HttpResponse
        
        if not filename:
            filename = f"bonus_records_{date.today().strftime('%Y%m%d')}.csv"
        
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        writer = csv.writer(response)
        
        # Write header
        writer.writerow([
            'Employee ID', 'Employee Name', 'Department', 'Bonus Type',
            'Bonus Amount', 'Bonus Date', 'Status', 'Approved By',
            'Approved Date', 'Remarks', 'Created Date'
        ])
        
        # Write data
        for record in queryset.select_related(
            'employee', 'bonus_type', 'employee__employee_department', 'approved_by'
        ):
            employee_name = f"{record.employee.employee_first_name} {record.employee.employee_last_name}"
            department = record.employee.employee_department.name if record.employee.employee_department else ''
            approved_by = f"{record.approved_by.employee_first_name} {record.approved_by.employee_last_name}" if record.approved_by else ''
            approved_date = record.approved_at.strftime('%Y-%m-%d %H:%M') if record.approved_at else ''
            
            writer.writerow([
                record.employee.employee_id,
                employee_name,
                department,
                record.bonus_type.bonus_name,
                str(record.bonus_amount),
                record.bonus_date.strftime('%Y-%m-%d'),
                record.get_status_display(),
                approved_by,
                approved_date,
                record.remarks,
                record.created_at.strftime('%Y-%m-%d %H:%M')
            ])
        
        return response
    
    @staticmethod
    def export_bonus_summary_excel(summary_data, filename=None):
        """Export bonus summary to Excel format"""
        try:
            import openpyxl
            from django.http import HttpResponse
            from io import BytesIO
            
            if not filename:
                filename = f"bonus_summary_{date.today().strftime('%Y%m%d')}.xlsx"
            
            # Create workbook
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Bonus Summary"
            
            # Write summary data
            row = 1
            for key, value in summary_data.items():
                ws.cell(row=row, column=1, value=str(key).replace('_', ' ').title())
                ws.cell(row=row, column=2, value=value)
                row += 1
            
            # Save to BytesIO
            output = BytesIO()
            wb.save(output)
            output.seek(0)
            
            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
            
        except ImportError:
            raise ImportError("openpyxl is required for Excel export functionality")


class BonusCalculationEngine:
    """Advanced bonus calculation engine"""
    
    @staticmethod
    def calculate_performance_bonus(employee, performance_score, base_amount):
        """Calculate performance-based bonus"""
        # Performance score should be between 0 and 5
        if not (0 <= performance_score <= 5):
            raise ValueError("Performance score must be between 0 and 5")
        
        # Define performance multipliers
        multipliers = {
            0: 0.0,    # No bonus
            1: 0.5,    # 50% of base
            2: 0.7,    # 70% of base
            3: 1.0,    # 100% of base
            4: 1.3,    # 130% of base
            5: 1.5     # 150% of base
        }
        
        multiplier = multipliers.get(int(performance_score), 1.0)
        return base_amount * Decimal(str(multiplier))
    
    @staticmethod
    def calculate_tenure_bonus(employee, base_amount):
        """Calculate tenure-based bonus"""
        if not employee.employee_joining_date:
            return base_amount
        
        tenure_years = (date.today() - employee.employee_joining_date).days / 365.25
        
        # Define tenure multipliers
        if tenure_years < 1:
            multiplier = 0.8
        elif tenure_years < 3:
            multiplier = 1.0
        elif tenure_years < 5:
            multiplier = 1.2
        elif tenure_years < 10:
            multiplier = 1.5
        else:
            multiplier = 2.0
        
        return base_amount * Decimal(str(multiplier))
    
    @staticmethod
    def calculate_department_bonus(employee, base_amount, department_performance=1.0):
        """Calculate department performance bonus"""
        # Department performance should be between 0.5 and 2.0
        if not (0.5 <= department_performance <= 2.0):
            department_performance = 1.0
        
        return base_amount * Decimal(str(department_performance))
    
    @staticmethod
    def calculate_prorated_bonus(base_amount, start_date, end_date, employee_join_date):
        """Calculate prorated bonus based on tenure during bonus period"""
        if employee_join_date > end_date:
            return Decimal('0.00')  # Employee not eligible
        
        # Calculate working days during bonus period
        effective_start = max(start_date, employee_join_date)
        total_days = (end_date - start_date).days + 1
        working_days = (end_date - effective_start).days + 1
        
        if working_days <= 0:
            return Decimal('0.00')
        
        proration_factor = working_days / total_days
        return base_amount * Decimal(str(proration_factor))