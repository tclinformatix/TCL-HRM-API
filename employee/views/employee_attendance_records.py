from django.db import transaction
from django.db.models import Q, Count, Sum, Avg
from django.shortcuts import get_object_or_404
from django.http import HttpResponse
from django.utils import timezone
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from audit.utils import AuditLogMixin
from employee.models import EmployeeBasicInformation
from attendance.models import AttendanceRecord
from attendance.serializers import AttendanceRecordSerializer
from datetime import datetime, timedelta, date
import pandas as pd
import io
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.units import inch
import csv
from attendance.models import AttendanceSettings
from manage_permissions.manage_permission_decorators import require_permission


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
            'half_days': status_counts.get('half day', 0),
            'leave_days': status_counts.get('on leave', 0),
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
        # Create Excel file in memory
        output = io.BytesIO()
        
        # Create status display mapping
        status_choices = dict(AttendanceRecord.ATTENDANCE_STATUS)
        method_choices = dict(AttendanceRecord.ATTENDANCE_METHOD_CHOICES)
        
        # Create DataFrame
        data = []
        for record in records:
            data.append({
                'Date': record.date,
                'Status': status_choices.get(record.status, record.status),
                'Check In Time': record.check_in_time.strftime('%H:%M:%S') if record.check_in_time else '',
                'Check Out Time': record.check_out_time.strftime('%H:%M:%S') if record.check_out_time else '',
                'Check In Location': record.check_in_location,
                'Check Out Location': record.check_out_location,
                'Work Hours': record.workhours or 0,
                'Overtime Hours': record.overtime_hours or 0,
                'Check In Method': method_choices.get(record.check_in_method, record.check_in_method),
                'Check Out Method': method_choices.get(record.check_out_method, record.check_out_method),
                'Regularized': 'Yes' if record.is_regularized else 'No',
                'Notes': record.notes or ''
            })
        
        df = pd.DataFrame(data)
        
        # Write to Excel with multiple sheets
        with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
            # Summary sheet
            summary_df = pd.DataFrame([summary])
            summary_df.to_excel(writer, sheet_name='Summary', index=False)
            
            # Employee info sheet
            employee_info = pd.DataFrame([{
                'Employee ID': employee.employee_id,
                'Name': employee.employee_full_name(),
                'Department': employee.employee_department.name if employee.employee_department else '',
                'Designation': employee.employee_designation.title if employee.employee_designation else '',
                'Period': period.title(),
                'Start Date': start_date,
                'End Date': end_date,
                'Report Generated On': timezone.now().strftime('%Y-%m-%d %H:%M:%S')
            }])
            employee_info.to_excel(writer, sheet_name='Employee Info', index=False)
            
            # Attendance records sheet
            if not df.empty:
                df.to_excel(writer, sheet_name='Attendance Records', index=False)
        
        output.seek(0)
        
        # Create response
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
        doc = SimpleDocTemplate(buffer, pagesize=A4)
        styles = getSampleStyleSheet()
        story = []
        
        # Create status display mapping
        status_choices = dict(AttendanceRecord.ATTENDANCE_STATUS)
        
        # Title
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=30,
            alignment=1  # Center alignment
        )
        story.append(Paragraph(f"Attendance Report - {period.title()}", title_style))
        story.append(Spacer(1, 20))
        
        # Employee Information
        employee_data = [
            ['Employee ID:', employee.employee_id],
            ['Name:', employee.employee_full_name()],
            ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
            ['Designation:', employee.employee_designation.title if employee.employee_designation else 'N/A'],
            ['Period:', f"{start_date} to {end_date}"],
            ['Report Generated:', timezone.now().strftime('%Y-%m-%d %H:%M:%S')]
        ]
        
        employee_table = Table(employee_data, colWidths=[2*inch, 4*inch])
        employee_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
            ('BACKGROUND', (1, 0), (1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(employee_table)
        story.append(Spacer(1, 20))
        
        # Summary
        story.append(Paragraph("Summary", styles['Heading2']))
        summary_data = [['Metric', 'Value']]
        for key, value in summary.items():
            summary_data.append([key.replace('_', ' ').title(), str(value)])
        
        summary_table = Table(summary_data, colWidths=[3*inch, 2*inch])
        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 14),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black)
        ]))
        
        story.append(summary_table)
        story.append(Spacer(1, 20))
        
        # Attendance Records
        if records:
            story.append(Paragraph("Attendance Records", styles['Heading2']))
            
            # Create table data
            table_data = [['Date', 'Status', 'Check In', 'Check Out', 'Work Hrs', 'OT Hrs']]
            
            for record in records:
                table_data.append([
                    record.date.strftime('%Y-%m-%d'),
                    status_choices.get(record.status, record.status),
                    record.check_in_time.strftime('%H:%M') if record.check_in_time else '-',
                    record.check_out_time.strftime('%H:%M') if record.check_out_time else '-',
                    str(record.workhours or '-'),
                    str(record.overtime_hours or '-')
                ])
            
            # Create table
            records_table = Table(table_data, colWidths=[1.2*inch, 1.2*inch, 1*inch, 1*inch, 0.8*inch, 0.8*inch])
            records_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 10),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
            ]))
            
            story.append(records_table)
        
        # Build PDF
        doc.build(story)
        buffer.seek(0)
        
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}.pdf"'
        return response