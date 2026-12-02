from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.pagination import Pagination
from business_company.serializers import (CompanyListSerializer)
from ...models import AttendanceRecord, AttendanceRegularizationRequest, BiotimePunch
from ...serializers.attendance_record_serializer import AttendanceRecordSerializer
from ...shift_resolver import company_tz, ownership_window, resolve_window
from business_company.models import CompanyLocation,Company,Holiday
from employee.models import EmployeeBasicInformation
from django.core.exceptions import ValidationError
from django.db.models import Q
from datetime import datetime
from django.shortcuts import get_object_or_404
from system_manager.utils.metadata_builder import MetadataBuilder
from django.db.models import Count
from django.db.models.functions import Least
from system_manager.utils.name_search import NameSearch
import logging

logger = logging.getLogger(__name__)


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

            # An employee's status is today's, but this page shows one past date. Exit
            # dates are often entered late: a resignation effective 1 Oct recorded on
            # 25 Oct leaves weeks of 'absent' rows written while they still looked
            # employed. Judge employment on the page's date instead, with the engine's
            # rule: an exit date is the first day gone, so a row counts only while the
            # earliest exit date is after it. That date check is also what lets
            # 'Inactive' in - they show for the days they actually worked.
            queryset = AttendanceRecord.objects.select_related('employee').annotate(
                employment_end_date=Least(
                    'employee__employee_termination_date',
                    'employee__employee_resigned_date',
                    'employee__employee_retired_date',
                    'employee__employee_inactive_date',
                )
            ).filter(
                Q(employment_end_date__isnull=True) | Q(employment_end_date__gt=date),
                date=date,
                employee__employee_company__id=company_id,
                employee__employee_working_location__in=self.locations,
                employee__employee_status__in=['Active', 'On Leave', 'Resigned', 'Terminated', 'Retired', 'Inactive'],
            ).exclude(employee__employee_joining_date__gt=date)
            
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
        """
        One record, with its punches read from storage rather than left inside a
        sentence.

        The punch block used to exist only as prose in ``notes``, and the client
        re-derived the punch list, the punch count and the shift by regex. The note's
        wording is not an API - when the sync rewrite changed it from
        ``Total punches: 4 ... ALL punches: ['09:00 AM', ...]`` to
        ``4 punch(es) (3 in, 1 out) ... All punches: 09 Mar 09:00:00 AM, ...`` every
        one of those regexes stopped matching, so the view modal showed "Total
        Punches: 0" and no punch list at all while the punches themselves were sitting
        in ``BiotimePunch``. Serve the structured data; the text stays for display.
        """
        try:
            attendance_record = get_object_or_404(
                AttendanceRecord.objects.select_related(
                    'employee', 'employee__employee_company',
                ),
                id=record_id,
            )

            # Same company scoping the list endpoint applies. Without it any user
            # holding 'record-attendance: view' could read any company's record by id.
            company = attendance_record.employee.employee_company if attendance_record.employee else None
            if company:
                PrivateUserData.can_action(self.request, company.pk)

            punch_details = AttendanceRecordUtil.get_punch_details(attendance_record)
            display_notes = AttendanceRecordUtil.get_display_notes(attendance_record)

            return {
                'id': attendance_record.id,
                'date': attendance_record.date,
                'employee_id': attendance_record.employee.employee_id if attendance_record.employee else None,
                'employee_name': attendance_record.employee.employee_full_name() if attendance_record.employee else None,
                'status': attendance_record.status,
                # Both spellings: 'diplay_notes' is the typo this endpoint has always
                # returned and clients key off it.
                'diplay_notes': display_notes,
                'display_notes': display_notes,
                "notes": attendance_record.notes,
                "manually_attendance_notes": attendance_record.manually_attendance_notes,
                **punch_details,
            }
        except Exception:
            raise

    @staticmethod
    def get_punch_details(record):
        """
        Every punch this record's shift owns, formatted in the company's timezone.

        Ownership - not calendar date - decides which punches belong here, so an
        overnight shift's early-morning exit is listed against the shift that started
        the evening before rather than against the next day.

        A record with no stored punches (manual entry, or a day that predates punch
        storage) returns an empty list and still reports the record's own check-in and
        check-out, which is what the client shows for those.
        """
        empty = {
            'total_punches': 0,
            'punches': [],
            'first_check_in': None,
            'last_check_out': None,
            'check_in_time': None,
            'check_out_time': None,
            'shift': None,
        }

        employee = getattr(record, 'employee', None)
        company = getattr(employee, 'employee_company', None) if employee else None
        if employee is None or company is None:
            return empty

        try:
            tz = company_tz(company)
            window = resolve_window(employee, record.date)
        except Exception:
            logger.exception(
                "Could not resolve the shift for attendance record %s; "
                "returning it without punch details", record.pk,
            )
            return empty

        def _time(moment):
            return moment.astimezone(tz).strftime('%I:%M:%S %p') if moment else None

        lower, upper = ownership_window(window)
        rows = (
            BiotimePunch.objects
            .filter(
                company=company,
                employee=employee,
                punch_time__gte=lower,
                punch_time__lt=upper,
            )
            .order_by('punch_time', 'biotime_id')
        )

        punches = [
            {
                'sequence': index,
                'time': _time(punch.punch_time),
                'date_time': punch.punch_time.astimezone(tz).strftime('%d %b %Y %I:%M:%S %p'),
                'punch_state': punch.get_punch_state_display(),
                'location': punch.area_alias or 'Unknown',
                'terminal': punch.terminal_alias or 'Unknown',
            }
            for index, punch in enumerate(rows, start=1)
        ]

        return {
            'total_punches': len(punches),
            'punches': punches,
            # The day's ends as the reader saw them, which is what the record itself
            # was computed from - not simply punches[0]/punches[-1], because a record
            # can carry an assumed check-out that never had a punch behind it.
            'first_check_in': _time(record.check_in_time) or (punches[0]['time'] if punches else None),
            'last_check_out': _time(record.check_out_time) or (punches[-1]['time'] if len(punches) > 1 else None),
            'check_in_time': _time(record.check_in_time),
            'check_out_time': _time(record.check_out_time),
            'shift': {
                'start': window.start_dt.astimezone(tz).strftime('%d %b %Y %I:%M %p'),
                'end': window.end_dt.astimezone(tz).strftime('%d %b %Y %I:%M %p'),
                'start_time': window.start_dt.astimezone(tz).strftime('%I:%M %p'),
                'end_time': window.end_dt.astimezone(tz).strftime('%I:%M %p'),
                'is_night_shift': window.is_night,
                'is_24_hour_shift': window.is_24h,
                # 'default' means no work schedule was found and a generic shift was
                # assumed - worth saying out loud rather than presenting as fact.
                'source': window.source,
                # The punch times this day accepts, so a punch missing from the list
                # can be explained by the punch-window settings.
                'punch_window_start': lower.astimezone(tz).strftime('%d %b %Y %I:%M %p'),
                'punch_window_end': upper.astimezone(tz).strftime('%d %b %Y %I:%M %p'),
            },
        }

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
    def user_label(user):
        """
        "Full Name (EmployeeID)" for a user linked to an employee, "username (Super User)"
        for a superuser with no employee record, the bare username otherwise, and None
        when no user was recorded.
        """
        if user is None:
            return None
        employee = user.employee_profile or EmployeeBasicInformation.objects.filter(
            employee_id=user.username
        ).first()
        if employee:
            return f"{employee.employee_full_name()} ({employee.employee_id})"
        if user.is_superuser:
            return f"{user.username} (Super User)"
        return user.username

    @staticmethod
    def get_display_notes(record):
        if not record:
            return ""

        notes_parts = []

        if record.manually_attendance_notes:
            reason = record.manually_attendance_notes
            # The manual-edit path sets only updated_by, so fall back to it.
            if record.created_by_id:
                notes_parts.append(f"Manually created by {AttendanceRecordUtil.user_label(record.created_by)}: {reason}")
            elif record.updated_by_id:
                notes_parts.append(f"Manually updated by {AttendanceRecordUtil.user_label(record.updated_by)}: {reason}")
            else:
                notes_parts.append(f"Manual entry: {reason}")

        if record.is_regularized:
            regularization = AttendanceRegularizationRequest.objects.select_related(
                'reviewed_by__employee_profile'
            ).filter(
                attendance_record=record,
                status='approved'
            ).first()

            if regularization:
                remarks = regularization.reviewer_comments or "Approved"
                reviewer = AttendanceRecordUtil.user_label(regularization.reviewed_by)
                if reviewer:
                    notes_parts.append(f"Regularized by {reviewer}: {remarks}")
                else:
                    notes_parts.append(f"Regularized: {remarks}")

        notes_parts.append("Punches:")
        if record.notes:
            cleaned_notes = record.notes.replace(" +06", "")
            notes_parts.append(cleaned_notes)
        return "\n\n".join(notes_parts)