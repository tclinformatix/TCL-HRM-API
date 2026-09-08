from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.pagination import Pagination
from business_company.serializers import (CompanyListSerializer)
from ...models import AttendanceRecord, AttendanceRegularizationRequest
from ...serializers.attendance_record_serializer import AttendanceRecordSerializer
from business_company.models import CompanyLocation,Company,Holiday
from employee.models import EmployeeBasicInformation
from django.core.exceptions import ValidationError
from django.db.models import Q
from datetime import datetime
from django.shortcuts import get_object_or_404
from system_manager.utils.metadata_builder import MetadataBuilder
from django.db.models import Count
from system_manager.utils.name_search import NameSearch

class AttendanceRecordUtil:

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utility_information(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static")
        location = self.request.query_params.get("location")
        department = self.request.query_params.get("department")

        if static == "true":
            builder.add_choices("employee_status",EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
            builder.add_choices("status",AttendanceRecord.ATTENDANCE_STATUS)
            builder.add_choices("method_choide",AttendanceRecord.ATTENDANCE_METHOD_CHOICES)
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        if department == "true":
            builder.add_department()

        return builder.build()

    def fetch_attendance_records(self):
        try:
            company_id = self.request.query_params.get('company_id')
            date = self.request.query_params.get('date')

            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')
            status_filter = self.request.query_params.get('status')
            employee_status = self.request.query_params.get("employee_status")
            search = self.request.query_params.get('search')

            if not company_id:
                raise ValidationError("Company ID is required")
            if not date:
                raise ValidationError("Date is required")

            queryset = AttendanceRecord.objects.select_related('employee').filter(
                date=date,
                employee__employee_company__id=company_id,
                employee__employee_working_location__in=self.locations,
                employee__employee_status__in=['Active','On Leave','Resigned','Terminated','Retired']
            )
            
            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if employee_status:
                queryset = queryset.filter(employee__employee_status=employee_status)
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search) |
                    Q(employee__employee_id__icontains=search)
                )

            # The summary is deliberately computed BEFORE the status filter, and it is
            # the whole point of this ordering. The page's KPI cards double as status
            # filters: clicking "Late" narrowed this queryset, which zeroed every other
            # card and rewrote "Total" to the late count. The cards destroyed the very
            # numbers they exist to show.
            #
            # `.order_by()` is likewise load-bearing. Django folds any ordering field
            # into the GROUP BY, so aggregating an employee-ordered queryset grouped by
            # (status, employee) and every count came back as the last employee's - a
            # 1 - rather than the company's total.
            counts_by_status = dict(
                queryset.order_by()
                .values_list('status')
                .annotate(n=Count('status'))
                .values_list('status', 'n')
            )
            total_records = sum(counts_by_status.values())

            if status_filter:
                queryset = queryset.filter(status=status_filter.lower())
            queryset = queryset.order_by('employee__employee_id')
            attendance_stats = {
                'present_count': counts_by_status.get('present', 0),
                'late_count': counts_by_status.get('late', 0),
                'half_day_count': counts_by_status.get('half_day', 0),
                'on_leave_count': counts_by_status.get('on_leave', 0),
                'holiday_count': counts_by_status.get('holiday', 0),
                'exchanged_leave_count': counts_by_status.get('exchanged_leave', 0),
                'absent_count': counts_by_status.get('absent', 0),
            }

            # Paginate
            paginator = Pagination()
            paginated_qs = paginator.paginate_queryset(queryset, self.request)
            serializer = AttendanceRecordSerializer(paginated_qs, many=True)
            paginated_data = paginator.get_paginated_response(serializer.data)

            # Holiday
            holiday_data = self._get_holiday(company_id, date, location_id)

            return {
                'date': date,
                'is_locked':queryset.first().is_locked if queryset else False,
                'weekday':datetime.strptime(date, '%Y-%m-%d').date().strftime('%A'),
                **holiday_data,
                'paginated_data': paginated_data,
                'summary': {
                    'total_records': total_records,
                    **attendance_stats
                },
            }
        except Exception:
            raise

    def fetch_attendnace_record_detail(self,record_id):
        try:
            attendance_record = get_object_or_404(AttendanceRecord, id=record_id)
            return {
                'diplay_notes': AttendanceRecordUtil.get_display_notes(attendance_record),
                "notes": attendance_record.notes,
                "manually_attendance_notes": attendance_record.manually_attendance_notes,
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

    @staticmethod
    def get_display_notes(record):
        if not record:
            return ""
        
        notes_parts = []
        
        if record.manually_attendance_notes:        
            from employee.models import EmployeeBasicInformation
            try:
                created_by = record.created_by.username
                created_by = EmployeeBasicInformation.objects.get(employee_id=created_by)
                created_by_id = created_by.employee_id
                name = created_by.employee_full_name()
            except:
                name = 'Admin'
                created_by_id = 'Super User'
            
            reason = record.manually_attendance_notes
    
            notes_parts.append(f"Manually created by {name}({created_by_id}): {reason}")
        
        if record.is_regularized:
            try:
                from employee.models import EmployeeBasicInformation
                regularization = AttendanceRegularizationRequest.objects.filter(
                    attendance_record=record,
                    status='approved'
                ).first()
                
                if regularization:
                    reviewer_name = "Admin"
                    try:
                        if regularization.reviewed_by and hasattr(regularization.reviewed_by, 'employee_profile'):
                            employee = regularization.reviewed_by.employee_profile
                            reviewer_name = f"{employee.employee_full_name()} ({employee.employee_id})"
                        elif regularization.reviewed_by:
                            employee = EmployeeBasicInformation.objects.filter(
                                employee_id=regularization.reviewed_by.username
                            ).first()
                            if employee:
                                reviewer_name = f"{employee.employee_full_name()} ({employee.employee_id})"
                    except Exception as e:
                        pass
                    remarks = regularization.reviewer_comments or "Approved"
                    notes_parts.append(f"Regularized by {reviewer_name}: {remarks}")
            except Exception as e:
                pass
    
        notes_parts.append("Punches:")
        if record.notes:
            cleaned_notes = record.notes.replace(" +06", "")
            notes_parts.append(cleaned_notes)
        return "\n\n".join(notes_parts)