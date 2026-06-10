from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.pagination import Pagination
from business_company.serializers import (CompanyListSerializer,CompanyLocationListSerializer,CompanyDepartmentListSerializer)
from ...models import AttendanceRecord
from ...serializer import AttendanceRecordSerializer
from business_company.models import CompanyLocation,CompanyDepartment,Company,Holiday
from django.core.exceptions import ValidationError
from django.db.models import Q
from datetime import datetime

class AttendanceRecordUtil:

    def __init__(self,request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(request)

    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            information['status'] = {
                key: value.title()
                for key, value in AttendanceRecord.ATTENDANCE_STATUS
            }

            information['companies'] = CompanyListSerializer(self.companies,many=True).data
            if company_id:
                information['locations'] = self._get_locations(company_id)
                if location_id:
                    information['departments'] = self._get_department(company_id,location_id)
            return information
        except Exception:
            raise

    def _get_locations(self,company_id):
        try:
            location_ids = [location.id for location in self.locations]
            locations = CompanyLocation.objects.filter(company__id=company_id,id__in=location_ids)
            return CompanyLocationListSerializer(locations,many=True).data
        except Exception:
            raise

    def _get_department(self,company_id,location_id):
        try:
            departments = CompanyDepartment.objects.filter(company__id=company_id,location__id=location_id)
            return CompanyDepartmentListSerializer(departments,many=True).data
        except Exception:
            raise

    def fetch_attendance_records(self):
        try:
            company_id = self.request.query_params.get('company_id')
            date = self.request.query_params.get('date')

            location_id = self.request.query_params.get('location_id', None)
            department_id = self.request.query_params.get('department_id', None)
            status_filter = self.request.query_params.get('status', None)
            search = self.request.query_params.get('search', None)

            if not company_id:
                raise ValidationError("Company ID is required")
            if not date:
                raise ValidationError("Date is required")

            queryset = AttendanceRecord.objects.select_related('employee').filter(
                date=date,
                employee__employee_company__id=company_id
            )

            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter.lower())
            if search:
                queryset = queryset.filter(
                    Q(employee__employee_first_name__icontains=search) |
                    Q(employee__employee_middle_name__icontains=search) |
                    Q(employee__employee_last_name__icontains=search) |
                    Q(employee__employee_id__icontains=search)
                )
            queryset = queryset.order_by('employee__employee_id')

            # Summary stats computed on full queryset before pagination
            total_records = queryset.count()
            attendance_stats = {
                'present_count':queryset.filter(status='present').count(),
                'late_count':queryset.filter(status='late').count(),
                'half_day_count':queryset.filter(status='half day').count(),
                'on_leave_count':queryset.filter(status='on leave').count(),
                'holiday_count':queryset.filter(status='holiday').count(),
                'exchanged_leave_count':queryset.filter(status='exchanged leave').count(),
                'absent_count':queryset.filter(status='absent').count()
            }

            # department_breakdown = {}
            # if not department_id:
            #     departments = queryset.values_list('employee__employee_department__name', flat=True).distinct()
            #     for dept in departments:
            #         if dept:
            #             department_breakdown[dept] = queryset.filter(employee__employee_department__name=dept).count()

            # Paginate
            paginator = Pagination()
            paginated_qs = paginator.paginate_queryset(queryset, self.request)
            serializer = AttendanceRecordSerializer(paginated_qs, many=True)
            paginated_data = paginator.get_paginated_response(serializer.data)

            # Holiday
            holiday_data = self._get_holiday(company_id, date, location_id)

            return {
                'date': date,
                'weekday':datetime.strptime(date, '%Y-%m-%d').date().strftime('%A'),
                **holiday_data,
                'paginated_data': paginated_data,
                'summary': {
                    'total_records': total_records,
                    **attendance_stats
                    # 'department_breakdown': department_breakdown,
                }
            }
        except Exception:
            raise

    def _get_holiday(self, company_id, date, location_id=None):
        try:
            date = datetime.strptime(date, '%Y-%m-%d').date()
            company = Company.objects.get(id=company_id)
            location = CompanyLocation.objects.get(id=location_id) if location_id else None
            is_holiday = Holiday.is_date_off(company, date, location)

            holiday_name = None
            holiday_info = None

            if is_holiday:
                location_filter = Q(location=location) if location else Q(location__isnull=True)
                holiday = Holiday.objects.filter(
                    Q(company=company) & location_filter &
                    (Q(date=date, end_date__isnull=True) |
                     Q(date__lte=date, end_date__gte=date) |
                     Q(is_recurring_monthly=True, date__day=date.day) |
                     Q(is_recurring_yearly=True, date__day=date.day, date__month=date.month))
                ).first()
                if not holiday:
                    holiday = Holiday.objects.filter(
                        company=company,
                        is_recurring_weekly=True,
                    ).filter(location_filter).first()

                if holiday:
                    holiday_name = holiday.name
                    holiday_type = 'weekly' if holiday.is_recurring_weekly else \
                                   'monthly' if holiday.is_recurring_monthly else \
                                   'yearly' if holiday.is_recurring_yearly else 'one-time'
                    holiday_info = {
                        'name': holiday.name,
                        'type': holiday_type,
                        'description': holiday.description or ''
                    }

            return {
                'is_holiday': is_holiday,
                'holiday_name': holiday_name,
                'holiday_info': holiday_info,
            }
        except Exception:
            raise
