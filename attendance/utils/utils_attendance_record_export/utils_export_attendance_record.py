from rest_framework import status
from datetime import datetime, timedelta,date
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from ...models import AttendanceSettings,AttendanceRecord,AttendanceRegularizationRequest
from django.db.models import Sum
import pytz,os,io
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.enums import TA_CENTER
from io import BytesIO
from .utils_numbered_canvas import NumberedCanvas
from service_leave_management.audit_utils import AuditLogMixin
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from django.utils import timezone

STATUS_COLORS_PDF = {
    'present':        colors.Color(198/255, 239/255, 206/255),   # Light green
    'absent':         colors.Color(240/255, 129/255, 129/255),   # Light red
    'no record':      colors.Color(240/255, 129/255, 129/255),   # Same as absent
    'late':           colors.Color(245/255, 241/255, 78/255),    # Yellow
    'half day':       colors.Color(255/255, 229/255, 153/255),   # Soft orange
    'on leave':       colors.Color(149/255, 179/255, 215/255),   # Blue tone
    'exchanged leave':colors.Color(180/255, 167/255, 214/255),   # Purple tone
    'holiday':        colors.Color(191/255, 191/255, 191/255),   # Grey
}

STATUS_COLORS_EXCEL = {
    'present':         "C6EFCE",  # Light green
    'absent':          "F08181",  # Light red
    'no record':       "F08181",  # Same as absent
    'late':            "F5F14E",  # Yellow
    'half day':        "FFE599",  # Soft orange
    'on leave':        "95B3D7",  # Blue
    'exchanged leave': "B4A7D6",  # Purple
    'holiday':         "C9C9C9",  # Grey
}

class ExportAttendanceRecordUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request  

    def export_employee_daily_attendance(self):
        try:
            employee_id = self.request.query_params.get('employee_id')
            report_date = self.request.query_params.get('date')  
            company_id = self.request.query_params.get('company_id')
            
            if not all([employee_id, report_date, company_id]):
                return {'error': 'Missing required parameters.'}, status.HTTP_400_BAD_REQUEST
            
            # Parse date
            try:
                target_date = datetime.strptime(report_date, '%Y-%m-%d').date()
            except ValueError:
                return {'error': 'Invalid date format. Use YYYY-MM-DD.'}, status.HTTP_400_BAD_REQUEST
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error': 'Company not found.'}, status.HTTP_404_NOT_FOUND
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return {'error': 'Employee not found.'}, status.HTTP_404_NOT_FOUND

            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            
            # Get attendance record for the date
            attendance_record = AttendanceRecord.objects.filter(employee=employee,date=target_date).first()
            total_late_minutes = attendance_record.late_minutes if attendance_record else 0
            total_late_hours=round(total_late_minutes /60 ,2)
            # Get basic attendance info
            worked_hours = 0
            overtime_hours = 0
            
            if attendance_record:
                worked_hours = attendance_record.workhours or 0
                overtime_hours = attendance_record.overtime_hours or 0

            return (company,employee,attendance_record,worked_hours,overtime_hours,total_late_hours,target_date,report_date,attendance_settings)
        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_daily_attendance_excel(self):
        try:
            company,employee,attendance_record,worked_hours,overtime_hours,total_late_hours,target_date,report_date,attendance_settings = self.export_employee_daily_attendance()
            wb = Workbook()
            ws = wb.active
            ws.title = "Daily Attendance"
            
            # Define styles
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Company Information Section
            row = 1
            columns_count = 5
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = f"DAILY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            
            # Employee Information
            employee_info = [
                ['Employee ID:', employee.employee_id],
                ['Name:', employee.employee_full_name()],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Date:', target_date.strftime('%Y-%m-%d')],
                ['Day:', target_date.strftime('%A')]
            ]
            
            for info_row in employee_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            row += 1
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = "ATTENDANCE SUMMARY"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            
            row += 1
            # Attendance Summary
            attendance_data = [
                ['Clock In:', attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_in_time else '--:--:--'],
                ['Clock Out:', attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_out_time else '--:--:--'],
                ['Total Hours:', self.format_hours_minutes(worked_hours) if worked_hours else "0 hrs 0 mints"],
                ['Overtime Hours:', self.format_hours_minutes(overtime_hours) if overtime_hours else "0 hrs 0 mints"],
                ['Late Hours:', self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints"],
                ['Status:', attendance_record.status if attendance_record else 'no record']
            ]
            
            for attendance_row in attendance_data:
                for col, value in enumerate(attendance_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Notes
            if attendance_record and attendance_record.notes:
                row += 1
                ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
                cell = ws[f'A{row}']
                cell.value = "NOTES"
                cell.font = Font(bold=True, size=14)
                cell.alignment = center_alignment
                
                row += 1
                ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
                cell = ws[f'A{row}']
                cell.value = attendance_record.notes
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="Daily_Attendance_{employee.employee_id}_{report_date}.xlsx"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the Excel generation
            self.log_action(
                request=self.request,
                record_id=str(employee.employee_id),
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_daily_excel',
                    'employee_id': employee.employee_id,
                    'company_id': company.pk,
                    'date': report_date
                }
            )
            return response, status.HTTP_200_OK
        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_daily_attendance_pdf(self):
        try:
            company,employee,attendance_record,worked_hours,overtime_hours,total_late_hours,target_date,report_date,attendance_settings = self.export_employee_daily_attendance()
            # Create PDF
            buffer = io.BytesIO()
            doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.3*inch,
                bottomMargin=0.7*inch)
            styles = getSampleStyleSheet()
            story = []
            
            # Title
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading1'],
                fontSize=15,
                spaceAfter=10,
                alignment=1  # Center text inside its cell
            )

            subtitle_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=12,
                spaceAfter=10,
                alignment=1  # Center text inside its cell
            )

            # Prepare logo
            if company.logo and os.path.exists(company.logo.path):
                logo = Image(company.logo.path, width=90, height=90)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            # Title text
            title = Paragraph(f"{company.name.upper()}<br/>",title_style)
            sub_heading = Paragraph(f"Daily Attendance Report of {employee.employee_full_name()} ({employee.employee_id})", subtitle_style)
            nexora_logo = NumberedCanvas.get_nexora_logo()
            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )

            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            story.append(header_table)
            story.append(Spacer(1, 5))
            story.append(sub_heading)
            story.append(Spacer(1, 5))
            
            # Employee Information
            employee_data = [
                ['Employee ID:', employee.employee_id],
                ['Name:', employee.employee_full_name()],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Date:', target_date.strftime('%Y-%m-%d')],
                ['Day:', target_date.strftime('%A')]
            ]
            
            employee_table = Table(employee_data, colWidths=[2*inch, 3*inch])
            employee_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            story.append(employee_table)
            story.append(Spacer(1, 20))
            attendance_data = [
                ['Clock In:', attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_in_time else '--:--:--'],
                ['Clock Out:', attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_out_time else '--:--:--'],
                ['Total Hours:',  self.format_hours_minutes(worked_hours)],
                ['Overtime Hours:', self.format_hours_minutes(overtime_hours)],
                ['Late Hours :', self.format_hours_minutes(total_late_hours)],
                ['Status:', attendance_record.status if attendance_record else 'no record']
            ]
            attendance_table = Table(attendance_data, colWidths=[2*inch, 3*inch])
            attendance_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ]))
            story.append(Paragraph("Attendance Summary", styles['Heading2']))
            story.append(attendance_table)
            story.append(Spacer(1, 20))
        
            
            # Notes
            if attendance_record and attendance_record.notes:
                story.append(Spacer(1, 20))
                story.append(Paragraph("Notes", styles['Heading2']))
                story.append(Paragraph(attendance_record.notes, styles['Normal']))
            # self.add_pdf_footer(story)
            doc.build(story,canvasmaker=NumberedCanvas)    
            
            # Log the PDF generation
            self.log_action(
                request=self.request,
                action='PDF_REPORT',
                record_id=str(employee.employee_id),
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'daily_pdf',
                    'employee_id':employee.employee_id,
                    'company_id': company.pk,
                    'date': report_date
                }
            )
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="Daily_Attendance_{employee.employee_id}_{report_date}.pdf"'
            return response, status.HTTP_200_OK
        
        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR

    def export_employee_weekly_attendance(self):

        try:

            employee_id = self.request.query_params.get('employee_id')
            week_start = self.request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = self.request.query_params.get('company_id')

            if not all([employee_id, week_start, company_id]):
                return {'error': 'Missing required parameters.'}, status.HTTP_400_BAD_REQUEST
            
            # Parse selected date and calculate previous 6 days
            try:
                end_date = datetime.strptime(week_start, '%Y-%m-%d').date()
                start_date = end_date - timedelta(days=6)
            except ValueError:
                return {'error': 'Invalid date format. Use YYYY-MM-DD.'}, status.HTTP_400_BAD_REQUEST
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error': 'Company not found.'}, status.HTTP_404_NOT_FOUND
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company',
                    'employee_working_location'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return {'error': 'Employee not found.'}, status.HTTP_404_NOT_FOUND

            # Get location from employee's working location
            location = employee.employee_working_location
            if not location:
                return {'error': 'Employee working location not found.'}, status.HTTP_404_NOT_FOUND
            
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__gte=start_date,
                date__lte=end_date
            ).select_related('locked_by').prefetch_related('attendance_regularization_request').order_by('date')

            total_late_minutes = attendance_records.aggregate(
                total_late=Sum('late_minutes'))['total_late'] or 0
            total_late_hours = total_late_minutes / 60  # Convert minutes to hours 

            # Process each day of the week
            daily_records = []
            total_weekly_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            working_days_count = 0

            current_date = start_date

            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = attendance_records.filter(date=current_date).first()
                if attendance_record and attendance_record.status not in ['holiday','on leave','exchanged leave']:
                    working_days_count +=1
                late_hours = (attendance_record.late_minutes / 60 or 0) if attendance_record else 0
                
                # Initialize daily data
                daily_hours = 0
                overtime_hours = 0
                regular_hours = 0

                remarks = ""
                if attendance_record:
                    remarks_parts = []
                    
                    # Check if regularized
                    if attendance_record.is_regularized:
                        try:
                            regularization_request = attendance_record.attendance_regularization_request
                            if regularization_request and regularization_request.reviewed_by:
                                approver_name = regularization_request.reviewed_by.get_full_name() or regularization_request.reviewed_by.username
                                reason = regularization_request.reason or ""
                                remarks_parts.append(f"Regularized By {approver_name} {reason}".strip())
                        except AttendanceRegularizationRequest.DoesNotExist:
                            pass
                    
                    # Check if manually updated
                    if attendance_record.manually_attendance_notes and attendance_record.created_by:
                        approver_name = ""
                        if attendance_record.created_by:
                            approver_name = attendance_record.created_by.employee_profile.employee_full_name() or attendance_record.created_by.username
                        reason = attendance_record.manually_attendance_notes.strip()
                        if approver_name:
                            remarks_parts.append(f"Manually updated by {approver_name}: {reason}")
                        else:
                            remarks_parts.append(f"Manually updated: {reason}")

                    remarks = "; ".join(part.strip() for part in remarks_parts if part.strip()) or "-"
                else:
                    remarks = "-"
                
                if attendance_record and attendance_record.status not in ['holiday','on leave','exchanged leave']:
                    daily_hours = float(attendance_record.workhours) if attendance_record.workhours else 0
                    overtime_hours = float(attendance_record.overtime_hours) if attendance_record.overtime_hours else 0
                    regular_hours = daily_hours
                else:
                    remarks = "-"

                # Add to totals
                total_weekly_hours += daily_hours
                total_regular_hours += regular_hours
                total_overtime_hours += overtime_hours
                
                daily_records.append({
                    'date': current_date.strftime('%Y-%m-%d'),
                    'weekday': current_date.strftime('%A'),
                    'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_in_time else '--:--:--',
                    'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_out_time else '--:--:--',
                    'total_worked_hours': self.format_hours_minutes(daily_hours) if daily_hours else "0 hrs 0 mints",
                    'late_hours':self.format_hours_minutes(late_hours) if late_hours else "0 hrs 0 mints",
                    'status': attendance_record.status if attendance_record else 'no record',
                    'remarks': remarks,
                    'is_holiday': True if attendance_record and attendance_record.status == 'holiday' else False,
                })
                current_date += timedelta(days=1)

            # Calculate summary statistics
            present_days = attendance_records.filter(status='present').count()
            half_days = attendance_records.filter(status='half day').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            holiday_count = attendance_records.filter(status='holiday').count()
            leave_days = attendance_records.filter(status__in=['on leave', 'exchanged leave']).count()
            total_present = present_days + late_days + half_days

            return (company,location,employee,total_present,daily_records,present_days,absent_days,late_days,holiday_count,leave_days,
                    total_weekly_hours,total_overtime_hours,total_late_hours,working_days_count,start_date,end_date,week_start)

        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_weekly_attendance_pdf(self):
        try:

            company,location,employee,total_present,daily_records,present_days,absent_days,late_days,holiday_count,leave_days,total_weekly_hours,total_overtime_hours,total_late_hours,working_days_count,start_date,end_date,week_start = self.export_employee_weekly_attendance()
            buffer = BytesIO()
            doc = SimpleDocTemplate(buffer, pagesize=A4,rightMargin=0.5*inch,leftMargin=0.5*inch,topMargin=0.1*inch,bottomMargin=0.7*inch)
            
            story = []
            styles = getSampleStyleSheet()
            
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading1'],
                fontSize=16,
                spaceAfter=10,
                alignment=1
            )
            subtitle_style = ParagraphStyle(
                'Subtitle',
                parent=styles['Heading2'],
                fontSize=12,
                spaceAfter=10,
                alignment=1
            )
            
            # Header with logos
            if company.logo and os.path.exists(company.logo.path):
                logo = Image(company.logo.path, width=100, height=100)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            # Title text
            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            sub_heading = Paragraph(f"Weekly Attendance Report of {employee.employee_full_name()}({employee.employee_id})", subtitle_style)

            nexora_logo = NumberedCanvas.get_nexora_logo()
            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )

            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),     # Right align third column
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            story.append(header_table)
            story.append(Spacer(1, 5))
            story.append(sub_heading)
            story.append(Spacer(1, 5))
        
            # Employee Information
            employee_data = [
                ['Employee ID:', employee.employee_id],
                ['Name:', employee.employee_full_name()],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Location:', location.name],
                ['Period Date Range:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"]
            ]
            
            employee_table = Table(employee_data, colWidths=[2*inch, 4*inch])
            employee_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            story.append(employee_table)
            story.append(Spacer(1, 10))
            
            # Weekly Summary
            summary_data = [
                ['Working Days:', str(working_days_count)],
                ['Present Days:', str(present_days)],
                ['Absent Days:', str(absent_days)],
                ['Late Days:', str(late_days)],
                ['Holiday:', str(holiday_count)],
                ['Leave Days:', str(leave_days)],
                ['Total Hours:', self.format_hours_minutes(total_weekly_hours)],
                ['Overtime Hours:', self.format_hours_minutes(total_overtime_hours)],
                ['Late Hours:', self.format_hours_minutes(total_late_hours)],
            ]
            
            summary_table = Table(summary_data, colWidths=[2.5*inch, 2.5*inch])
            summary_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ]))

            weekend_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=11,
                spaceAfter=10,
                alignment=1  # Center text inside its cell
            )
            story.append(Paragraph("Weekly Summary", weekend_style))
            story.append(summary_table)
            story.append(Spacer(1, 3))
            
            daily_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=11,
                spaceAfter=10,
                alignment=0,
                wordWrap='CJK'
            )
            text_style = ParagraphStyle(
                'TextStyle',
                parent=styles['Normal'],
                fontSize=6,
                alignment=1,  # Center align
                wordWrap='CJK'
            )
            remarks_style = ParagraphStyle(
                'RemarksStyle',
                parent=styles['Normal'],
                fontSize=6,
                alignment=0,
                wordWrap='CJK'
            )

            # Daily Attendance Details
            story.append(Paragraph("Daily Attendance Details", daily_style))
            daily_headers = [['Date', 'Day', 'Clock In', 'Clock Out', 'Hours', 'Status', 'Total Late Hours', 'Remarks']]
            daily_data = daily_headers + [
                [   Paragraph(record['date'], text_style),
                    Paragraph(record['weekday'], text_style),
                    Paragraph(record['clock_in'], text_style),
                    Paragraph(record['clock_out'], text_style),
                    Paragraph(record['total_worked_hours'], text_style),  # Hours column with CJK
                    Paragraph(record['status'], text_style),
                    Paragraph(record['late_hours'], text_style),  # Late Hours column with CJK
                    Paragraph(record['remarks'], remarks_style)
                ] for record in daily_records
            ]
            
            daily_table = Table(daily_data, colWidths=[0.75*inch, 0.65*inch, 0.65*inch, 0.65*inch, 0.55*inch, 0.7*inch, 0.7*inch, 2*inch], repeatRows=1)
            table_style = [
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (7, 1), (7, -1), 'LEFT'),
            ]

            # Add conditional styling for absent and late records
            for row_idx, record in enumerate(daily_records, start=1):  # start=1 to skip header
                status_type = record['status'].lower()
                bg_color = STATUS_COLORS_PDF.get(status_type, colors.white)
                table_style.extend([
                    ('BACKGROUND', (2, row_idx), (2, row_idx), bg_color),   # Check In
                    ('TEXTCOLOR',  (2, row_idx), (2, row_idx), colors.black),

                    ('BACKGROUND', (3, row_idx), (3, row_idx), bg_color),   # Check Out
                    ('TEXTCOLOR',  (3, row_idx), (3, row_idx), colors.black),

                    ('BACKGROUND', (5, row_idx), (5, row_idx), bg_color),   # Status
                    ('TEXTCOLOR',  (5, row_idx), (5, row_idx), colors.black),
                ])
            
            daily_table.setStyle(TableStyle(table_style))
            story.append(daily_table)

            # self.add_pdf_footer(story)
            doc.build(story, canvasmaker=NumberedCanvas)
            # Log the PDF generation
            self.log_action(
                request=self.request,
                record_id=str(employee.employee_id),
                action='PDF_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'weekly_pdf',
                    'employee_id': employee.employee_id,
                    'company_id': company.pk,
                    'location_id': location.id,
                    'week_start': week_start,
                    'week_end': end_date.strftime('%Y-%m-%d')
                }
            )
            
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="Weekly_Attendance_{employee.employee_id}_{location.name}_{start_date}_{end_date}.pdf"'

            return response, status.HTTP_200_OK

        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_employee_weekly_attendance_excel(self):
        try:

            company,location,employee,total_present,daily_records,present_days,absent_days,late_days,holiday_count,leave_days,total_weekly_hours,total_overtime_hours,total_late_hours,working_days_count,start_date,end_date,week_start = self.export_employee_weekly_attendance()
            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = "Weekly Attendance"
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Company Information Section
            row = 1
            columns_count = 7
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = f"WEEKLY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            
            # Employee Information
            employee_info = [
                ['Employee ID:', employee.employee_id, 'Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Name:', employee.employee_full_name(), 'Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"]
            ]
            
            for info_row in employee_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Weekly Summary
            row += 1
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = "WEEKLY SUMMARY"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            attendance_percentage = (total_present / working_days_count * 100) if working_days_count > 0 else 0
            row += 1
            summary_data = [
                ['Working Days:', str(working_days_count), 'Present Days:', str(present_days)],
                ['Absent Days:', str(absent_days), 'Late Days:', str(late_days)],
                ['Total Hours:', self.format_hours_minutes(total_weekly_hours) if total_weekly_hours else "0 hrs 0 mints", 'Overtime Hours:', self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints"],
                ['Late Hours:', self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints", 'Attendance %:', f"{attendance_percentage:.1f}%"],
                ['Holiday:', holiday_count],
                ['Leave Days:', leave_days],
            ]
            
            for summary_row in summary_data:
                for col, value in enumerate(summary_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Daily Attendance Details
            row += 2
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = "DAILY ATTENDANCE DETAILS"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            
            row += 1
            daily_headers = ['SL No.', 'Date', 'Day', 'Clock In', 'Clock Out', 'Hours', 'Late Hours', 'Status','Remarks']
            
            for col, header in enumerate(daily_headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1

            
            
            # Add daily records
            for index, record in enumerate(daily_records, start=1):
                data = [
                    index,
                    record['date'],
                    record['weekday'],
                    record['clock_in'],
                    record['clock_out'],
                    record['total_worked_hours'],
                    record['late_hours'],
                    record['status'].upper(),
                    record.get('remarks', '-')
                ]
                
                for col, value in enumerate(data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment

                    # Only color the status column
                    if col == 8:
                        status_type = record['status'].lower()
                        color = STATUS_COLORS_EXCEL.get(status_type)
                        if color:
                            cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")

                row += 1
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="Weekly_Attendance_{employee.employee_id}_{start_date}_{end_date}.xlsx"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the Excel generation
            self.log_action(
                request=self.request,
                record_id=str(employee.employee_id),
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_weekly_excel',
                    'employee_id': employee.employee_id,
                    'company_id': company.pk,
                    'week_start': week_start,
                    'week_end': end_date.strftime('%Y-%m-%d')
                }
            )

            return response, status.HTTP_200_OK
        

        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_monthly_attendance(self):
        try:
            employee_id = self.request.query_params.get('employee_id')
            date_str = self.request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = self.request.query_params.get('company_id')
            
            if not all([employee_id, date_str, company_id]):
                return {'error':"All query parameters are required"}, status.HTTP_400_BAD_REQUEST
            # Parse date and extract month
            try:
                if len(date_str) == 7:  # Format YYYY-MM
                    report_date = datetime.strptime(date_str, '%Y-%m').date().replace(day=1)
                else:  # Format YYYY-MM-DD
                    report_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                year = report_date.year
                month_num = report_date.month
            except ValueError:
                return {'error':"Invalid date format. Use YYYY-MM-DD."}, status.HTTP_400_BAD_REQUEST
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error':f"Company with ID {company_id} not found."}, status.HTTP_400_BAD_REQUEST
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company',
                    'employee_working_location'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return {'error':f"Employee with ID {employee_id} not found."}, status.HTTP_400_BAD_REQUEST
            
            # Get location from employee's working location
            location = employee.employee_working_location
            if not location:
                return {'error':f"Employee {employee_id} does not have a working location assigned."}, status.HTTP_400_BAD_REQUEST
            
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            # Get attendance records for the month with related data
            start_date = date(year, month_num, 1)
            if month_num == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, month_num + 1, 1) - timedelta(days=1)
            
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).select_related('locked_by').prefetch_related('attendance_regularization_request').order_by('date')


            total_late_minutes = attendance_records.aggregate(
                total_late=Sum('late_minutes')
            )['total_late'] or 0
            total_late_hours = round(total_late_minutes / 60, 2)
            
            # Process monthly data
            detailed_records = []
            total_worked_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            working_days_count = 0
            holiday_days = []

            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = attendance_records.filter(date=current_date).first()
                late_hours = (attendance_record.late_minutes or 0) / 60 if attendance_record else 0

            
                # Determine if it's a non-working day
                is_holiday =  True if attendance_record and attendance_record.status == 'holiday' else False
                # Count working days
                if not is_holiday:
                    working_days_count += 1
                
                # Track holiday and weekend days
                if attendance_record and attendance_record.status == 'holiday':
                    holiday_days.append({
                        'date': current_date.strftime('%Y-%m-%d'),
                        'name': 'Holiday'
                    })
                # Build remarks
                remarks = ""
                if attendance_record:
                    remarks_parts = []
                    
                    # Check if regularized
                    if attendance_record.is_regularized:
                        try:
                            regularization_request = attendance_record.attendance_regularization_request
                            if regularization_request and regularization_request.reviewed_by:
                                approver_name = regularization_request.reviewed_by.get_full_name() or regularization_request.reviewed_by.username
                                reason = regularization_request.reason or ""
                                remarks_parts.append(f"Regularized By {approver_name} {reason}".strip())
                        except AttendanceRegularizationRequest.DoesNotExist:
                            pass
                    
                    # Check if manually updated
                    if attendance_record.manually_attendance_notes and attendance_record.created_by:
                        approver_name = ""
                        if attendance_record.created_by:
                            approver_name = attendance_record.created_by.employee_profile.employee_full_name() or attendance_record.created_by.username
                        reason = attendance_record.manually_attendance_notes
                        if approver_name:
                            remarks_parts.append(f"Manually updated by {approver_name} {reason}".strip())
                        else:
                            remarks_parts.append(f"Manually updated {reason}".strip())
                    
                    remarks = "; ".join(remarks_parts) if remarks_parts else "-"
                else:
                    remarks = "-"
                if attendance_record:
                    # Calculate worked hours
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    # Add to totals
                    total_worked_hours += worked_hours
                    total_regular_hours += regular_hours
                    total_overtime_hours += overtime_hours
                    
                    record_data = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': current_date.strftime('%a'),
                        'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%I:%M %p') if attendance_record.check_in_time else '--:--',
                        'clock_out': timezone.localtime(attendance_record.check_out_time, pytz.timezone(attendance_settings.time_zone)).strftime('%I:%M %p') if attendance_record.check_out_time else '--:--',
                        'total_worked_hours': self.format_hours_minutes(worked_hours) if worked_hours else "0 hrs 0 mints",
                        'late_hours': self.format_hours_minutes(late_hours) if late_hours else "0 hrs 0 mints",
                        'regular_hours':self.format_hours_minutes(regular_hours) if regular_hours else "0 hrs 0 mints",
                        'overtime_hours':self.format_hours_minutes(overtime_hours) if overtime_hours else "0 hrs 0 mints",
                        'late_minutes':attendance_record.late_minutes,
                        'status': attendance_record.status,
                        'is_holiday': is_holiday,
                        'remarks': remarks,
                        'check_in_location':attendance_record.check_in_location if attendance_record.check_in_location else  '',
                        'check_out_location':attendance_record.check_out_location if attendance_record.check_out_location else '',
                        'notes':attendance_record.notes
                    }
                else:
                    record_data = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': current_date.strftime('%a'),
                        'clock_in': '--:--',
                        'clock_out': '--:--',
                        'total_worked_hours': '0 hrs 0 mints',
                        'late_hours': '0 hrs 0 mints',
                        'regular_hours':'0 hrs 0 mints',
                        'overtime_hours':'0 hrs 0 mints',
                        'late_minutes':'0 mints',
                        'status': 'no record',
                        'is_holiday': is_holiday,
                        'remarks': remarks,
                        'check_in_location':'',
                        'check_out_location':'',
                        'notes':''
                    }
                
                detailed_records.append(record_data)
                current_date += timedelta(days=1)
            total_days = (end_date - start_date).days + 1
            present_days = attendance_records.filter(status='present').count()
            half_days = attendance_records.filter(status='half day').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            leave_days = attendance_records.filter(status='on leave').count()
            holiday_count = attendance_records.filter(status='holiday').count()

            total_present = present_days + late_days + half_days
            attendance_percentage = (total_present / working_days_count * 100) if working_days_count > 0 else 0
            return (detailed_records,employee,company,attendance_percentage,location,start_date,end_date,total_days,
                    working_days_count,present_days,late_days,absent_days,leave_days,holiday_count,
                    total_late_hours,total_worked_hours,total_overtime_hours)
        except Exception as e:
            return {'error':f'Error in exporting employee monthly attendande: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_monthly_attendance_pdf(self):

        try:
            detailed_records,employee,company,attendance_percentage,location,start_date,end_date,total_days,working_days_count,present_days,late_days,absent_days,leave_days,holiday_count,total_late_hours,total_worked_hours,total_overtime_hours = self.export_employee_monthly_attendance()
            # Create PDF with single page layout
            buffer = io.BytesIO()
            doc = SimpleDocTemplate(
                buffer, 
                pagesize=A4,
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.1*inch,
                bottomMargin=0.7*inch
            )
            styles = getSampleStyleSheet()
            story = []

            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading1'],
                fontSize=16,
                spaceAfter=10,
                alignment=1  # Center text inside its cell
            )

            subtitle_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=12,
                spaceAfter=10,
                alignment=1  # Center text inside its cell
            )

            # Prepare logo
            if company.logo and os.path.exists(company.logo.path):
                logo = Image(company.logo.path, width=100, height=100)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            # Title text
            title = Paragraph(f"{company.name.upper()}<br/>",title_style)
            sub_heading = Paragraph(f"Monthly Attendance Report - {employee.employee_full_name()} ({employee.employee_id})", subtitle_style)

            nexora_logo = NumberedCanvas.get_nexora_logo()

            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )

            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),      # Left align first column (company logo)
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),    # Center align middle column (company name)
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),  # center title
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            story.append(header_table)
            story.append(Spacer(1,5))
            story.append(sub_heading)
            story.append(Spacer(1, 5))

            
            # Create a two-column layout for employee info and summary
            left_column_data = [
                ['Employee ID:', employee.employee_id],
                ['Name:', employee.employee_full_name()],
                ['Designation :', employee.employee_designation.title],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Location:', location.name],
                ['Month:', f"{start_date.strftime('%B %Y')}"]
            ]
            
            right_column_data = [
                ['Total Days:', str(total_days)],
                ['Working Days:', str(working_days_count)],
                ['Present Days:', str(present_days)],
                ['Absent Days:', str(absent_days)],
                ['Late Days:', str(late_days)],
                ['Holiday:', str(holiday_count)],
                ['Leave Days:', str(leave_days)],
                ['Total Hours:', self.format_hours_minutes(total_worked_hours)],
                ['Late Hours:',  self.format_hours_minutes(total_late_hours)]
            ]
            
            # Create side-by-side tables
            employee_table = Table(left_column_data, colWidths=[1.2*inch, 2.3*inch])
            employee_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            
            summary_table = Table(right_column_data, colWidths=[1.2*inch, 1*inch])
            summary_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            
            # Combine both tables side by side
            combined_data = [[employee_table, summary_table]]
            combined_table = Table(combined_data, colWidths=[3.5*inch, 2.2*inch])
            combined_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ]))
            
            story.append(combined_table)
            story.append(Spacer(1, 8))
            
            daily_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=11,
                spaceAfter=10,
                alignment=1,
                wordWrap='CJK'
            )
            
            text_style = ParagraphStyle(
                'TextStyle',
                parent=styles['Normal'],
                fontSize=8,
                alignment=1,  # Center align
                wordWrap='CJK'
            )

            # Remarks style for text wrapping
            remarks_style = ParagraphStyle(
                'RemarksStyle',
                parent=styles['Normal'],
                fontSize=6,
                alignment=0,  # Left align
                wordWrap='CJK'
            )

            # Daily Attendance Details - Compact
            story.append(Paragraph("Daily Attendance Details", daily_style))
            
            # Prepare daily data with status-based styling
            daily_headers = [['Date', 'Day', 'Check In', 'Check Out', 'Hours', 'Late Hrs', 'Status', 'Remarks']]
            daily_data = daily_headers.copy()
            
            
            for record in detailed_records:
                date_obj = datetime.strptime(record['date'], "%Y-%m-%d")
                daily_data.append([
                    Paragraph(date_obj.strftime("%Y-%m-%d"), text_style),
                    Paragraph(record['weekday'], text_style), 
                    Paragraph(record['clock_in'], text_style), 
                    Paragraph(record['clock_out'], text_style), 
                    Paragraph(record['total_worked_hours'], text_style), 
                    Paragraph(record['late_hours'], text_style),
                    Paragraph(record['status'].title(), text_style),
                    Paragraph(record['remarks'], remarks_style)
                ])
            
            daily_table = Table(daily_data, colWidths=[0.6*inch, 0.4*inch, 0.5*inch, 0.5*inch, 0.5*inch, 0.5*inch, 0.6*inch, 2*inch],repeatRows=1)
            
            # Create table style with conditional formatting
            table_style = [
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (7, 1), (7, -1), 'LEFT'),  # Left align remarks column data rows only
            ]
            
            # Add conditional styling for absent and late records
            for row_idx, record in enumerate(detailed_records, start=1):  # start=1 to skip header
                status_type = record['status'].lower()
                bg_color = STATUS_COLORS_PDF.get(status_type, colors.white)
                table_style.extend([
                    ('BACKGROUND', (2, row_idx), (2, row_idx), bg_color),   # Check In
                    ('TEXTCOLOR',  (2, row_idx), (2, row_idx), colors.black),

                    ('BACKGROUND', (3, row_idx), (3, row_idx), bg_color),   # Check Out
                    ('TEXTCOLOR',  (3, row_idx), (3, row_idx), colors.black),

                    ('BACKGROUND', (6, row_idx), (6, row_idx), bg_color),   # Status
                    ('TEXTCOLOR',  (5, row_idx), (5, row_idx), colors.black),
                ])
            
            daily_table.setStyle(TableStyle(table_style))
            story.append(daily_table)
            
            # self.add_pdf_footer(story)
            doc.build(story,canvasmaker=NumberedCanvas)
            
            # Log the PDF generation
            self.log_action(
                request=self.request,
                record_id=str(employee.employee_id),
                action='PDF_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'monthly_pdf_single_page',
                    'employee_id': str(employee.employee_id),
                    'company_id': company.id,
                    'location_id': location.id
                }
            )
            
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="Monthly_Attendance_{employee.employee_id}_{location.name}_{start_date.strftime("%Y_%B")}.pdf"'
            
            return response,status.HTTP_200_OK
        
        except Exception as e:
            return {'error':f'Error exporting employee monthly attendance pdf: {str(e)}'},status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_monthly_attendance_excel(self):
        try:
            detailed_records,employee,company,attendance_percentage,location,start_date,end_date,total_days,working_days_count,present_days,late_days,absent_days,leave_days,holiday_count,total_late_hours,total_worked_hours,total_overtime_hours = self.export_employee_monthly_attendance()
            wb = Workbook()
            ws = wb.active
            ws.title = f"Attendance Report - {employee.employee_first_name}"
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Employee Information Section
            row = 1
            ws.merge_cells(f'A{row}:M{row}')  # Extended for new columns
            cell = ws[f'A{row}']
            cell.value = f"MONTHLY ATTENDANCE REPORT OF {employee.employee_id} - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Employee details
            employee_info = [
                ['Employee ID:', employee.employee_id, 'Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Employee Name:', employee.employee_full_name(), 'Location:', location.name],
                ['Designation:', employee.employee_designation.title if employee.employee_designation else 'N/A', 'Month:', f"{start_date.strftime('%B %Y')}"],
                ['', '', 'Report Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"]
            ]
            
            for info_row in employee_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Summary Section
            row += 1
            ws.merge_cells(f'A{row}:M{row}')
            cell = ws[f'A{row}']
            cell.value = "MONTHLY SUMMARY"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            
            row += 1
            summary_data = [
                ['Total Days:', (end_date - start_date).days + 1, 'Working Days:', working_days_count],
                ['Present Days:', present_days, 'Absent Days:', absent_days],
                ['Late Days:', late_days],
                ['Leave Days:', leave_days, 'Attendance %:', f"{attendance_percentage:.1f}%"],
                ['Holidays:', holiday_count],
                ['Total Hours:', self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints", 'Overtime Hours:', self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints"],
                ['Total Late Minutes:', (total_late_hours * 60), 'Total Late Hours:', f"{total_late_hours:.2f}"],
            ]
            
            for summary_row in summary_data:
                for col, value in enumerate(summary_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Daily Attendance Table
            row += 2
            headers = ['SL no.','Date', 'Day', 'Check In', 'Check Out', 'Work Hours', 'Regular Hours', 'Overtime', 'Late Mins', 'Late Hours', 'Status', 'In Location', 'Out Location', 'Notes','Remarks']
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # Add daily records
            for index, record in enumerate(detailed_records, start=1):
                data = [
                    index,
                    record['date'],
                    record['weekday'],
                    record['clock_in'],
                    record['clock_out'],
                    record['total_worked_hours'],
                    record['regular_hours'],
                    record['overtime_hours'],
                    record['late_minutes'],
                    record['late_hours'],
                    record['status'],
                    record['check_in_location'],
                    record['check_out_location'],
                    record['notes'],
                    record.get('remarks', '-')
                ]
                
                for col, value in enumerate(data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment

                    # Only color the status column
                    if col == 11:
                        status_type = record['status'].lower()
                        color = STATUS_COLORS_EXCEL.get(status_type)
                        if color:
                            cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
                
                row += 1
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{employee.employee_id}_{location.name}_{start_date.strftime("%Y_%B")}_Monthly_Attendance_Report.xlsx"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.log_action(
                record_id=str(employee.employee_id),
                request=self.request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_monthly_excel',
                    'employee_id': str(employee.employee_id),
                    'company_id': str(company.id),
                    'location_id': location.id,
                    'file_name': f"Attendance_Report_{employee.employee_id}_{location.name}_{start_date.strftime('%Y_%m')}.xlsx"
                }
            )
            
            return response,status.HTTP_200_OK
        
        except Exception as e:
            return {'error':f'Error exporting employee monthly attendance excel: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    
    def format_hours_minutes(self, decimal_hours):

        if isinstance(decimal_hours, str) and any(x in decimal_hours for x in ["hr", "hrs", "min", "mints"]):
            return decimal_hours

        if not decimal_hours or decimal_hours == 0:
            return "0 hr 0 mint"
        
        hours = int(decimal_hours)
        minutes = int((decimal_hours - hours) * 60)
        
        # Handle singular/plural
        hour_text = "hr" if hours == 1 else "hrs"
        minute_text = "min" if minutes == 1 else "mints"
        
        if hours == 0:
            return f"{minutes} {minute_text}"
        elif minutes == 0:
            return f"{hours} {hour_text}"
        else:
            return f"{hours} {hour_text} {minutes} {minute_text}"
    