from django.utils import timezone
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from audit.utils import AuditLogMixin
from attendance.models import AttendanceRecord
from attendance.serializers.attendance_record_serializer import AttendanceRecordSerializer
from datetime import datetime, timedelta
from attendance.models import AttendanceSettings
from manage_permissions.manage_permission_decorators import require_permission
from report_engine.formatting import build_report_filename, company_display_name
from report_engine.pdf_export_utils import SectionReportPDFExportUtil
from report_engine.sections import (
    FMT_DATE,
    FMT_INT,
    FMT_NUMBER,
    FMT_TEXT,
    card,
    cards_section,
    column,
    info_section,
    note_section,
    table_section,
)
from attendance import metrics
from dashboard.core.attendance_math import build_window

class EmployeeAttendanceRecordViewset(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def get_employee_from_user(self):
        """
        Get employee record associated with the logged-in HRMUser
        
        Based on your HRMUser model which has:
        employee_profile = OneToOneField('employee.EmployeeBasicInformation', ...)
        """
        try:
            # Check if user has an associated employee profile
            if not self.request.user.is_authenticated:
                return None
            
            # Get the employee profile from the HRMUser
            employee = self.request.user.employee_profile
            
            if employee is None:
                # User exists but is not linked to any employee
                return None
            
            return employee
            
        except AttributeError:
            # Handle case where employee_profile doesn't exist
            return None
        except Exception as e:
            # Log the error for debugging
            print(f"Error in get_employee_from_user: {e}")
            return None

    def get_date_range(self, period, reference_date=None,start_weekday=5):
        """
        Get date range based on period type
        
        Args:
            period: 'daily', 'weekly', 'monthly', 'yearly'
            reference_date: Date to base the period on (defaults to today)
        
        Returns:
            tuple: (start_date, end_date)
        """
        if reference_date is None:
            reference_date = timezone.now().date()
        elif isinstance(reference_date, str):
            reference_date = datetime.strptime(reference_date, '%Y-%m-%d').date()
        
        if period == 'daily':
            return reference_date, reference_date
        
        elif period == 'weekly':
            # Get the start of the week (Monday)
            offset = (reference_date.weekday() - start_weekday) % 7
            start_date = reference_date - timedelta(days=offset)
            end_date = start_date + timedelta(days=6)
            return start_date, end_date
        
        elif period == 'monthly':
            # Get the start and end of the month
            start_date = reference_date.replace(day=1)
            if reference_date.month == 12:
                end_date = reference_date.replace(year=reference_date.year + 1, month=1, day=1) - timedelta(days=1)
            else:
                end_date = reference_date.replace(month=reference_date.month + 1, day=1) - timedelta(days=1)
            return start_date, end_date
        
        elif period == 'yearly':
            # Get the start and end of the year
            start_date = reference_date.replace(month=1, day=1)
            end_date = reference_date.replace(month=12, day=31)
            return start_date, end_date
        
        else:
            raise ValidationError("Invalid period. Must be one of: daily, weekly, monthly, yearly")

    def get_attendance_summary(self, records):
        """
        Summary statistics for a set of attendance records.

        `average_work_hours` divides by the days actually WORKED, not by every
        row in the range. `metrics.average_work_hours` owns that definition and
        the workspace dashboard reads the same one, so the number on screen and
        the number in the PDF cannot disagree -- which is the exact class of
        drift `attendance/metrics.py` was created to end.
        """
        total_records = len(records)
        if total_records == 0:
            return {
                'total_days': 0,
                'present_days': 0,
                'absent_days': 0,
                'late_days': 0,
                'half_days': 0,
                'leave_days': 0,
                'total_work_hours': 0,
                'total_overtime_hours': 0,
                'worked_days': 0,
                'worked_hours': 0,
                'average_work_hours': None,
                'regularized_days': 0
            }
        
        status_counts = {}
        total_work_hours = 0
        total_overtime_hours = 0
        regularized_count = 0
        worked = []

        for record in records:
            # Count by status
            status_counts[record.status] = status_counts.get(record.status, 0) + 1

            # Sum hours
            if record.workhours:
                total_work_hours += float(record.workhours)
            if record.overtime_hours:
                total_overtime_hours += float(record.overtime_hours)

            # Kept as (status, hours) pairs so the shared definition decides
            # which of them belongs in the average.
            worked.append((record.status, record.workhours))

            # Count regularized
            if record.is_regularized:
                regularized_count += 1

        average = metrics.average_work_hours(worked)
        worked_days = sum(1 for status, _ in worked if metrics.worked_a_day(status))
        hours_on_worked_days = metrics.worked_hours(worked)
        
        return {
            'total_days': total_records,
            'present_days': status_counts.get('present', 0),
            'absent_days': status_counts.get('absent', 0),
            'late_days': status_counts.get('late', 0),
            'half_days': status_counts.get('half_day', 0),
            'leave_days': status_counts.get('on_leave', 0),
            'total_work_hours': round(total_work_hours, 2),
            'total_overtime_hours': round(total_overtime_hours, 2),
            'worked_days': worked_days,
            'worked_hours': round(hours_on_worked_days, 2),
            'average_work_hours': round(average, 2) if average is not None else None,
            'regularized_days': regularized_count
        }

    @require_permission(['my-attendance-report'],['view'])
    @action(detail=False, methods=['get'])
    def my_attendance(self, request):
        """
        Get attendance records for the logged-in employee
        
        Query Parameters:
        - period: daily, weekly, monthly, yearly (required)
        - date: YYYY-MM-DD format (optional, defaults to today)
        """
        # Check authentication first
        if not request.user.is_authenticated:
            return Response(
                {'error': 'Authentication required'}, 
                status=status.HTTP_401_UNAUTHORIZED
            )
        
        # Get the employee record
        employee = self.get_employee_from_user()
        if not employee:
            # Check if user exists but has no employee profile
            if not hasattr(request.user, 'employee_profile') or request.user.employee_profile is None:
                return Response(
                    {
                        'error': 'No employee profile linked to your account. Please contact HR to link your account to an employee profile.',
                        'user_info': {
                            'username': request.user.username,
                            'is_employee': request.user.is_employee
                        }
                    }, 
                    status=status.HTTP_403_FORBIDDEN
                )
            else:
                return Response(
                    {'error': 'Employee record not found'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
        
        # Get query parameters
        period = request.query_params.get('period')
        reference_date = request.query_params.get('date')
        
        if not period:
            return Response(
                {'error': 'Period parameter is required (daily, weekly, monthly, yearly)'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            company_attendance_settings = AttendanceSettings.objects.get(company=employee.employee_company)
            # Get date range
            start_date, end_date = self.get_date_range(period, reference_date,company_attendance_settings.week_start_date)
            
            # Filter attendance records
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('-date')
            
            # Serialize the data
            serializer = AttendanceRecordSerializer(attendance_records, many=True)
            
            # Generate summary
            summary = self.get_attendance_summary(attendance_records)
            
            return Response({
                'employee': {
                    'employee_id': employee.employee_id,
                    'name': employee.employee_full_name(),
                    'department': employee.employee_department.name if employee.employee_department else None,
                    'designation': employee.employee_designation.title if employee.employee_designation else None,
                },
                'period': {
                    'type': period,
                    'start_date': start_date,
                    'end_date': end_date,
                    'reference_date': reference_date or timezone.now().date()
                },
                'summary': summary,
                'records': serializer.data[::-1]
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['my-attendance-report'],['view'])
    @action(detail=False, methods=['get'])
    def attendance_report_download(self, request):
        """
        Download attendance report in various formats
    
        PDF only. This is an employee's own personal record, not a dataset --
        the Excel and CSV branches this used to carry were removed rather than
        left as options nobody should be choosing for a payslip-class document.

        Query Parameters:
        - period: daily, weekly, monthly, yearly (required)
        - date: YYYY-MM-DD format (optional, defaults to today)
        - file_format: pdf (optional, and the only accepted value). NOT
          `format`, which DRF reserves for content negotiation.
        """
        # Check authentication first
        if not request.user.is_authenticated:
            return Response(
                {'error': 'Authentication required'}, 
                status=status.HTTP_401_UNAUTHORIZED
            )
        
        # Get the employee record
        employee = self.get_employee_from_user()
        if not employee:
            # Check if user exists but has no employee profile
            if not hasattr(request.user, 'employee_profile') or request.user.employee_profile is None:
                return Response(
                    {
                        'error': 'No employee profile linked to your account. Please contact HR to link your account to an employee profile.',
                        'user_info': {
                            'username': request.user.username,
                            'is_employee': request.user.is_employee
                        }
                    }, 
                    status=status.HTTP_403_FORBIDDEN
                )
            else:
                return Response(
                    {'error': 'Employee record not found'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
        
        # Get query parameters
        period = request.query_params.get('period')
        reference_date = request.query_params.get('date')
        # `file_format`, and deliberately NOT `format`.
        #
        # The workspace dashboard used to send `?format=pdf`, which is why this
        # download never once worked. `format` is DRF's own content-negotiation
        # override (`URL_FORMAT_OVERRIDE`), so the request was rejected with a
        # 404 during renderer selection and never reached this method at all --
        # no alias here could rescue it. The caller must use `file_format`.
        file_type = (request.query_params.get('file_format') or 'pdf').lower()

        if not period:
            return Response(
                {'error': 'Period parameter is required (daily, weekly, monthly, yearly)'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        if file_type != 'pdf':
            return Response(
                {'error': 'This report is available as PDF only.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            company_attendance_settings = AttendanceSettings.objects.get(company=employee.employee_company)
            # Get date range
            start_date, end_date = self.get_date_range(period, reference_date,company_attendance_settings.week_start_date)
            
            # Filter attendance records
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('date')
            
            # Generate summary
            summary = self.get_attendance_summary(attendance_records)
            
            # The rate comes from the same window the workspace dashboard
            # reads, not from a second count made here. `attendance/metrics.py`
            # exists because the screen and the file used to disagree about the
            # same employee and the same month -- 0% on one, ~100% on the other.
            window = build_window(employee, start_date, end_date)

            # The house download-name convention, so this file is named like
            # every other report the two services hand out.
            filename = build_report_filename(
                employee.employee_company, f'My-Attendance-Report-{period}',
            )

            return self._generate_pdf_report(
                attendance_records, summary, employee, period,
                start_date, end_date, filename, window,
            )

        except ValidationError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    #: The day table's columns, in reading order: when, what kind of day, the
    #: punches, then what came of them. `width` is a share of the page, so the
    #: engine sizes them against the page rather than against a guess.
    PDF_COLUMNS = (
        column('date', 'Date', fmt=FMT_DATE, width=0.9),
        column('weekday', 'Day', align='center', width=0.55),
        column('status', 'Status', width=0.95),
        column('check_in', 'In', align='center', width=0.7),
        column('check_out', 'Out', align='center', width=0.7),
        column('work_hours', 'Worked (h)', fmt=FMT_NUMBER, width=0.8),
        column('overtime_hours', 'OT (h)', fmt=FMT_NUMBER, width=0.65),
        column('late_minutes', 'Late (min)', fmt=FMT_INT, width=0.7),
        column('method_in', 'Method In', width=0.85),
        column('method_out', 'Method Out', width=0.85),
        column('regularized', 'Fixed', align='center', width=0.6),
    )

    def _generate_pdf_report(self, records, summary, employee, period, start_date,
                             end_date, filename, window=None):
        """
        The employee's attendance for a period, as a PDF.

        Built from `report_engine` sections rather than hand-placed flowables.
        The version this replaces positioned its own tables: an employee block
        and a summary block side by side at fixed inch widths that came to 5.5in
        of a 7.5in page, so the two of them sat short of the day table beneath
        and nothing lined up with anything. Widths, column shares, the header
        band, page numbering and the footer all come from the engine now, which
        is the same code behind the twenty-seven other reports in this service --
        so this one is aligned by construction and stays aligned when the house
        style changes.

        The order answers the questions in the order they get asked: how did the
        period go (cards), whose period was it (parameters), what happened on
        each day (table), and how to read the two figures that need explaining
        (note).
        """
        company = employee.employee_company
        status_choices = dict(AttendanceRecord.ATTENDANCE_STATUS)
        method_choices = dict(AttendanceRecord.ATTENDANCE_METHOD_CHOICES)

        rows = []
        for record in records:
            local_in = self.to_local_time(record.check_in_time)
            local_out = self.to_local_time(record.check_out_time)
            rows.append({
                'date': record.date,
                'weekday': record.date.strftime('%a'),
                'status': status_choices.get(record.status, record.status or '')
                          .replace('_', ' ').title(),
                'check_in': local_in.strftime('%H:%M') if local_in else '—',
                'check_out': local_out.strftime('%H:%M') if local_out else '—',
                'work_hours': float(record.workhours) if record.workhours else None,
                'overtime_hours': (
                    float(record.overtime_hours) if record.overtime_hours else None
                ),
                'late_minutes': record.late_minutes or None,
                'method_in': method_choices.get(
                    record.check_in_method, record.check_in_method or '—'),
                'method_out': method_choices.get(
                    record.check_out_method, record.check_out_method or '—'),
                'regularized': 'Yes' if record.is_regularized else '—',
            })

        rate_display = window.serialize()['rate_display'] if window is not None else 'N/A'
        average = summary.get('average_work_hours')

        sections = [
            # Twelve cards, which the engine lays out four to a row -- so the
            # three rows are three questions, in the order they get asked, and
            # none of them is left with a stray card of its own.
            cards_section([
                # Row 1: where you stand. Owed comes first because every
                # percentage here is measured against it, and a reader who does
                # not know the denominator cannot check any of them.
                card('Working Days Owed',
                     window.working_days if window is not None else '—', fmt=FMT_INT),
                card('Days Worked', summary.get('worked_days', 0), fmt=FMT_INT),
                card('Attendance Rate', rate_display, fmt=FMT_TEXT),
                card('Absent', summary.get('absent_days', 0), fmt=FMT_INT),

                # Row 2: how the days broke down.
                card('Present', summary.get('present_days', 0), fmt=FMT_INT),
                card('Late', summary.get('late_days', 0), fmt=FMT_INT),
                card('Half Days', summary.get('half_days', 0), fmt=FMT_INT),
                card('On Leave', summary.get('leave_days', 0), fmt=FMT_INT),

                # Row 3: the hours. The first two reconcile against Days Worked
                # above -- hours / days = average. Putting the all-rows total
                # next to the average instead invited the reader to divide two
                # numbers that never shared a denominator.
                card('Hours on Days Worked', summary.get('worked_hours', 0)),
                card('Avg Hours / Day Worked',
                     f'{average:.2f}' if average is not None else 'N/A', fmt=FMT_TEXT),
                card('Total Overtime Hours', summary.get('total_overtime_hours', 0)),
                # Every hour on the books, worked day or not, so hours recorded
                # against a holiday or a leave day are not silently dropped --
                # they are usually a data problem worth seeing.
                card('Total Hours Recorded', summary.get('total_work_hours', 0)),
            ], header='This Period'),

            info_section({
                'Employee ID': str(employee.employee_id),
                'Name': employee.employee_full_name(),
                'Department': (employee.employee_department.name
                               if employee.employee_department else 'N/A'),
                'Designation': (employee.employee_designation.title
                                if employee.employee_designation else 'N/A'),
                'Period': f'{period.title()} — {start_date} to {end_date}',
                'Records': str(len(rows)),
                # A count of corrections, not a headline figure -- it belongs
                # with the parameters rather than in the grid above.
                'Regularized Days': str(summary.get('regularized_days', 0)),
            }, header='Report Parameters'),

            table_section(
                header='Day by Day',
                columns=list(self.PDF_COLUMNS),
                rows=rows,
                totals={'work_hours': 'sum', 'overtime_hours': 'sum'},
                empty_text='No attendance was recorded in this period.',
            ),

            note_section(
                f'{metrics.ATTENDANCE_RATE_LABEL}: approved leave counts toward '
                'attendance, because sanctioned leave is not absence, and the '
                'denominator is the days you were actually scheduled to work -- '
                'holidays, weekly offs and days with no shift on your schedule '
                'are not in it. '
                f'{metrics.AVERAGE_WORK_HOURS_LABEL}: averaged over the days you '
                'worked, not over every day in the period, because a holiday and '
                'an approved leave are not zero-hour working days. "Hours on Days '
                'Worked" divided by "Days Worked" is that average. "Total Hours '
                'Recorded" is every hour on the books including any recorded '
                'against a day off, so the two totals can differ.',
                header='How to read this',
            ),
        ]

        exporter = SectionReportPDFExportUtil(
            request=self.request,
            company=company,
            company_name=company_display_name(company) or 'NEXORA',
            report_title='My Attendance Report',
            sub_title=f'{period.title()}: {start_date} to {end_date}',
            # Portrait: this is one person's own document, not a workforce
            # register, and eleven narrow columns fit the page.
            is_landscape=False,
        )
        return exporter.render(sections, filename)

    def to_local_time(self, dt):
        if not dt:
            return None
        
        if isinstance(dt, datetime):
            return timezone.localtime(dt)
        
        if isinstance(dt, str):
            try:
                dt = datetime.fromisoformat(dt) 
                return timezone.localtime(dt)
            except Exception:
                return None
        
        return None