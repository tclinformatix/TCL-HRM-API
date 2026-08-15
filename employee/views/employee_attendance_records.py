from django.http import HttpResponse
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
import pandas as pd
import io,os
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.units import inch
import csv
from attendance.models import AttendanceSettings
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.numbered_canvas import NumberedCanvas
from reportlab.platypus import Image
from reportlab.lib.enums import TA_LEFT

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
        """Generate summary statistics for attendance records"""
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
                'average_work_hours': 0,
                'regularized_days': 0
            }
        
        status_counts = {}
        total_work_hours = 0
        total_overtime_hours = 0
        regularized_count = 0
        
        for record in records:
            # Count by status
            status_counts[record.status] = status_counts.get(record.status, 0) + 1
            
            # Sum hours
            if record.workhours:
                total_work_hours += float(record.workhours)
            if record.overtime_hours:
                total_overtime_hours += float(record.overtime_hours)
            
            # Count regularized
            if record.is_regularized:
                regularized_count += 1
        
        return {
            'total_days': total_records,
            'present_days': status_counts.get('present', 0),
            'absent_days': status_counts.get('absent', 0),
            'late_days': status_counts.get('late', 0),
            'half_days': status_counts.get('half_day', 0),
            'leave_days': status_counts.get('on_leave', 0),
            'total_work_hours': round(total_work_hours, 2),
            'total_overtime_hours': round(total_overtime_hours, 2),
            'average_work_hours': round(total_work_hours / total_records if total_records > 0 else 0, 2),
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
    
        Query Parameters:
        - period: daily, weekly, monthly, yearly (required)
        - date: YYYY-MM-DD format (optional, defaults to today)
        - format: excel, csv, pdf (required)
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
        file_type = request.query_params.get('file_format', '').lower()
        
        if not period:
            return Response(
                {'error': 'Period parameter is required (daily, weekly, monthly, yearly)'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if file_type not in ['excel', 'csv', 'pdf']:
            return Response(
                {'error': 'Format parameter is required (excel, csv, pdf)'}, 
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
            
            # Generate filename
            filename = f"Attendance_Report_{employee.employee_id}_{period}_{start_date}_to_{end_date}"
            
            if file_type == 'excel':
                return self._generate_excel_report(attendance_records, summary, employee, period, start_date, end_date, filename)
            elif file_type == 'csv':
                return self._generate_csv_report(attendance_records, summary, employee, period, start_date, end_date, filename)
            elif file_type == 'pdf':
                return self._generate_pdf_report(attendance_records, summary, employee, period, start_date, end_date, filename)
                
        except ValidationError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _generate_excel_report(self, records, summary, employee, period, start_date, end_date, filename):
        """Generate Excel report"""
        output = io.BytesIO()

        status_choices = dict(AttendanceRecord.ATTENDANCE_STATUS)
        method_choices = dict(AttendanceRecord.ATTENDANCE_METHOD_CHOICES)

        data = []
        for record in records:
            local_check_in = self.to_local_time(record.check_in_time)
            local_check_out = self.to_local_time(record.check_out_time)
            if local_check_in and local_check_out:
                work_duration = local_check_out - local_check_in
                work_hours = round(work_duration.total_seconds() / 3600, 1)
            else:
                work_hours = 0
            data.append({
                'Date': record.date.strftime('%d/%m/%y'),
                'Status': status_choices.get(record.status, record.status).replace('_', ' ').title(),
                'Check In': local_check_in.strftime('%H:%M:%S') if local_check_in else '-',
                'Check Out': local_check_out.strftime('%H:%M:%S') if local_check_out else '-',
                'Work Hrs': work_hours or '-',
                'OT Hrs': record.overtime_hours or '-',
                'Method In': method_choices.get(record.check_in_method, record.check_in_method or '-'),
                'Method Out': method_choices.get(record.check_out_method, record.check_out_method or '-'),
                'Regularized': 'Yes' if record.is_regularized else 'No',
            })

        df = pd.DataFrame(data)

        with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
            workbook = writer.book

            # --- Formats ---
            header_fmt = workbook.add_format({
                'bold': True, 'bg_color': '#808080', 'font_color': '#FFFFFF',
                'border': 1, 'align': 'center', 'valign': 'vcenter'
            })
            label_fmt = workbook.add_format({
                'bold': True, 'bg_color': '#D3D3D3', 'border': 1,
                'align': 'left', 'valign': 'vcenter'
            })
            value_fmt = workbook.add_format({
                'border': 1, 'align': 'left', 'valign': 'vcenter'
            })
            row_odd_fmt = workbook.add_format({
                'bg_color': '#FFFFFF', 'border': 1, 'align': 'center', 'valign': 'vcenter'
            })
            row_even_fmt = workbook.add_format({
                'bg_color': '#F2F2F2', 'border': 1, 'align': 'center', 'valign': 'vcenter'
            })
            summary_header_fmt = workbook.add_format({
                'bold': True, 'bg_color': '#808080', 'font_color': '#FFFFFF',
                'border': 1, 'align': 'left', 'valign': 'vcenter'
            })

            # --- Employee Info Sheet ---
            info_sheet = workbook.add_worksheet('Employee Info')
            info_rows = [
                ('Employee ID', str(employee.employee_id)),
                ('Name', employee.employee_full_name()),
                ('Department', employee.employee_department.name if employee.employee_department else 'N/A'),
                ('Designation', employee.employee_designation.title if employee.employee_designation else 'N/A'),
                ('Period', period.title()),
                ('Start Date', str(start_date)),
                ('End Date', str(end_date)),
                ('Generated', timezone.now().strftime('%Y-%m-%d %H:%M')),
            ]
            info_sheet.set_column(0, 0, 20)
            info_sheet.set_column(1, 1, 35)
            for row_idx, (label, value) in enumerate(info_rows):
                info_sheet.write(row_idx, 0, label, label_fmt)
                info_sheet.write(row_idx, 1, value, value_fmt)

            # --- Summary Sheet ---
            summary_sheet = workbook.add_worksheet('Summary')
            summary_sheet.set_column(0, 0, 28)
            summary_sheet.set_column(1, 1, 15)
            summary_sheet.write(0, 0, 'Metric', summary_header_fmt)
            summary_sheet.write(0, 1, 'Value', summary_header_fmt)
            for row_idx, (key, value) in enumerate(summary.items(), start=1):
                fmt = row_even_fmt if row_idx % 2 == 0 else row_odd_fmt
                summary_sheet.write(row_idx, 0, key.replace('_', ' ').title(), fmt)
                summary_sheet.write(row_idx, 1, str(value), fmt)

            # --- Attendance Records Sheet ---
            if not df.empty:
                rec_sheet = workbook.add_worksheet('Attendance Records')
                col_widths = [12, 14, 10, 10, 10, 10, 16, 16, 12]
                for col_idx, (col_name, width) in enumerate(zip(df.columns, col_widths)):
                    rec_sheet.set_column(col_idx, col_idx, width)
                    rec_sheet.write(0, col_idx, col_name, header_fmt)
                for row_idx, row in enumerate(df.itertuples(index=False), start=1):
                    fmt = row_even_fmt if row_idx % 2 == 0 else row_odd_fmt
                    for col_idx, value in enumerate(row):
                        rec_sheet.write(row_idx, col_idx, value, fmt)

        output.seek(0)
        response = HttpResponse(
            output.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}.xlsx"'
        return response

    def _generate_csv_report(self, records, summary, employee, period, start_date, end_date, filename):
        """Generate CSV report"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}.csv"'
        
        writer = csv.writer(response)
        
        # Create status display mapping
        status_choices = dict(AttendanceRecord.ATTENDANCE_STATUS)
        method_choices = dict(AttendanceRecord.ATTENDANCE_METHOD_CHOICES)
        
        # Employee info
        writer.writerow(['Employee Information'])
        writer.writerow(['Employee ID', employee.employee_id])
        writer.writerow(['Name', employee.employee_full_name()])
        writer.writerow(['Department', employee.employee_department.name if employee.employee_department else ''])
        writer.writerow(['Designation', employee.employee_designation.title if employee.employee_designation else ''])
        writer.writerow(['Period', period.title()])
        writer.writerow(['Start Date', start_date])
        writer.writerow(['End Date', end_date])
        writer.writerow(['Report Generated On', timezone.now().strftime('%Y-%m-%d %H:%M:%S')])
        writer.writerow([])
        
        # Summary
        writer.writerow(['Summary'])
        for key, value in summary.items():
            writer.writerow([key.replace('_', ' ').title(), value])
        writer.writerow([])
        
        # Attendance records
        writer.writerow(['Attendance Records'])
        writer.writerow([
            'Date', 'Status', 'Check In Time', 'Check Out Time',
            'Check In Location', 'Check Out Location', 'Work Hours', 'Overtime Hours',
            'Check In Method', 'Check Out Method', 'Regularized', 'Notes'
        ])
        
        for record in records:
            writer.writerow([
                record.date,
                status_choices.get(record.status, record.status),
                record.check_in_time.strftime('%H:%M:%S') if record.check_in_time else '',
                record.check_out_time.strftime('%H:%M:%S') if record.check_out_time else '',
                record.check_in_location,
                record.check_out_location,
                record.workhours or 0,
                record.overtime_hours or 0,
                method_choices.get(record.check_in_method, record.check_in_method),
                method_choices.get(record.check_out_method, record.check_out_method),
                'Yes' if record.is_regularized else 'No',
                record.notes or ''
            ])
        
        return response

    def _generate_pdf_report(self, records, summary, employee, period, start_date, end_date, filename):
        """Generate PDF report"""
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            leftMargin=0.4*inch,
            rightMargin=0.4*inch,
            topMargin=0.4*inch,
            bottomMargin=0.8*inch
        )
        styles = getSampleStyleSheet()
        story = []

        status_choices = dict(AttendanceRecord.ATTENDANCE_STATUS)

        company_logo_cell = ''
        if employee.employee_company and employee.employee_company.logo:
            try:
                logo_path = employee.employee_company.logo.path
                if os.path.exists(logo_path):
                    company_logo = Image(logo_path, width=80, height=120)
                    company_logo.hAlign = 'LEFT'
                    company_logo_cell = company_logo
            except Exception:
                pass

        nexora_logo_cell = NumberedCanvas.get_nexora_logo(width=50, height=40)

        title_style = ParagraphStyle(
            'HeaderTitle',
            parent=styles['Heading1'],
            fontSize=13,
            alignment=1,
            fontName='Helvetica-Bold',
            spaceAfter=0,
        )

        cell_style = ParagraphStyle(
            'Helvetica',
            parent=styles["Normal"],
            fontSize=8,
            leading=11,
            alignment=TA_LEFT
        )
        title_para = Paragraph(f"Attendance Report<br/><font size=9>{period.title()}: {start_date} to {end_date}</font>", title_style)

        header_table = Table(
            [[company_logo_cell, title_para, nexora_logo_cell]],
            colWidths=[1.2*inch, None, 1.0*inch]
        )
        header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        story.append(header_table)
        story.append(Spacer(1, 8))

        emp_data = [
            [Paragraph('<b>Employee ID:</b>', cell_style), Paragraph(str(employee.employee_id), cell_style)],
            [Paragraph('<b>Name:</b>', cell_style), Paragraph(employee.employee_full_name(), cell_style)],
            [Paragraph('<b>Department:</b>', cell_style), Paragraph(employee.employee_department.name if employee.employee_department else 'N/A', cell_style)],
            [Paragraph('<b>Designation:</b>', cell_style), Paragraph(employee.employee_designation.title if employee.employee_designation else 'N/A', cell_style)],
        ]
        emp_table = Table(emp_data, colWidths=[1.1*inch, 1.6*inch])
        emp_table.setStyle(TableStyle([
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ]))

        summary_data = [[Paragraph('<b>Metric</b>', cell_style), Paragraph('<b>Value</b>', cell_style)]]
        for key, value in summary.items():
            summary_data.append([
                Paragraph(key.replace('_', ' ').title(), cell_style),
                Paragraph(str(value), cell_style)
            ])
        summary_table = Table(summary_data, colWidths=[1.6*inch, 0.8*inch])
        summary_table.setStyle(TableStyle([
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.Color(0.95, 0.95, 0.95)]),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ]))

        # Place emp info and summary side by side
        two_col = Table([[emp_table, summary_table]], colWidths=[2.9*inch, 2.6*inch])
        two_col.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        story.append(two_col)
        story.append(Spacer(1, 8))

        # --- Attendance Records Table ---
        if records:
            header_style = ParagraphStyle('TH', parent=styles['Normal'], fontSize=7, fontName='Helvetica-Bold', alignment=1)
            cell_style = ParagraphStyle('TD', parent=styles['Normal'], fontSize=7, alignment=1)

            table_data = [[
                Paragraph('Date', header_style),
                Paragraph('Status', header_style),
                Paragraph('Check In', header_style),
                Paragraph('Check Out', header_style),
                Paragraph('Work Hrs', header_style),
                Paragraph('OT Hrs', header_style),
                Paragraph('Method In', header_style),
                Paragraph('Method Out', header_style),
                Paragraph('Regularized', header_style),
            ]]

            method_choices = dict(AttendanceRecord.ATTENDANCE_METHOD_CHOICES)

            for record in records:
                local_check_in = self.to_local_time(record.check_in_time)
                local_check_out = self.to_local_time(record.check_out_time)
                if local_check_in and local_check_out:
                    work_duration = local_check_out - local_check_in
                    work_hours = round(work_duration.total_seconds() / 3600, 1)
                else:
                    work_hours = 0
                table_data.append([
                    Paragraph(record.date.strftime('%d/%m/%y'), cell_style),
                    Paragraph(status_choices.get(record.status, record.status).replace('_', ' ').title(), cell_style),
                    Paragraph(local_check_in.strftime('%H:%M:%S') if local_check_in else '-', cell_style),
                    Paragraph(local_check_out.strftime('%H:%M:%S') if local_check_out else '-', cell_style),
                    Paragraph(str(work_hours or '-'), cell_style),
                    Paragraph(str(record.overtime_hours or '-'), cell_style),
                    Paragraph(method_choices.get(record.check_in_method, record.check_in_method or '-'), cell_style),
                    Paragraph(method_choices.get(record.check_out_method, record.check_out_method or '-'), cell_style),
                    Paragraph('Yes' if record.is_regularized else 'No', cell_style),
                ])

            page_width, _ = A4
            usable_width = page_width - (doc.leftMargin + doc.rightMargin)
            weights = [1.0, 0.9, 0.8, 0.9, 0.8, 0.7, 1.0, 1.1, 0.9]
            total_weight = sum(weights)

            col_widths = [(w / total_weight) * usable_width for w in weights]
            records_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            records_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTSIZE', (0, 0), (-1, -1), 7),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ('TOPPADDING', (0, 0), (-1, -1), 3),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.Color(0.95, 0.95, 0.95)]),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ]))
            story.append(records_table)

        doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
        buffer.seek(0)

        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}.pdf"'
        return response
    
    def to_local_time(self,dt):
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