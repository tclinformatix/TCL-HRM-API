from rest_framework import status
from datetime import datetime, timedelta,date
from business_company.models import (Company,CompanyLocation,CompanyDepartment)
from employee.models import EmployeeBasicInformation
from ...models import AttendanceSettings,AttendanceRecord,AttendanceRegularizationRequest
from service_leave_management.models import LeaveRequest
from django.db.models import Sum,Q
import pytz,os,io
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4,landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image,KeepTogether
from reportlab.lib.enums import TA_CENTER
from io import BytesIO
from system_manager.utils.numbered_canvas import NumberedCanvas
from service_leave_management.audit_utils import AuditLogMixin
from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.properties import PageSetupProperties
from django.utils import timezone
from django.utils.timezone import localtime
from system_manager.utils.private_user_data import PrivateUserData
from attendance.report_context import ReportContext
from attendance.metrics import attendance_rate, rate_or_zero
from utils.storage_helpers import field_file_exists, read_field_file

STATUS_COLORS_PDF = {
    'present':        colors.Color(198/255, 239/255, 206/255),   # Light green
    'absent':         colors.Color(240/255, 129/255, 129/255),   # Light red
    'no record':      colors.Color(240/255, 129/255, 129/255),   # Same as absent
    'late':           colors.Color(245/255, 241/255, 78/255),    # Yellow
    'half_day':       colors.Color(255/255, 229/255, 153/255),   # Soft orange
    'on_leave':       colors.Color(149/255, 179/255, 215/255),   # Blue tone
    'exchanged_leave':colors.Color(180/255, 167/255, 214/255),   # Purple tone
    'holiday':        colors.Color(191/255, 191/255, 191/255),   # Grey
}

STATUS_COLORS_EXCEL = {
    'present':         "C6EFCE",  # Light green
    'absent':          "F08181",  # Light red
    'no record':       "F08181",  # Same as absent
    'late':            "F5F14E",  # Yellow
    'half_day':        "FFE599",  # Soft orange
    'on_leave':        "95B3D7",  # Blue
    'exchanged_leave': "B4A7D6",  # Purple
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
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error': 'Company not found.'}, status.HTTP_404_NOT_FOUND
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id, employee_company=company)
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

            return {
                'company':company,
                'employee':employee,
                'attendance_record':attendance_record,
                'worked_hours':worked_hours,
                'overtime_hours':overtime_hours,
                'total_late_hours':total_late_hours,
                'target_date':target_date,
                'report_date':report_date,
                'attendance_settings':attendance_settings
            }
        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_daily_attendance_excel(self):
        try:

            result = self.export_employee_daily_attendance()
            if isinstance(result, tuple):
                return result
            company = result['company']
            employee = result['employee']
            attendance_record = result['attendance_record']
            worked_hours = result['worked_hours']
            overtime_hours = result['overtime_hours']
            total_late_hours = result['total_late_hours']
            target_date = result['target_date']
            report_date = result['report_date']
            attendance_settings = result['attendance_settings']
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
                ['Status:', self.build_status_cell_text(self.get_pending_markers(employee, target_date), attendance_record.status if attendance_record else 'no record')]
            ]

            for attendance_row in attendance_data:
                for col, value in enumerate(attendance_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                    elif isinstance(value, str) and '\n' in value:
                        cell.alignment = Alignment(wrap_text=True, vertical='center')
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

            #Remarks
            if attendance_record and attendance_record.manually_attendance_notes:
                row += 1
                ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
                cell = ws[f'A{row}']
                cell.value = "REMARKS"
                cell.font = Font(bold=True, size=14)
                cell.alignment = center_alignment
                
                row += 1
                ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
                cell = ws[f'A{row}']
                cell.value = attendance_record.manually_attendance_notes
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
            result = self.export_employee_daily_attendance()
            if isinstance(result, tuple):
                return result
            company = result['company']
            employee = result['employee']
            attendance_record = result['attendance_record']
            worked_hours = result['worked_hours']
            overtime_hours = result['overtime_hours']
            total_late_hours = result['total_late_hours']
            target_date = result['target_date']
            report_date = result['report_date']
            attendance_settings = result['attendance_settings']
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
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=90, height=90)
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
                ['Status:', Paragraph(self.build_status_paragraph_text(self.get_pending_markers(employee, target_date), attendance_record.status if attendance_record else 'no record'), styles['Normal'])]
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

            # Remarks
            if attendance_record and attendance_record.manually_attendance_notes:
                story.append(Spacer(1, 20))
                story.append(Paragraph("Remarks", styles['Heading2']))
                story.append(Paragraph(attendance_record.manually_attendance_notes, styles['Normal']))
            # self.add_pdf_footer(story)
            doc.build(story,canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))    
            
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
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error': 'Company not found.'}, status.HTTP_404_NOT_FOUND
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company',
                    'employee_working_location'
                ).get(employee_id=employee_id, employee_company=company)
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
            # One prefetch for the whole range: the loop below looked the record up
            # with `attendance_records.filter(date=...)`, and `attendance_records` is a
            # lazy queryset, so that re-issued a SELECT for every day. The pending-leave
            # and pending-regularization markers were two more queries per day.
            ctx = ReportContext(company, [employee], start_date, end_date)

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
                attendance_record = ctx.record_for(employee, current_date)
                if attendance_record and attendance_record.status not in ['holiday']:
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
                            # Prefetched; the latest approved request is the one that regularized it.
                            regularization_request = max(
                                (r for r in attendance_record.attendance_regularization_request.all()
                                 if r.status == 'approved'),
                                key=lambda r: r.created_at, default=None,
                            )
                            if regularization_request and regularization_request.reviewed_by:
                                approver_name = regularization_request.reviewed_by.username
                                reason = regularization_request.reason or ""
                                remarks_parts.append(f"Regularized By {approver_name} {reason}".strip())
                        except AttendanceRegularizationRequest.DoesNotExist:
                            pass
                    
                    # Check if manually updated
                    if attendance_record.manually_attendance_notes and attendance_record.created_by:
                        approver_name = ""
                        if attendance_record.created_by:
                            _profile = getattr(attendance_record.created_by, 'employee_profile', None)
                            approver_name = (_profile.employee_full_name() if _profile else None) or attendance_record.created_by.username
                        reason = attendance_record.manually_attendance_notes.strip()
                        if approver_name:
                            remarks_parts.append(f"Manually updated by {approver_name}: {reason}")
                        else:
                            remarks_parts.append(f"Manually updated: {reason}")

                    remarks = "; ".join(part.strip() for part in remarks_parts if part.strip()) or "-"
                else:
                    remarks = "-"
                
                if attendance_record and attendance_record.status not in ['holiday']:
                    daily_hours = float(attendance_record.workhours) if attendance_record.workhours else 0
                    overtime_hours = float(attendance_record.overtime_hours) if attendance_record.overtime_hours else 0
                    # `workhours` is the WHOLE span less the break, overtime
                    # included -- `attendance_calculator.compute_hours` derives
                    # overtime as the part of that span past the shift end. So
                    # regular hours are what is left when overtime comes off,
                    # exactly as the monthly export below already computes them
                    # and as `report_context` computes `total_regular_hours`.
                    # Assigning the full day here printed a week whose Regular
                    # and Overtime columns each contained the overtime, and
                    # whose two totals summed to more hours than were worked.
                    regular_hours = max(0, daily_hours - overtime_hours)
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
                    'pending_markers': ctx.pending_markers(employee, current_date),
                    'remarks': remarks,
                    'is_holiday': True if attendance_record and attendance_record.status == 'holiday' else False,
                })
                current_date += timedelta(days=1)

            # Calculate summary statistics
            present_days = attendance_records.filter(status='present').count()
            half_days = attendance_records.filter(status='half_day').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            holiday_count = attendance_records.filter(status='holiday').count()
            leave_days = attendance_records.filter(status__in=['on_leave', 'exchanged_leave']).count()
            total_present = present_days + late_days + half_days + leave_days

            return {
                'company':company,
                'location':location,
                'employee':employee,
                'total_present':total_present,
                'daily_records':daily_records,
                'present_days':present_days,
                'absent_days':absent_days,
                'late_days':late_days,
                'half_days':half_days,
                'holiday_count':holiday_count,
                'leave_days':leave_days,
                'total_weekly_hours':total_weekly_hours,
                'total_overtime_hours':total_overtime_hours,
                'total_late_hours':total_late_hours,
                'working_days_count':working_days_count,
                'start_date':start_date,
                'end_date':end_date,
                'week_start':week_start
            }

        except Exception as e:
            return {'error': str(e)}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_weekly_attendance_pdf(self):
        try:
            result = self.export_employee_weekly_attendance()
            if isinstance(result, tuple):
                return result
            company = result['company']
            location = result['location']
            employee = result['employee']
            total_present = result['total_present']
            daily_records = result['daily_records']
            present_days = result['present_days']
            absent_days = result['absent_days']
            late_days = result['late_days']
            half_days = result['half_days']
            holiday_count = result['holiday_count']
            leave_days = result['leave_days']
            total_weekly_hours = result['total_weekly_hours']
            total_overtime_hours = result['total_overtime_hours']
            total_late_hours = result['total_late_hours']
            working_days_count = result['working_days_count']
            start_date = result['start_date']
            end_date = result['end_date']
            week_start = result['week_start']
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
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=100, height=100)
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
                    Paragraph(self.build_status_paragraph_text(record['pending_markers'], record['status']), text_style),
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
            doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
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
            result = self.export_employee_weekly_attendance()
            if isinstance(result, tuple):
                return result
            company = result['company']
            location = result['location']
            employee = result['employee']
            total_present = result['total_present']
            daily_records = result['daily_records']
            present_days = result['present_days']
            absent_days = result['absent_days']
            late_days = result['late_days']
            half_days = result['half_days']
            holiday_count = result['holiday_count']
            leave_days = result['leave_days']
            total_weekly_hours = result['total_weekly_hours']
            total_overtime_hours = result['total_overtime_hours']
            total_late_hours = result['total_late_hours']
            working_days_count = result['working_days_count']
            start_date = result['start_date']
            end_date = result['end_date']
            week_start = result['week_start']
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
            attendance_percentage = rate_or_zero(attendance_rate(
                present=present_days, late=late_days, half_day=half_days,
                on_leave=leave_days, exchanged_leave=0,
                working_days=working_days_count,
            ))
            row += 1
            summary_data = [
                ['Working Days:', str(working_days_count), 'Present Days:', str(present_days)],
                ['Absent Days:', str(absent_days), 'Late Days:', str(late_days)],
                ['Total Hours:', self.format_hours_minutes(total_weekly_hours) if total_weekly_hours else "0 hrs 0 mints", 'Overtime Hours:', self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints"],
                ['Late Hours:', self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints", 'Attendance ((P + L + Half + Leave)/ Working Days) %:', f"{attendance_percentage:.1f}%"],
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
                    self.build_status_cell_text(record['pending_markers'], record['status'].upper()),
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
                        if record['pending_markers']:
                            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)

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
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error':f"Company with ID {company_id} not found."}, status.HTTP_400_BAD_REQUEST
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company',
                    'employee_working_location'
                ).get(employee_id=employee_id, employee_company=company)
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
            # One prefetch for the whole range: the loop below looked the record up
            # with `attendance_records.filter(date=...)`, and `attendance_records` is a
            # lazy queryset, so that re-issued a SELECT for every day. The pending-leave
            # and pending-regularization markers were two more queries per day.
            ctx = ReportContext(company, [employee], start_date, end_date)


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
                attendance_record = ctx.record_for(employee, current_date)
                late_hours = (attendance_record.late_minutes or 0) / 60 if attendance_record else 0

            
                # Determine if it's a non-working day
                is_holiday =  True if attendance_record and attendance_record.status == 'holiday' else False
                # Count working days
                if attendance_record and attendance_record.status not in ['holiday']:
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
                            # Prefetched; the latest approved request is the one that regularized it.
                            regularization_request = max(
                                (r for r in attendance_record.attendance_regularization_request.all()
                                 if r.status == 'approved'),
                                key=lambda r: r.created_at, default=None,
                            )
                            if regularization_request and regularization_request.reviewed_by:
                                approver_name = regularization_request.reviewed_by.username
                                reason = regularization_request.reason or ""
                                remarks_parts.append(f"Regularized By {approver_name} {reason}".strip())
                        except AttendanceRegularizationRequest.DoesNotExist:
                            pass
                    
                    # Check if manually updated
                    if attendance_record.manually_attendance_notes and attendance_record.created_by:
                        approver_name = ""
                        if attendance_record.created_by:
                            _profile = getattr(attendance_record.created_by, 'employee_profile', None)
                            approver_name = (_profile.employee_full_name() if _profile else None) or attendance_record.created_by.username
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
                        'pending_markers': ctx.pending_markers(employee, current_date),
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
                        'pending_markers': ctx.pending_markers(employee, current_date),
                        'is_holiday': is_holiday,
                        'remarks': remarks,
                        'check_in_location':'',
                        'check_out_location':'',
                        'notes':''
                    }
                
                detailed_records.append(record_data)
                current_date += timedelta(days=1)
            print("herer1")
            total_days = (end_date - start_date).days + 1
            present_days = attendance_records.filter(status='present').count()
            half_days = attendance_records.filter(status='half_day').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            leave_days = attendance_records.filter(status__in=['on_leave','exchanged_leave']).count()
            holiday_count = attendance_records.filter(status='holiday').count()

            total_present = present_days + late_days + half_days + leave_days
            attendance_percentage = rate_or_zero(attendance_rate(
                present=present_days, late=late_days, half_day=half_days,
                on_leave=leave_days, exchanged_leave=0,
                working_days=working_days_count,
            ))
            
            return {
                'detailed_records':detailed_records,
                'employee':employee,
                'company':company,
                'attendance_percentage':attendance_percentage,
                'location':location,
                'start_date':start_date,
                'end_date':end_date,
                'total_days':total_days,
                'working_days_count':working_days_count,
                'present_days':present_days,
                'late_days':late_days,
                'absent_days':absent_days,
                'leave_days':leave_days,
                'holiday_count':holiday_count,
                'total_late_hours':total_late_hours,
                'total_worked_hours':total_worked_hours,
                'total_overtime_hours':total_overtime_hours
            }
        except Exception as e:
            return {'error':f'Error in exporting employee monthly attendande: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_monthly_attendance_pdf(self):

        try:
            result = self.export_employee_monthly_attendance()
            if isinstance(result, tuple):
                return result
            detailed_records = result['detailed_records']
            employee = result['employee']
            company = result['company']
            attendance_percentage = result['attendance_percentage']
            location = result['location']
            start_date = result['start_date']
            end_date = result['end_date']
            total_days = result['total_days']
            working_days_count = result['working_days_count']
            present_days = result['present_days']
            late_days = result['late_days']
            absent_days = result['absent_days']
            leave_days = result['leave_days']
            holiday_count = result['holiday_count']
            total_late_hours = result['total_late_hours']
            total_worked_hours = result['total_worked_hours']
            total_overtime_hours = result['total_overtime_hours']
            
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
                spaceAfter=5,
                alignment=1
            )

            subtitle_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=12,
                spaceAfter=5,
                alignment=1
            )

            # Prepare logo
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=100, height=80)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            # Title text
            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            sub_heading = Paragraph(f"Monthly Attendance Report - {employee.employee_full_name()} ({employee.employee_id})", subtitle_style)
    
            nexora_logo = NumberedCanvas.get_nexora_logo()
            
            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )

            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            story.append(header_table)
            story.append(Spacer(1, 2))
            story.append(sub_heading)
            story.append(Spacer(1, 2))

            left_column_data = [
                ['Employee ID:', employee.employee_id],
                ['Name:', employee.employee_full_name()],
                ['Designation:', employee.employee_designation.title],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Location:', location.name],
                ['Month:', f"{start_date.strftime('%B %Y')}"]
            ]
            employee_table = Table(left_column_data, colWidths=[1.2*inch, 2.5*inch])
            employee_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            employee_table.hAlign = 'CENTER' 
            story.append(employee_table)
            story.append(Spacer(1, 2))

            daily_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=11,
                spaceAfter=8,
                alignment=1,
                wordWrap='CJK'
            )

            text_style = ParagraphStyle(
                'TextStyle',
                parent=styles['Normal'],
                fontSize=6,
                alignment=1,
                wordWrap='CJK'
            )

            # Daily Attendance Details
            story.append(Paragraph("Daily Attendance Details", daily_style))

            # Define column widths (without Remarks) - total width matches page
            col_widths = [0.9*inch, 0.7*inch, 0.9*inch, 0.9*inch, 0.9*inch, 0.9*inch, 1.0*inch]
            total_table_width = sum(col_widths)

            # Prepare daily data (without Remarks column)
            daily_headers = [['Date', 'Day', 'Check In', 'Check Out', 'Hours', 'Late Hrs', 'Status']]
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
                    Paragraph(self.build_status_paragraph_text(record['pending_markers'], record['status'].title()), text_style),
                ])

            daily_table = Table(daily_data, colWidths=col_widths, repeatRows=1)

            # Create table style with conditional formatting
            table_style = [
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]

            # Add conditional styling for status
            for row_idx, record in enumerate(detailed_records, start=1):
                status_type = record['status'].lower()
                bg_color = STATUS_COLORS_PDF.get(status_type, colors.white)
                table_style.extend([
                    ('BACKGROUND', (2, row_idx), (2, row_idx), bg_color),
                    ('TEXTCOLOR', (2, row_idx), (2, row_idx), colors.black),
                    ('BACKGROUND', (3, row_idx), (3, row_idx), bg_color),
                    ('TEXTCOLOR', (3, row_idx), (3, row_idx), colors.black),
                    ('BACKGROUND', (6, row_idx), (6, row_idx), bg_color),
                    ('TEXTCOLOR', (6, row_idx), (6, row_idx), colors.black),
                ])

            daily_table.setStyle(TableStyle(table_style))
            story.append(daily_table)
            story.append(Spacer(1, 10))

            summary_header_style = ParagraphStyle(
                'SummaryHeader',
                parent=styles['Normal'],
                fontSize=7,
                alignment=1,
                wordWrap='CJK',
                textColor=colors.white,
                fontName='Helvetica-Bold'
            )

            summary_value_style = ParagraphStyle(
                'SummaryValue',
                parent=styles['Normal'],
                fontSize=6,
                alignment=1,
                wordWrap='CJK'
            )

            # Summary Section at Bottom - same width as main table
            summary_style = ParagraphStyle(
                'SummaryTitle',
                parent=styles['Heading2'],
                fontSize=11,
                spaceAfter=5,
                alignment=1,
            )
            story.append(Paragraph("Attendance Summary", summary_style))

            summary_headers = [
                Paragraph('Total<br/>Days', summary_header_style),
                Paragraph('Working<br/>Days', summary_header_style),
                Paragraph('Present', summary_header_style),
                Paragraph('Absent', summary_header_style),
                Paragraph('Late', summary_header_style),
                Paragraph('Holidays', summary_header_style),
                Paragraph('Leave', summary_header_style),
                Paragraph('Total<br/>Hours', summary_header_style),
                Paragraph('Late<br/>Hours', summary_header_style)
            ]
            summary_values = [
                Paragraph(str(total_days), summary_value_style),
                Paragraph(str(working_days_count), summary_value_style),
                Paragraph(str(present_days), summary_value_style),
                Paragraph(str(absent_days), summary_value_style),
                Paragraph(str(late_days), summary_value_style),
                Paragraph(str(holiday_count), summary_value_style),
                Paragraph(str(leave_days), summary_value_style),
                Paragraph(self.format_hours_minutes(total_worked_hours), summary_value_style),
                Paragraph(self.format_hours_minutes(total_late_hours), summary_value_style)
            ]

            # Calculate column widths for summary to match main table width
            num_summary_cols = len(summary_headers)
            summary_col_width = total_table_width / num_summary_cols

            summary_data = [summary_headers, summary_values]
            summary_table = Table(summary_data, colWidths=[summary_col_width] * num_summary_cols)
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]))

            story.append(summary_table)

            doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))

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
            
            return response, status.HTTP_200_OK

        except Exception as e:
            return {'error': f'Error exporting employee monthly attendance pdf: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_monthly_attendance_excel(self):
        try:
            result = self.export_employee_monthly_attendance()
            if isinstance(result, tuple):
                return result
            detailed_records = result['detailed_records']
            employee = result['employee']
            company = result['company']
            attendance_percentage = result['attendance_percentage']
            location = result['location']
            start_date = result['start_date']
            end_date = result['end_date']
            total_days = result['total_days']
            working_days_count = result['working_days_count']
            present_days = result['present_days']
            late_days = result['late_days']
            absent_days = result['absent_days']
            leave_days = result['leave_days']
            holiday_count = result['holiday_count']
            total_late_hours = result['total_late_hours']
            total_worked_hours = result['total_worked_hours']
            total_overtime_hours = result['total_overtime_hours']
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
                ['Leave Days:', leave_days, 'Attendance ((P + L + Half + Leave)/ Working Days) %:', f"{attendance_percentage:.1f}%"],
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
                    self.build_status_cell_text(record['pending_markers'], record['status']),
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
                        if record['pending_markers']:
                            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                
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
    
    def export_company_daily_attendance(self):
        try:
            # Get parameters
            date_str = self.request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')  # Optional
            department_id = self.request.query_params.get('department_id')  # Optional
            status_filter = self.request.query_params.get('status')  # Optional
            
            # Validate required parameters
            if not all([date_str, company_id]):
                return {'error':"date and company_id are required."}, status.HTTP_400_BAD_REQUEST

            # Validate status filter if provided
            valid_statuses = ['present', 'absent', 'late', 'half_day', 'on_leave', 'exchanged_leave']
            if status_filter and status_filter not in valid_statuses:
                return {'error':f"Invalid status. Valid options: {', '.join(valid_statuses)}"}, status.HTTP_400_BAD_REQUEST
            
            # Parse date
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return {'error':"Invalid date format. Use YYYY-MM-DD."}, status.HTTP_400_BAD_REQUEST
            
            # Verify company exists
            try:
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'error':f"Company with ID {company_id} not found."}, status.HTTP_400_BAD_REQUEST
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return {'error':f"Location with ID {location_id} not found for this company."}, status.HTTP_400_BAD_REQUEST
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return {'error':f"Department with ID {department_id} not found for this company."}, status.HTTP_400_BAD_REQUEST
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return {'error':"Attendance settings not found for this company."}, status.HTTP_400_BAD_REQUEST
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status__in = ['Active','On Leave','Resigned','Terminated','Retired']
            ).select_related('employee_department','employee_designation','employee_working_location')
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            locations = PrivateUserData._get_user_company_and_location(self.request)[1]
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)

            if status_filter:
                employees_with_status = AttendanceRecord.objects.filter(
                    date=target_date,
                    status=status_filter,
                    employee__in=employee_queryset
                ).values_list('employee', flat=True)
                
                employee_queryset = employee_queryset.filter(pk__in=employees_with_status)
            
            # Order by employee_id
            employee_queryset = employee_queryset.order_by('employee_id')

            if not employee_queryset.exists():
                return {'error':"No active employees found with the specified company/location/department criteria."}, status.HTTP_400_BAD_REQUEST
            
            filtered_employees = self.filter_employee_for_daily(target_date,employee_queryset)
            if status_filter:
                attendance_records = AttendanceRecord.objects.filter(
                    employee__in=filtered_employees,
                    date=target_date,
                    status=status_filter
                ).select_related('employee','employee__employee_department','employee__employee_working_location','employee__employee_designation')
            else:
                attendance_records = AttendanceRecord.objects.filter(
                    employee__in=filtered_employees,
                    date=target_date
                ).select_related('employee','employee__employee_department','employee__employee_working_location','employee__employee_designation')
            
            total_late_minutes = attendance_records.aggregate(
                total_late=Sum('late_minutes')
            )['total_late'] or 0

            total_late_hours = total_late_minutes / 60 
            late_days_count = attendance_records.filter(late_minutes__gt=0).count()

            return {
                'attendance_settings':attendance_settings,
                'company':company,
                'target_date':target_date,
                'location':location,
                'department':department,
                'status_filter':status_filter,
                'filtered_employees':filtered_employees,
                'employee_queryset':employee_queryset,
                'total_late_hours':total_late_hours,
                'late_days_count':late_days_count,
                'attendance_records':attendance_records
            }


        except Exception as e:
            return {'error':f'Error exporting company daily attendance: {str(e)}'},status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_company_daily_attendance_excel(self):
        try:
            result = self.export_company_daily_attendance()
            attendance_settings = result['attendance_settings']
            company = result['company']
            target_date = result['target_date']
            location = result['location']
            department = result['department']
            status_filter = result['status_filter']
            filtered_employees = result['filtered_employees']
            employee_queryset = result['employee_queryset']
            total_late_hours = result['total_late_hours']
            late_days_count = result['late_days_count']
            attendance_records = result['attendance_records']

            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = "Daily Attendance Report"
            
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
            columns_count = 13 
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = f"DAILY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Report details (removed Holiday info from here as it's now per-employee)
            report_info = [
                ['Company:', company.name, 'Date:', target_date.strftime('%Y-%m-%d (%A)')],
                ['Location:', location.name if location else 'All Locations'],
                ['Department:', department.name if department else 'All Departments', 'Status Filter:', status_filter.upper() if status_filter else 'All Statuses'],
                ['Total Employees:', len(attendance_records), 'Filtered Results:', len(filtered_employees) if status_filter else 'N/A'],
                ['Total Late Hours:', self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints", 'Late Days Count:', late_days_count]
            ]
            
            for info_row in report_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1

            row += 2
            # Headers (removed Regular Hours and Remarks)
            headers = [
                'SL no.', 'Employee ID', 'Employee Name', 'Department', 'Designation', 'Location',
                'Check In', 'Check Out', 'Work Hours', 'Overtime', 'Late Hours', 'Status', 'Remarks'
            ]
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # Process each employee
            total_employees = 0
            present_count = 0
            absent_count = 0
            late_count = 0
            half_day_count = 0
            on_leave_count = 0
            exchanged_leave_count = 0
            no_record_count = 0
            holiday_count = 0
            total_late_hours_sum = 0.0
            
            # Two queries for the whole sheet, instead of two per employee row.
            pending_marker_map = self.prefetch_pending_markers(attendance_records)

            for index, record in enumerate(attendance_records, start=1):
                total_employees += 1

                if not record:
                    continue
                
                # Initialize data
                employee_data = [
                    index,
                    record.employee.employee_id,
                    record.employee.employee_full_name(),
                    record.employee.employee_department.name if record.employee.employee_department else '-',
                    record.employee.employee_designation.title if record.employee.employee_designation else '-',
                    record.employee.employee_working_location.name if record.employee.employee_working_location else '-',
                ]
                
                # Get status info (using employee-specific holiday status)
                status_display, status_color = record.status, STATUS_COLORS_EXCEL.get(record.status, 'FFFFFF')
                pending_markers = pending_marker_map.get((record.employee_id, record.date), '')
                
                # Calculate late hours for this employee
                employee_late_hours = 0.0
                if record and record.late_minutes:
                    employee_late_hours = record.late_minutes / 60
                    total_late_hours_sum += employee_late_hours
                
                if record:
                    # Count attendance status
                    if record.status == 'present':
                        present_count += 1
                    elif record.status == 'exchanged_leave':
                        exchanged_leave_count += 1
                    elif record.status == 'absent':
                        absent_count += 1
                    elif record.status == 'late':
                        late_count += 1
                    elif record.status == 'half_day':
                        half_day_count += 1
                    elif record.status == 'on_leave':
                        on_leave_count += 1
                    else:
                        holiday_count +=1

                    # Add attendance data (removed regular hours and remarks)
                    employee_data.extend([
                        record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if record.check_in_time else '--:--:--',
                        record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if record.check_out_time else '--:--:--',
                        self.format_hours_minutes(record.workhours) if record.workhours else "0 hrs 0 mints",
                        self.format_hours_minutes(record.overtime_hours) if record.overtime_hours else "0 hrs 0 mints",
                        self.format_hours_minutes(employee_late_hours) if employee_late_hours else "0 hrs 0 mints",
                        self.build_status_cell_text(pending_markers, status_display),  # Status
                        record.manually_attendance_notes if record.manually_attendance_notes else '-'
                    ])
                else:
                    # No attendance record - count appropriately
                    no_record_count += 1
                    
                    # Add all required columns (removed regular hours and remarks)
                    employee_data.extend([
                        '--:--:--',      # Check In
                        '--:--:--',      # Check Out
                        '0 hrs 0 mints',          # Work Hours
                        '0 hrs 0 mints',          # Overtime
                        '0 hrs 0 mints',          # Late Hours
                        'no record',   # Status
                        '-' 
                    ])
                
                # Add employee data to sheet with row coloring for absent/late
                for col, value in enumerate(employee_data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    if col == 12 or col == 8 or col == 7:
                        cell.fill = PatternFill(start_color=STATUS_COLORS_EXCEL[record.status], end_color=STATUS_COLORS_EXCEL[record.status], fill_type="solid")
                        if col == 12 and pending_markers:
                            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                
                row += 1
            
            # Add summary row
            row += 1
            summary_data = [
                '', 'SUMMARY', 
                f"Total: {total_employees}", 
                f"Present: {present_count}", 
                f"Absent: {absent_count}", 
                f"Late: {late_count}", 
                f"Half Day: {half_day_count}", 
                f"On Leave: {on_leave_count}", 
                f"Exchanged: {exchanged_leave_count}",
                f"Holiday: {holiday_count}",
                f"No Record: {no_record_count}"
            ]
            
            for col, value in enumerate(summary_data, 1):
                if col <= len(summary_data):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.font = Font(bold=True)
                    cell.border = border
                    cell.alignment = center_alignment
                    cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
            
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
            
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            if status_filter:
                filename_parts.append(status_filter.replace(' ', '_'))
            filename_parts.append(target_date.strftime('%Y_%m_%d'))
            
            filename = f"Daily_Attendance_{'_'.join(filename_parts)}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.log_action(
                record_id= company.id,
                request=self.request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_daily_excel',
                    'company_id': company.id if company else '',
                    'location_id': location.id if location else '',
                    'department_id':department.id if department else '',
                    'status_filter': status_filter,
                    'total_employees_in_company': len(employee_queryset),
                    'filtered_employees': total_employees,
                    'present': present_count,
                    'absent': absent_count,
                    'late': late_count,
                    'half_day': half_day_count,
                    'on_leave': on_leave_count,
                    'exchanged_leave': exchanged_leave_count,
                    'holiday': holiday_count,
                    'no_record': no_record_count,
                    'total_late_hours': total_late_hours_sum,
                    'late_days_count': late_days_count,
                    'file_name': filename
                }
            )
            
            return response,status.HTTP_200_OK
        except Exception as e:
            return {'error':f'Error exporting company daily attendance excel: {str(e)}'},status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_company_daily_attendance_pdf(self):
        try:
            result = self.export_company_daily_attendance()
            attendance_settings = result['attendance_settings']
            company = result['company']
            target_date = result['target_date']
            location = result['location']
            department = result['department']
            status_filter = result['status_filter']
            filtered_employees = result['filtered_employees']
            employee_queryset = result['employee_queryset']
            total_late_hours = result['total_late_hours']
            late_days_count = result['late_days_count']
            attendance_records = result['attendance_records']

            # Create PDF
            buffer = BytesIO()
            doc = SimpleDocTemplate(
                buffer,
                pagesize=landscape(A4),
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.3*inch,
                bottomMargin=0.7*inch
            )

            elements = []
            styles = getSampleStyleSheet()

            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading1'],
                fontSize=18,
                spaceBefore=0,
                spaceAfter=5,
                alignment=1
            )

            subtitle_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading2'],
                fontSize=15,
                spaceBefore=1,
                spaceAfter=2,
                alignment=1
            )

            # Text styles
            wrapped_text_style = ParagraphStyle(
                'WrappedText',
                parent=styles['Normal'],
                fontSize=7,
                leading=8,
                alignment=0,  # Left - for location & remarks
                wordWrap='CJK'
            )

            center_text_style = ParagraphStyle(
                'CenterText',
                parent=styles['Normal'],
                fontSize=7,
                leading=8,
                alignment=1,  # Center - for all other columns
                wordWrap='CJK'
            )

            header_text_style = ParagraphStyle(
                'HeaderText',
                parent=styles['Normal'],
                fontSize=8,
                leading=9,
                alignment=1,
                wordWrap='CJK',
                textColor=colors.white,
                fontName='Helvetica-Bold'
            )

            # Prepare logo
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=120, height=120)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            nexora_logo = NumberedCanvas.get_nexora_logo()

            # Title
            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            sub_heading = Paragraph("DAILY ATTENDANCE REPORT", subtitle_style)

            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )
            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, 0), 6),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
            ]))

            elements.append(header_table)
            elements.append(Spacer(1, 5))
            elements.append(sub_heading)
            elements.append(Spacer(1, 5))

            # Company info
            info_data = [
                ['Date', ':', target_date.strftime('%Y-%m-%d (%A)')],
                ['Location', ':', location.name if location else 'All Locations'],
                ['Status Applied', ':', status_filter.upper() if status_filter else 'All Statuses'],
                ['Total Employees', ':', str(len(attendance_records))]
            ]

            info_table = Table(info_data, colWidths=[1.2*inch, None, 4.8*inch])
            info_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, -1), 'LEFT'),
                ('ALIGN', (1, 0), (1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ]))
            info_table.hAlign = 'LEFT'
            elements.append(info_table)
            elements.append(Spacer(1, 20))

            # Headers wrapped in Paragraph
            headers = [Paragraph(h, header_text_style) for h in [
                'SL', 'Emp. ID', 'Employee Name', 'Designation', 'Location',
                'Check In', 'Check Out', 'Work Hrs', 'Late Hrs', 'Overtime', 'Status', 'Remarks'
            ]]

            # Process employees
            total_employees = 0
            status_counters = {s: 0 for s in ['present', 'absent', 'late', 'half_day', 'on_leave', 'exchanged_leave', 'no record']}
            table_data = []
            row_status_keys = []

            # Two queries for the whole sheet, instead of two per employee row.
            pending_marker_map = self.prefetch_pending_markers(attendance_records)

            for idx, record in enumerate(attendance_records, start=1):
                if not record:
                    continue

                late_hours = (record.late_minutes or 0) / 60 if record else 0
                total_employees += 1
                status_display = (record.status or '').capitalize()
                status_key = status_display.lower()
                status_counters[status_key] = status_counters.get(status_key, 0) + 1
                pending_markers = pending_marker_map.get((record.employee_id, record.date), '')

                location_name = record.employee.employee_working_location.name if record.employee.employee_working_location else '-'

                row_data = [
                    Paragraph(str(idx), center_text_style),
                    Paragraph(record.employee.employee_id or '-', center_text_style),
                    Paragraph(record.employee.employee_full_name() or '-', center_text_style),
                    Paragraph(record.employee.employee_designation.title if record.employee.employee_designation else '-', center_text_style),
                    Paragraph(location_name, wrapped_text_style),
                ]

                if record:
                    check_in = record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if record.check_in_time else '--:--:--'
                    check_out = record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if record.check_out_time else '--:--:--'

                    row_data.extend([
                        Paragraph(check_in, center_text_style),
                        Paragraph(check_out, center_text_style),
                        Paragraph(self.format_hours_minutes(record.workhours) if record.workhours else "0 hrs 0 mints", center_text_style),
                        Paragraph(self.format_hours_minutes(late_hours) if late_hours else "0 hrs 0 mints", center_text_style),
                        Paragraph(self.format_hours_minutes(record.overtime_hours) if record.overtime_hours else "0 hrs 0 mints", center_text_style),
                        Paragraph(self.build_status_paragraph_text(pending_markers, status_display), center_text_style),
                        Paragraph(record.manually_attendance_notes if record.manually_attendance_notes else '-', wrapped_text_style),
                    ])
                else:
                    row_data.extend([
                        Paragraph('--:--:--', center_text_style),
                        Paragraph('--:--:--', center_text_style),
                        Paragraph('0.00', center_text_style),
                        Paragraph('0.00', center_text_style),
                        Paragraph('0.00', center_text_style),
                        Paragraph(status_display, center_text_style),
                        Paragraph('-', wrapped_text_style),
                    ])

                table_data.append(row_data)
                row_status_keys.append(status_key)

            # Column widths
            col_widths = [
                0.25*inch,   # SL
                0.75*inch,   # Emp. ID
                1.6*inch,    # Employee Name
                1.5*inch,    # Designation
                1.3*inch,    # Location
                0.7*inch,    # Check In
                0.7*inch,    # Check Out
                0.8*inch,    # Work Hrs
                0.7*inch,    # Late Hrs
                0.7*inch,    # Overtime
                0.75*inch,   # Status
                1.15*inch,   # Remarks
            ]

            # Create table
            table = Table([headers] + table_data, colWidths=col_widths, repeatRows=1)

            table_style = [
                # Header styling
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0,0),(-1,0), 8),
                ('TOPPADDING', (0, 1), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 3),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
                

                # Data rows styling
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 6),
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),

                # Location column (index 4)
                ('VALIGN', (4, 1), (4, -1), 'TOP'),
                ('ALIGN', (4, 1), (4, -1), 'LEFT'),

                # Remarks column (index 11)
                ('VALIGN', (11, 1), (11, -1), 'TOP'),
                ('ALIGN', (11, 1), (11, -1), 'LEFT'),

                # All other data columns
                ('VALIGN', (0, 1), (3, -1), 'MIDDLE'),
                ('VALIGN', (5, 1), (10, -1), 'MIDDLE'),

                # Grid
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ]

            # Status color per row
            for row_idx, row_data in enumerate(table_data, start=1):
                if len(row_data) > 10:
                    attendance_status = row_status_keys[row_idx - 1]
                    color = STATUS_COLORS_PDF.get(attendance_status, colors.white)
                    table_style.extend([
                        ('BACKGROUND', (5, row_idx), (5, row_idx), color),
                        ('TEXTCOLOR',  (5, row_idx), (5, row_idx), colors.black),
                        ('BACKGROUND', (6, row_idx), (6, row_idx), color),
                        ('TEXTCOLOR',  (6, row_idx), (6, row_idx), colors.black),
                        ('BACKGROUND', (10, row_idx), (10, row_idx), color),
                        ('TEXTCOLOR',  (10, row_idx), (10, row_idx), colors.black),
                    ])

            table.setStyle(TableStyle(table_style))
            elements.append(table)
            elements.append(Spacer(1, 10))

            # Summary
            present_count = status_counters.get('present', 0)
            late_count = status_counters.get('late', 0)
            absent_count = status_counters.get('absent', 0)
            half_day_count = status_counters.get('half_day', 0)
            on_leave_count = status_counters.get('on_leave', 0)
            exchanged_leave_count = status_counters.get('exchanged_leave', 0)
            present_with_late = present_count + late_count

            summary_data = [
                ['Present', 'Absent', 'Late', 'Half Day', 'On Leave', 'Exchanged Leave'],
                [
                    str(present_with_late),
                    str(absent_count),
                    str(late_count),
                    str(half_day_count),
                    str(on_leave_count),
                    str(exchanged_leave_count),
                ]
            ]

            summary_table = Table(summary_data, colWidths=[70, 70, 70, 70, 70, 90])
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 10),
                ('FONTSIZE', (0, 1), (-1, 1), 9),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                ('BACKGROUND', (0, 1), (-1, 1), colors.white),
                ('GRID', (0, 0), (-1, -1), 1, colors.black)
            ]))

            summary_elements = [
                Paragraph("ATTENDANCE SUMMARY", title_style),
                Spacer(1, 5),
                summary_table
            ]

            elements.append(KeepTogether(summary_elements))
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))

            buffer.seek(0)
            pdf_data = buffer.getvalue()
            response = HttpResponse(pdf_data, content_type='application/pdf')
            response['Content-Length'] = str(len(pdf_data))

            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if status_filter:
                filename_parts.append(status_filter.replace(' ', '_'))
            filename_parts.append(target_date.strftime('%Y_%m_%d'))
            filename = f"Daily_Attendance_{'_'.join(filename_parts)}.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            buffer.close()

            return response, status.HTTP_200_OK

        except Exception as e:
            return {'error': f'Error exporting company daily attendance pdf: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_company_monthly_attendance_summarize(self):
        try:
            
            # Get parameters
            date_str = self.request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')  # Optional
            department_id = self.request.query_params.get('department_id')  # Optional
            
            # Validate required parameters
            if not all([date_str, company_id]):
                raise Exception("All parameters are required")
            
            # Parse date to get month and year
            try:
                if len(date_str) == 7:  # Format YYYY-MM
                    target_date = datetime.strptime(date_str, '%Y-%m').date().replace(day=1)
                else:  # Format YYYY-MM-DD
                    target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                year = target_date.year
                month_num = target_date.month
                month = f"{year}-{month_num:02d}"
            except ValueError:
                raise
            
            # Verify company exists
            try:
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                raise Exception("No Company found")
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    raise Exception("No location found")
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    raise Exception("No Department found")
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                raise Exception("No attendance settings found")
            
            # Date range for the month
            start_date = date(year, month_num, 1)
            if month_num == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, month_num + 1, 1) - timedelta(days=1)
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status__in=['Active', 'On Leave', 'Resigned', 'Terminated', 'Retired'],
                employee_joining_date__lte=end_date 
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location'
            )
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            locations = PrivateUserData._get_user_company_and_location(self.request)[1]
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)
            
            # Order by department and employee name
            employee_queryset = employee_queryset.order_by(
                'employee_id',
            )
            
            if not employee_queryset.exists():
                raise Exception("No employee found")
            
            filtered_employees = self.filter_employee_for_month(start_date,end_date,employee_queryset)
            # Process each employee
            total_employees = 0
            company_totals = {
                'working_days': 0,
                'present': 0,
                'absent': 0,
                'late': 0,
                'half_day': 0,
                'on_leave': 0,
                'total_hours': 0,
                'regular_hours': 0,
                'overtime_hours': 0
            }
            result_record = []
            
            # Seven queries per employee, replaced by one prefetch for the report.
            filtered_employees = list(filtered_employees)
            ctx = ReportContext(company, filtered_employees, start_date, end_date)

            for employee in filtered_employees:
                total_employees += 1

                stats = ctx.summary_for(employee)
                attendance_records = stats['records']
                working_days_count = stats['working_days']
                # This report counts 'present' strictly and folds exchanged_leave into
                # on-leave, unlike ctx.summary_for which groups it with present. Kept
                # as it was rather than quietly changing the numbers this report shows.
                present_days = sum(1 for r in attendance_records if r.status == 'present')
                absent_days = stats['absent']
                late_days = stats['late']
                half_days = stats['half_day']
                on_leave_days = sum(
                    1 for r in attendance_records
                    if r.status in ('on_leave', 'exchanged_leave')
                )

                total_worked_hours = stats['total_worked_hours']
                total_overtime_hours = stats['total_overtime_hours']
                total_regular_hours = total_worked_hours - total_overtime_hours
                total_present_days = present_days + late_days + half_days + on_leave_days
                attendance_percentage = rate_or_zero(attendance_rate(
                    present=present_days, late=late_days, half_day=half_days,
                    on_leave=on_leave_days, exchanged_leave=0,
                    working_days=working_days_count,
                ))
                
                # Determine overall status
                if attendance_percentage >= 95:
                    status_ = "Excellent"
                elif attendance_percentage >= 85:
                    status_ = "Good"
                elif attendance_percentage >= 75:
                    status_ = "Average"
                else:
                    status_ = "Poor"
                
                # Add to company totals
                company_totals['working_days'] += working_days_count
                company_totals['present'] += present_days
                company_totals['absent'] += absent_days
                company_totals['late'] += late_days
                company_totals['half_day'] += half_days
                company_totals['on_leave'] += on_leave_days
                company_totals['total_hours'] += total_worked_hours
                company_totals['regular_hours'] += total_regular_hours
                company_totals['overtime_hours'] += total_overtime_hours
                # Add employee data to sheet
                result_record.append([
                    employee.employee_id,
                    employee.employee_full_name(),
                    employee.employee_department.name if employee.employee_department else '-',
                    employee.employee_designation.title if employee.employee_designation else '-',
                    employee.employee_working_location.name if employee.employee_working_location else '-',
                    working_days_count,
                    present_days,
                    absent_days,
                    late_days,
                    half_days,
                    on_leave_days,
                    self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints",
                    self.format_hours_minutes(total_regular_hours) if total_regular_hours else "0 hrs 0 mints",
                    self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints",
                    f"{attendance_percentage:.1f}%",
                    status_
                ])
                
            return {
                'company':company,
                'company_totals':company_totals,
                'result_record':result_record,
                'start_date':start_date,
                'end_date':end_date,
                'location':location,
                'department':department,
                'filtered_employees':filtered_employees
            }
        
        except Exception as e:
            return {'error':f'Error exporting company monthly attendance: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_company_monthly_attendance_summarize_excel(self):
        try:
            result = self.export_company_monthly_attendance_summarize()
            company = result['company']
            company_totals = result['company_totals']
            record = result['result_record']
            start_date = result['start_date']
            end_date = result['end_date']
            location = result['location']
            department = result['department']
            filtered_employee = result['filtered_employees']
            
            wb = Workbook()
            ws = wb.active
            ws.title = "Company Attendance Summary"
            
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
            ws.merge_cells(f'A{row}:P{row}')
            cell = ws[f'A{row}']
            cell.value = f"COMPANY MONTHLY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Report details
            report_info = [
                ['Company:', company.name, 'Month:', f"{start_date.strftime('%B %Y')}"],
                ['Location:', location.name if location else 'All Locations', 'Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['Department:', department.name if department else 'All Departments', 'Total Employees:', len(filtered_employee)]
            ]
            
            for info_row in report_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Employee Summary Table
            row += 2
            headers = [
                'SL no.','Employee ID', 'Employee Name', 'Department', 'Designation', 'Location',
                'Working Days', 'Present', 'Absent', 'Late', 'Half Day', 'On Leave',
                'Total Hours', 'Regular Hours', 'Overtime', 'Attendance % ( (P + L + H) / Working Days )', 'Status'
            ]
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1

            for idx, emp_data in enumerate(record, start=1):
                # SL no.
                ws.cell(row=row, column=1, value=idx).alignment = center_alignment

                for col, value in enumerate(emp_data, start=2):  # emp_data starts from Employee ID
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    if col == 16: 
                        percentage = float(str(value).replace('%', ''))
                        if percentage >= 95:
                            cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                        elif percentage >= 85:
                            cell.fill = PatternFill(start_color="FFFFE0", end_color="FFFFE0", fill_type="solid")
                        elif percentage >= 75:
                            cell.fill = PatternFill(start_color="FFA500", end_color="FFA500", fill_type="solid")
                        else:
                            cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")

                row += 1

            row += 1
            total_data = [
                '', 'COMPANY TOTAL', f"{len(record)} Employees", '', '', '',
                company_totals['working_days'],
                company_totals['present'],
                company_totals['absent'],
                company_totals['late'],
                company_totals['half_day'],
                company_totals['on_leave'],
                self.format_hours_minutes(company_totals['total_hours']) if company_totals['total_hours'] else "0 hrs 0 mints",
                self.format_hours_minutes(company_totals['regular_hours']) if company_totals['regular_hours'] else "0 hrs 0 mints",
                self.format_hours_minutes(company_totals['overtime_hours']) if company_totals['overtime_hours'] else "0 hrs 0 mints",
                f"{((company_totals['present'] + company_totals['late'] + company_totals['half_day']) / company_totals['working_days'] * 100) if company_totals['working_days'] > 0 else 0:.1f}%",
                ''
            ]

            for col, value in enumerate(total_data, 1):
                cell = ws.cell(row=row, column=col, value=value)
                cell.font = Font(bold=True)
                cell.border = border
                cell.alignment = center_alignment
                cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")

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
            
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.append(start_date.strftime('%Y_%m'))
            
            filename = f"{'_'.join(filename_parts)}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.log_action(
                record_id=str(company.id),
                request=self.request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_monthly_excel',
                    'company_id': company.id,
                    'location_id': location.id if location else '',
                    'department_id': department.id if department else '',
                    'file_name': filename
                }
            )
            
            return response,status.HTTP_200_OK

        except Exception as e:
            return {'error':f'Error exporting company monthly attendance: {str(e)}'},status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_company_monthly_attendance_summarize_pdf(self):
        try:
            result = self.export_company_monthly_attendance_summarize()
            
            company = result['company']
            company_totals = result['company_totals']
            record = result['result_record']
            start_date = result['start_date']
            end_date = result['end_date']
            location = result['location']
            department = result['department']
            filtered_employee = result['filtered_employees']
        
            # Create PDF buffer
            buffer = BytesIO()
            
            # Use landscape orientation for better table fit
            doc = SimpleDocTemplate(
                buffer,
                pagesize=landscape(A4),
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.2*inch,
                bottomMargin=0.7*inch
            )
            
            # Get styles
            styles = getSampleStyleSheet()
            
            # Custom styles - all black text on white background
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading1'],
                fontSize=18,
                spaceBefore=0, 
                spaceAfter=5,
                alignment=1  # Center text inside its cell
            )
            
            heading_style = ParagraphStyle(
                'CustomHeading',
                parent=styles['Heading2'],
                fontSize=12,
                spaceBefore=1,
                spaceAfter=1,
                alignment=1,
                textColor=colors.black
            )
            
            # Story (content) list
            story = []
            logo = None
            if company.logo:
                try:
                    logo_data = read_field_file(company.logo)
                    print(f"Trying to load logo from storage: {company.logo.name}")
                    
                    # Check if file exists locally
                    if logo_data:
                        logo = Image(logo_data, width=100, height=100)
                        logo.hAlign = 'LEFT'
                        print("Logo loaded successfully from database")
                    else:
                        logo = None
                        
                except Exception as e:
                    print(f"Error loading company logo from database: {e}")
                    logo = None
            else:
                print("No logo found in company database record")
                logo = None

            # Add logo to story if it exists
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=100, height=100)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            # Title text
            title = Paragraph(f"{company.name.upper()}<br/>Company Monthly Attendance Report", title_style)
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
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),     # Right align third column (Nexora logo)
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            story.append(header_table)
            story.append(Spacer(1, 5))
            story.append(Spacer(1, 12))
            
            # Company information table
            info_data = [
                ['Company', ':', company.name],
                ['Month', ':', start_date.strftime('%B %Y')],
                ['Location', ':', location.name if location else 'All Locations'],
                ['Period', ':', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['Department', ':', department.name if department else 'All Departments'],
                ['Total Employees', ':', str(len(filtered_employee))]
            ]
            
            info_table = Table(info_data, colWidths=[1.2*inch, 0.2*inch, 4.8*inch])
            info_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                # Labels bold
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                # Alignments
                ('ALIGN', (0, 0), (0, -1), 'LEFT'),    # labels left
                ('ALIGN', (1, 0), (1, -1), 'CENTER'),  # colons centered
                ('ALIGN', (2, 0), (2, -1), 'LEFT'),    # values left
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ]))
            story.append(info_table)
            story.append(Spacer(1, 20))

            # Helper function to wrap long text
            def wrap_text(text, max_length=20):
                """Wrap text for better display in PDF cells"""
                if not text or len(str(text)) <= max_length:
                    return str(text)
                words = str(text).split()
                lines = []
                current_line = ""
                
                for word in words:
                    if len(current_line + " " + word) <= max_length:
                        current_line = current_line + " " + word if current_line else word
                    else:
                        if current_line:
                            lines.append(current_line)
                        current_line = word
                
                if current_line:
                    lines.append(current_line)
                
                return "\n".join(lines)
            
            # Helper function specifically for wrapping hours format
            def wrap_hours_text(hours_text, max_length=12):
                """Wrap hours text like '123 hrs 45 mints' for better display"""
                if not hours_text or len(str(hours_text)) <= max_length:
                    return str(hours_text)
                
                text = str(hours_text)
                # Try to break at natural points in hours format
                if ' hrs ' in text:
                    parts = text.split(' hrs ')
                    if len(parts) == 2:
                        hours_part = parts[0] + ' hrs'
                        mins_part = parts[1]
                        if len(hours_part) <= max_length:
                            return hours_part + '\n' + mins_part
                
                # Fall back to general text wrapping
                return wrap_text(text, max_length)

            employee_data = []
            header_style = ParagraphStyle(
                'HeaderStyle',
                parent=styles['Normal'],
                fontName='Helvetica-Bold',
                fontSize=7,
                alignment=1,  # center
                leading=8,
                textColor=colors.white
            )

            wrapped_headers = [
                Paragraph('SL', header_style),
                Paragraph('Emp ID', header_style),
                Paragraph('Name', header_style),
                Paragraph('Designation', header_style),
                Paragraph('Work<br/>Days', header_style),
                Paragraph('Present', header_style),
                Paragraph('Absent', header_style),
                Paragraph('Late', header_style),
                Paragraph('Half<br/>Day', header_style),
                Paragraph('Leave', header_style),
                Paragraph('Total<br/>Hrs', header_style),
                Paragraph('OT<br/>Hrs', header_style),
                Paragraph('Attend<br/>((P+L+Half+Leave)/WrkD)%', header_style),
                Paragraph('Status', header_style),
                Paragraph('Late<br/>Hours', header_style),
            ]
            employee_data.append(wrapped_headers)

            # Process record data into PDF table format
            # record structure: [emp_id, name, dept, designation, location, work_days, present, absent, late, half_day, on_leave, total_hrs, regular_hrs, ot_hrs, attendance_%, status, late_hrs]
            for idx, emp_data in enumerate(record, start=1):
                emp_id = emp_data[0] if emp_data[0] else f"EMP_{idx}"
                name = emp_data[1]
                designation = emp_data[3]  # Skip department (index 2) and location (index 4) for PDF
                work_days = emp_data[5]
                present = emp_data[6]
                absent = emp_data[7]
                late = emp_data[8]
                half_day = emp_data[9]
                on_leave = emp_data[10]
                total_hrs = emp_data[11]
                ot_hrs = emp_data[13]  # Skip regular hours (index 12)
                attendance_pct = emp_data[14]
                status_text = emp_data[15]
                # Note: Late hours not in current record structure, will use 0
                
                # Add employee row with wrapped text
                employee_row = [
                    str(idx),  # SL
                    str(emp_id),  # Emp ID
                    wrap_text(name or 'N/A', 25),  # Name
                    wrap_text(designation or 'N/A', 18),  # Designation
                    str(work_days),  # Work Days
                    str(present),  # Present
                    str(absent),  # Absent
                    str(late),  # Late
                    str(half_day),  # Half Day
                    str(on_leave),  # Leave
                    wrap_hours_text(total_hrs, 12),  # Total Hrs - WRAPPED
                    wrap_hours_text(ot_hrs, 10),     # OT Hrs - WRAPPED
                    str(attendance_pct),  # Attend %
                    str(status_text),  # Status
                    wrap_hours_text("0 hrs 0 mints", 12),   # Late Hours - placeholder
                ]
                employee_data.append(employee_row)

            # Add totals row
            total_employees = len(record)
            total_attendance_percentage = rate_or_zero(attendance_rate(
                present=company_totals['present'], late=company_totals['late'],
                half_day=company_totals['half_day'], on_leave=company_totals['on_leave'],
                exchanged_leave=0, working_days=company_totals['working_days'],
            ))

            total_row = [
                '', 'TOTAL', f"{total_employees} Employees", '',
                str(company_totals['working_days']),
                str(company_totals['present']),
                str(company_totals['absent']),
                str(company_totals['late']),
                str(company_totals['half_day']),
                str(company_totals['on_leave']),
                wrap_hours_text(self.format_hours_minutes(company_totals['total_hours']) if company_totals['total_hours'] else "0 hrs 0 mints", 12),
                wrap_hours_text(self.format_hours_minutes(company_totals['overtime_hours']) if company_totals['overtime_hours'] else "0 hrs 0 mints", 10),
                f"{total_attendance_percentage:.1f}%",
                '',
                wrap_hours_text("0 hrs 0 mints", 12)  # Late hours placeholder
            ]
            employee_data.append(total_row)
            
            # Calculate column widths
            def calculate_column_widths(data, headers):
                # Base widths for each column type
                base_widths = {
                    0: 0.4*inch,   # SL
                    1: 0.9*inch,   # Emp ID
                    2: 1.4*inch,   # Name
                    3: 1.1*inch,   # Designation
                    4: 0.8*inch,   # Work Days
                    5: 0.6*inch,   # Present
                    6: 0.6*inch,   # Absent
                    7: 0.5*inch,   # Late
                    8: 0.6*inch,   # Half Day
                    9: 0.5*inch,   # Leave
                    10: 0.8*inch,  # Total Hrs - increased for wrapping
                    11: 0.7*inch,  # OT Hrs - increased for wrapping
                    12: 0.7*inch,  # Attend %
                    13: 0.6*inch,  # Status
                    14: 0.8*inch,  # Late Hours - increased for wrapping
                }
                
                # Define minimum widths
                minimum_widths = {
                    0: 0.3*inch,   # SL
                    1: 0.7*inch,   # Emp ID
                    2: 1.0*inch,   # Name
                    3: 0.8*inch,   # Designation
                    4: 0.4*inch,   # Work Days
                    5: 0.4*inch,   # Present
                    6: 0.4*inch,   # Absent
                    7: 0.4*inch,   # Late
                    8: 0.4*inch,   # Half Day
                    9: 0.4*inch,   # Leave
                    10: 0.6*inch,  # Total Hrs - minimum for wrapped text
                    11: 0.5*inch,  # OT Hrs - minimum for wrapped text
                    12: 0.5*inch,  # Attend %
                    13: 0.6*inch,  # Status
                    14: 0.6*inch,  # Late Hours - minimum for wrapped text
                }
                
                # Calculate max content length for text columns (including hours columns now)
                text_columns = [1, 2, 3, 10, 11, 14]  # Added 10, 11, 14 for hours columns
                max_lengths = {}
                
                for col_idx in text_columns:
                    max_len = len(str(headers[col_idx]))
                    for row in data[1:]:
                        if col_idx < len(row) and row[col_idx]:
                            # For multi-line content, take the longest line
                            content_lines = str(row[col_idx]).split('\n')
                            max_line_len = max(len(line) for line in content_lines)
                            max_len = max(max_len, max_line_len)
                    max_lengths[col_idx] = max_len
                
                # Adjust widths for text columns based on content
                final_widths = []
                for i in range(len(headers)):
                    if i in text_columns and i in max_lengths:
                        char_width = 0.07*inch
                        content_width = max_lengths[i] * char_width
                        min_width = max(base_widths[i] * 0.8, minimum_widths[i])
                        max_width = base_widths[i] * 1.5
                        
                        if i == 3:  # Designation - allow more flexibility
                            max_width = base_widths[i] * 2.0
                        elif i in [10, 11, 14]:  # Hours columns - allow moderate flexibility
                            max_width = base_widths[i] * 1.3
                        
                        adjusted_width = max(min_width, min(content_width, max_width))
                        final_widths.append(adjusted_width)
                    else:
                        final_widths.append(base_widths.get(i, 0.5*inch))
                
                return final_widths, minimum_widths
            
            # Calculate optimal column widths
            col_widths, minimum_widths = calculate_column_widths(employee_data, wrapped_headers)
            
            # Ensure table fits within page width
            max_table_width = doc.width
            current_width = sum(col_widths)
            
            if current_width > max_table_width:
                excess_width = current_width - max_table_width
                total_reducible = sum(max(col_widths[i] - minimum_widths.get(i, col_widths[i] * 0.5), 0) for i in range(len(col_widths)))
                
                if total_reducible > 0:
                    for i in range(len(col_widths)):
                        reducible_amount = max(col_widths[i] - minimum_widths.get(i, col_widths[i] * 0.5), 0)
                        reduction = (reducible_amount / total_reducible) * excess_width
                        col_widths[i] = max(col_widths[i] - reduction, minimum_widths.get(i, col_widths[i] * 0.5))
                else:
                    critical_columns = [1, 13]  # Emp ID and Status
                    scale_factor = max_table_width / current_width
                    for i in range(len(col_widths)):
                        if i in critical_columns:
                            col_widths[i] = max(col_widths[i] * scale_factor * 1.2, minimum_widths.get(i, col_widths[i] * 0.8))
                        else:
                            col_widths[i] = col_widths[i] * scale_factor
        
            # Create table
            data_table = Table(employee_data, colWidths=col_widths, repeatRows=1)
            
            table_style = [
                # Header row styling
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                
                # Data rows styling
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
                ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -2), 7),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 3),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                ('TOPPADDING', (0, 1), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 4),
                
                # Text alignment
                ('ALIGN', (1, 1), (1, -2), 'CENTER'),   # Emp ID
                ('ALIGN', (2, 1), (3, -2), 'LEFT'),     # Name, Designation
                ('ALIGN', (4, 1), (-1, -2), 'CENTER'),  # All numeric columns
                
                # Totals row styling
                ('BACKGROUND', (0, -1), (-1, -1), colors.white),
                ('TEXTCOLOR', (0, -1), (-1, -1), colors.black),
                ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, -1), (-1, -1), 8),
                ('VALIGN', (0, -1), (-1, -1), 'MIDDLE'),
            ]
            
            data_table.setStyle(TableStyle(table_style))
            data_table.hAlign = 'LEFT'
            story.append(data_table)
            
            # Add summary statistics
            story.append(Spacer(1, 20))
            summary_title = Paragraph("ATTENDANCE SUMMARY", heading_style)
            story.append(summary_title)
            
            summary_data = [
                ['Total Employees:', str(total_employees), 'Average Attendance:', f"{total_attendance_percentage:.1f}%"],
                ['Total Present Days:', str(company_totals['present']), 'Total Absent Days:', str(company_totals['absent'])],
                ['Total Working Hours:', f"{company_totals['total_hours']:.1f}", 'Total Overtime Hours:', f"{company_totals['overtime_hours']:.1f}"]
            ]

            summary_table = Table(summary_data, colWidths=[2*inch, 1*inch, 2*inch, 1*inch])

            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, -1), colors.white),
                ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                ('ALIGN', (3, 0), (3, -1), 'RIGHT'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('LEFTPADDING', (0, 0), (-1, -1), 6),
                ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ]))

            story.append(summary_table)
            
            # Build PDF
            doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
            
            # Create HTTP response
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            
            # Generate filename
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.append(start_date.strftime('%Y_%m'))
            
            filename = f"{'_'.join(filename_parts)}_attendance_report.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Log the report generation
            self.log_action(
                record_id=str(company.id),
                request=self.request,
                action='READ',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_monthly_pdf',
                    'company_id': str(company.id),
                    'location_id': location.id if location else '',
                    'department_id': department.id if department else '',
                    'file_name': filename
                }
            )
            
            return response, status.HTTP_200_OK

        except Exception as e:
            return {'error': f'Error exporting company monthly attendance pdf: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_company_monthly_attendance(self):
        try:
            
            # Get parameters
            date_str = self.request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')  # Optional
            department_id = self.request.query_params.get('department_id')  # Optional
            
            # Validate required parameters
            if not all([date_str, company_id]):
                raise Exception("All parameters are required")
            
            # Parse date to get month and year
            try:
                if len(date_str) == 7:  # Format YYYY-MM
                    target_date = datetime.strptime(date_str, '%Y-%m').date().replace(day=1)
                else:  # Format YYYY-MM-DD
                    target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                year = target_date.year
                month_num = target_date.month
            except ValueError:
                raise
            
            # Verify company exists
            try:
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                raise Exception("No Company found")
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    raise Exception("No location found")
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    raise Exception("No Department found")
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                raise Exception("No attendance settings found")
            
            # Date range for the month
            start_date = date(year, month_num, 1)
            if month_num == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, month_num + 1, 1) - timedelta(days=1)
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status__in=['Active', 'On Leave', 'Resigned', 'Terminated', 'Retired'],
                employee_joining_date__lte=end_date 
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location'
            )
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            locations = PrivateUserData._get_user_company_and_location(self.request)[1]
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)
            
            # Order by department and employee name
            employee_queryset = employee_queryset.order_by(
                'employee_id',
            )
            
            if not employee_queryset.exists():
                raise Exception("No employee found")
            
            filtered_employees = list(
                self.filter_employee_for_month(start_date, end_date, employee_queryset)
            )

            # This is the report the async monthly-Excel task renders. It cost one
            # query per employee plus one more per regularized day; both are prefetched
            # now. `regularizations_by_record` replaces the per-row lookup at the
            # bottom of this loop.
            ctx = ReportContext(company, filtered_employees, start_date, end_date)
            regularizations_by_record = {
                item.attendance_record_id: item
                for item in AttendanceRegularizationRequest.objects
                .filter(attendance_record__employee__in=filtered_employees,
                        attendance_record__date__range=[start_date, end_date])
                .select_related('reviewed_by')
            }

            def _status_code(raw_status):
                # 'on_leave' → 'L' (Leave), 'late' → 'Late', others → first letter
                if not raw_status:
                    return '-'
                code = raw_status[0].upper()
                if code == 'O':
                    return 'L'
                if code == 'L':
                    return 'Late'
                return code

            result = []
            for i, employee in enumerate(filtered_employees):
                record = {}
                record['S/N'] = i+1
                record['ID'] = employee.employee_id
                record['Name'] = employee.employee_full_name()
                record['Designation'] = employee.employee_designation.title if employee.employee_designation else "-"
                attendance_record = ctx.records_for(employee)

                attendance_list= []
                for attendance in attendance_record:
                    daily_attendance = {}
                    daily_attendance['dd/mm/yyyy'] = attendance.date.strftime("%d/%m/%Y")
                    daily_attendance['day'] = attendance.date.strftime("%a")
                    daily_attendance['check-in-time'] = localtime(attendance.check_in_time).strftime("%I:%M %p") if attendance.check_in_time else '-'
                    daily_attendance['check-out-time'] = localtime(attendance.check_out_time).strftime("%I:%M %p") if attendance.check_out_time else '-'
                    daily_attendance['status'] = _status_code(attendance.status)
                    daily_attendance['is_regularized'] = attendance.is_regularized
                    regularized_data = {}
                    if attendance.is_regularized:
                        regularized_record = regularizations_by_record.get(attendance.pk)
                        regularized_data['dd/mm/yyyy'] = attendance.date.strftime("%d/%m/%Y")
                        regularized_data['day'] = attendance.date.strftime("%a")
                        regularized_data['current_status'] = _status_code(attendance.status)
                        regularized_data['current-check-in-time'] = localtime(attendance.check_in_time).strftime("%I:%M %p") if attendance.check_in_time else '-'
                        regularized_data['current-check-out-time'] = localtime(attendance.check_out_time).strftime("%I:%M %p") if attendance.check_out_time else '-'
                        if regularized_record:
                            regularized_data['requested_check_in_time'] = localtime(regularized_record.requested_check_in_time).strftime("%I:%M %p") if regularized_record.requested_check_in_time else '-'
                            regularized_data['requested_check_out_time'] = localtime(regularized_record.requested_check_out_time).strftime("%I:%M %p") if regularized_record.requested_check_out_time else '-'
                            regularized_data['approved_check_in_time'] = localtime(regularized_record.approved_check_in_time).strftime("%I:%M %p") if regularized_record.approved_check_in_time else '-'
                            regularized_data['approved_check_out_time'] = localtime(regularized_record.approved_check_out_time).strftime("%I:%M %p") if regularized_record.approved_check_out_time else '-'
                            regularized_data['approved_status'] = _status_code(
                                regularized_record.approved_requested_status or regularized_record.requested_status
                            )
                            regularized_data['reason'] = regularized_record.reason
                            regularized_data['reviewed_by'] = f"Employee ID: {regularized_record.reviewed_by.username}" if regularized_record.reviewed_by else "-"
                            regularized_data['reviewer_comments'] = regularized_record.reviewer_comments
                        regularized_data['manually_attendance_notes'] = attendance.manually_attendance_notes
                    daily_attendance['regularized_data'] = regularized_data
                    attendance_list.append(daily_attendance)
                
                record['attendance'] = attendance_list
                result.append(record)

            location_name = location.name if location else "Location: All"
            department_name = department.name if department else "Department: All"
            headers = {
                'Company Name': company.name,
                'Title': f"Monthly Attendance Report {start_date.strftime('%B-%Y')} - {location_name} - {department_name}",
                'Regularization Title': f"Monthly Attendance Regularization {start_date.strftime('%B-%Y')} - {location_name} - {department_name}"
            }

            return {
                'header': headers,
                'result':result
            }
        
        except Exception as e:
            return {'error':f'Error exporting company monthly attendance: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_company_monthly_calendar_attendance_excel(self):
        try:
            # ── 1. FETCH DATA ──────────────────────────────────────────────────────
            raw = self.export_company_monthly_attendance()
            if isinstance(raw, tuple):
                return raw
            if 'error' in raw:
                return raw, status.HTTP_500_INTERNAL_SERVER_ERROR

            headers_info = raw['header']
            result       = raw['result']

            # ── 2. RESOLVE PARAMS ──────────────────────────────────────────────────
            date_str      = self.request.query_params.get('date')
            company_id    = self.request.query_params.get('company_id')
            location_id   = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')

            if not all([date_str, company_id]):
                return {'error': 'Required parameters missing'}, status.HTTP_400_BAD_REQUEST

            if len(date_str) == 7:
                target_date = datetime.strptime(date_str, '%Y-%m').date().replace(day=1)
            else:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()

            year, month_num = target_date.year, target_date.month
            start_date = date(year, month_num, 1)
            end_date   = (
                date(year + 1, 1, 1) if month_num == 12
                else date(year, month_num + 1, 1)
            ) - timedelta(days=1)

            PrivateUserData.can_action(self.request, company_id)

            company    = Company.objects.get(id=company_id)
            location   = CompanyLocation.objects.get(id=location_id,   company=company) if location_id   else None
            department = CompanyDepartment.objects.get(id=department_id, company=company) if department_id else None

            all_dates  = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
            num_dates  = len(all_dates)
            COUNT_COL_START = 5 + num_dates     # A | L summary columns after the dates
            TOTAL_COLS = 4 + num_dates + 2      # S/N | ID | Name | Designation | date… | A | L

            # ── 3. WORKBOOK & SHEETS ───────────────────────────────────────────────
            wb       = Workbook()
            ws       = wb.active
            ws.title = "Monthly Attendance"
            ws_reg   = wb.create_sheet("Regularization")
            ws_rem   = wb.create_sheet("Remarks")                         

            # ── 4. STYLE PALETTE ───────────────────────────────────────────────────
            _thin   = Side(style='thin')
            _dashed = Side(style='dashed')

            def _border(top=_thin, bottom=_thin, left=_thin, right=_thin):
                return Border(top=top, bottom=bottom, left=left, right=right)

            FULL_BORDER   = _border()
            SPLIT_TOP_BDR = _border(bottom=_dashed)    # check-in row divider
            SPLIT_BOT_BDR = _border(top=_dashed)       # check-out row divider

            DARK_GREY_FILL  = PatternFill('solid', fgColor='2F2F2F')
            LIGHT_GREY_FILL = PatternFill('solid', fgColor='EFEFEF')
            WHITE_FILL      = PatternFill('solid', fgColor='FFFFFF')
            YELLOW_FILL     = PatternFill('solid', fgColor='FFF176')   # Late
            RED_FILL        = PatternFill('solid', fgColor='FF9999')   # Absent

            CENTRE        = Alignment(horizontal='center', vertical='center', wrap_text=True)
            HDR_FONT      = Font(bold=True, color='FFFFFF', size=9)
            DATA_FONT     = Font(size=9)
            LINK_FONT     = Font(bold=True, color='0563C1', underline='single', size=9)
            TITLE_FONT    = Font(bold=True, size=16)
            SUBTITLE_FONT = Font(bold=True, size=12)
            META_FONT     = Font(size=10)

            # ── 5. HELPER – resolve fill colour from status ────────────────────────
            def _status_fill(s):
                if s == 'Late':
                    return YELLOW_FILL
                if s == 'A':
                    return RED_FILL
                if s == 'L':
                    return LIGHT_GREY_FILL
                return WHITE_FILL

            # ── 6. MAIN SHEET – TITLE BLOCK ───────────────────────────────────────
            loc_label  = location.name   if location   else 'All Locations'
            dept_label = department.name if department else 'All Departments'

            def _title_row(ws_, row, text, font, height=22):
                ws_.merge_cells(f'A{row}:{get_column_letter(TOTAL_COLS)}{row}')
                c           = ws_[f'A{row}']
                c.value     = text
                c.font      = font
                c.alignment = CENTRE
                ws_.row_dimensions[row].height = height

            _title_row(ws, 1, headers_info.get('Company Name', company.name).upper(), TITLE_FONT, 28)
            _title_row(ws, 2, headers_info.get('Title', ''), SUBTITLE_FONT, 20)
            _title_row(ws, 3,
                f"Period: {start_date.strftime('%d %b %Y')} – {end_date.strftime('%d %b %Y')}"
                f"   |   Location: {loc_label}   |   Department: {dept_label}"
                f"   |   Total Employees: {len(result)}",
                META_FONT, 15)
            ws.row_dimensions[4].height = 5     # blank spacer

            # ── 7. TABLE HEADERS (rows 5-6) ───────────────────────────────────────
            HDR1       = 5
            HDR2       = 6
            DATA_START = 7

            ws.row_dimensions[HDR1].height = 16
            ws.row_dimensions[HDR2].height = 14

            # Fixed column headers – span both header rows
            for col_idx, label in enumerate(['S/N', 'ID', 'Name', 'Designation'], 1):
                cl = get_column_letter(col_idx)
                ws.merge_cells(f'{cl}{HDR1}:{cl}{HDR2}')
                c           = ws[f'{cl}{HDR1}']
                c.value     = label
                c.font      = HDR_FONT
                c.fill      = DARK_GREY_FILL
                c.alignment = CENTRE
                c.border    = FULL_BORDER

            # Date column headers (HDR1 = dd/mm/yyyy, HDR2 = Mon/Tue…)
            for col_offset, d in enumerate(all_dates):
                col_idx = 5 + col_offset
                c1 = ws.cell(row=HDR1, column=col_idx, value=d.strftime('%d/%m/%Y'))
                c1.font = HDR_FONT; c1.fill = DARK_GREY_FILL; c1.alignment = CENTRE; c1.border = FULL_BORDER

                c2 = ws.cell(row=HDR2, column=col_idx, value=d.strftime('%a'))
                c2.font = HDR_FONT; c2.fill = DARK_GREY_FILL; c2.alignment = CENTRE; c2.border = FULL_BORDER

            # Count column headers (A = Absent days, L = Late days) – span both header rows
            for col_idx, label in enumerate(['A', 'L'], COUNT_COL_START):
                cl = get_column_letter(col_idx)
                ws.merge_cells(f'{cl}{HDR1}:{cl}{HDR2}')
                c           = ws[f'{cl}{HDR1}']
                c.value     = label
                c.font      = HDR_FONT
                c.fill      = DARK_GREY_FILL
                c.alignment = CENTRE
                c.border    = FULL_BORDER

            # ── 8. REGULARIZATION SHEET – TITLE & HEADERS ────────────────────────
            REG_HEADERS = [
                'Employee ID', 'Employee Name', 'Date', 'Day',
                'Current Status', 'Current Check-In', 'Current Check-Out',
                'Requested Check-In', 'Requested Check-Out',
                'Approved Check-In', 'Approved Check-Out',
                'Approved Status', 'Reason', 'Reviewed By',
                'Reviewer Comments', 'Remarks',
            ]
            REG_TOTAL_COLS = len(REG_HEADERS)
            REG_LAST_COL   = get_column_letter(REG_TOTAL_COLS)
            REG_HDR_ROW    = 3
            REG_DATA_START = 4

            ws_reg.merge_cells(f'A1:{REG_LAST_COL}1')
            c           = ws_reg['A1']
            c.value     = headers_info.get('Regularization Title', 'Monthly Attendance Regularization')
            c.font      = Font(bold=True, size=14)
            c.alignment = CENTRE
            ws_reg.row_dimensions[1].height = 26
            ws_reg.row_dimensions[2].height = 6    # spacer

            for col_idx, h in enumerate(REG_HEADERS, 1):
                c           = ws_reg.cell(row=REG_HDR_ROW, column=col_idx, value=h)
                c.font      = HDR_FONT
                c.fill      = DARK_GREY_FILL
                c.alignment = CENTRE
                c.border    = FULL_BORDER
            ws_reg.row_dimensions[REG_HDR_ROW].height = 18

            reg_current_row = REG_DATA_START

            # ── 8b. REMARKS SHEET – TITLE & HEADERS ───────────────────────────────
            REM_HDR1       = 5
            REM_HDR2       = 6
            REM_DATA_START = 7

            _title_row(ws_rem, 1, headers_info.get('Company Name', company.name).upper(), TITLE_FONT, 28)
            _title_row(ws_rem, 2,
                headers_info.get('Title', '').replace('Monthly Attendance Report', 'Monthly Attendance Remarks'),
                SUBTITLE_FONT, 20)
            _title_row(ws_rem, 3,
                f"Period: {start_date.strftime('%d %b %Y')} – {end_date.strftime('%d %b %Y')}"
                f"   |   Location: {loc_label}   |   Department: {dept_label}"
                f"   |   Total Employees: {len(result)}",
                META_FONT, 15)
            ws_rem.row_dimensions[4].height = 5

            ws_rem.row_dimensions[REM_HDR1].height = 16
            ws_rem.row_dimensions[REM_HDR2].height = 14

            for col_idx, label in enumerate(['S/N', 'ID', 'Name', 'Designation'], 1):
                cl = get_column_letter(col_idx)
                ws_rem.merge_cells(f'{cl}{REM_HDR1}:{cl}{REM_HDR2}')
                c           = ws_rem[f'{cl}{REM_HDR1}']
                c.value     = label
                c.font      = HDR_FONT
                c.fill      = DARK_GREY_FILL
                c.alignment = CENTRE
                c.border    = FULL_BORDER

            for col_offset, d in enumerate(all_dates):
                col_idx = 5 + col_offset
                c1 = ws_rem.cell(row=REM_HDR1, column=col_idx, value=d.strftime('%d/%m/%Y'))
                c1.font = HDR_FONT; c1.fill = DARK_GREY_FILL; c1.alignment = CENTRE; c1.border = FULL_BORDER
                c2 = ws_rem.cell(row=REM_HDR2, column=col_idx, value=d.strftime('%a'))
                c2.font = HDR_FONT; c2.fill = DARK_GREY_FILL; c2.alignment = CENTRE; c2.border = FULL_BORDER

            rem_current_row = REM_DATA_START

            # ── 9. DATA ROWS (2 Excel rows per employee) ──────────────────────────
            current_row = DATA_START

            for row_idx, emp in enumerate(result):
                row_bg  = LIGHT_GREY_FILL if row_idx % 2 == 0 else WHITE_FILL
                top_row = current_row
                bot_row = current_row + 1

                ws.row_dimensions[top_row].height = 14
                ws.row_dimensions[bot_row].height = 14

                # ── Fixed columns: S/N | ID | Name | Designation (merged) ────────
                for col_idx, val in enumerate(
                    [emp.get('S/N', ''), emp.get('ID', ''), emp.get('Name', ''), emp.get('Designation', '')], 1
                ):
                    cl = get_column_letter(col_idx)
                    ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                    c           = ws[f'{cl}{top_row}']
                    c.value     = val
                    c.font      = DATA_FONT
                    c.fill      = row_bg
                    c.alignment = CENTRE
                    c.border    = FULL_BORDER

                # ── Remarks sheet – fixed columns (merged) ────────────────────────
                ws_rem.row_dimensions[rem_current_row].height     = 14
                ws_rem.row_dimensions[rem_current_row + 1].height = 14

                for col_idx, val in enumerate(
                    [emp.get('S/N', ''), emp.get('ID', ''), emp.get('Name', ''), emp.get('Designation', '')], 1
                ):
                    cl = get_column_letter(col_idx)
                    ws_rem.merge_cells(f'{cl}{rem_current_row}:{cl}{rem_current_row + 1}')
                    c           = ws_rem[f'{cl}{rem_current_row}']
                    c.value     = val
                    c.font      = DATA_FONT
                    c.fill      = WHITE_FILL
                    c.alignment = CENTRE
                    c.border    = FULL_BORDER

                # ── Date columns ──────────────────────────────────────────────────
                att_by_date = {a['dd/mm/yyyy']: a for a in emp.get('attendance', [])}

                for col_offset, d in enumerate(all_dates):
                    col_idx = 5 + col_offset
                    cl      = get_column_letter(col_idx)
                    key     = d.strftime('%d/%m/%Y')
                    att     = att_by_date.get(key)

                    # ── Remarks sheet cell ────────────────────────────────────────
                    rem_cl       = get_column_letter(col_idx)
                    remarks_text = ''
                    if att is not None and att.get('is_regularized'):
                        raw_remark = att.get('regularized_data', {}).get('manually_attendance_notes', '')
                        if raw_remark and raw_remark != '-':
                            remarks_text = raw_remark
                    ws_rem.merge_cells(f'{rem_cl}{rem_current_row}:{rem_cl}{rem_current_row + 1}')
                    rc           = ws_rem[f'{rem_cl}{rem_current_row}']
                    rc.value     = remarks_text
                    rc.font      = DATA_FONT
                    rc.fill      = WHITE_FILL
                    rc.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                    rc.border    = FULL_BORDER

                    # No record for this day → blank white merged cell
                    if att is None:
                        ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                        c        = ws[f'{cl}{top_row}']
                        c.value  = ''
                        c.fill   = WHITE_FILL
                        c.border = FULL_BORDER
                        continue

                    st     = att.get('status', '')
                    is_reg = att.get('is_regularized', False)

                    # ── REGULARISED ───────────────────────────────────────────────
                    if is_reg:
                        reg_data  = att.get('regularized_data', {})
                        # The record already holds the approved outcome; the request's
                        # approved status can be blank when only times were regularized.
                        disp_st   = st
                        check_in  = att.get('check-in-time',  '-')
                        check_out = att.get('check-out-time', '-')

                        # Write row to Regularization sheet
                        reg_row  = reg_current_row
                        reg_vals = [
                            emp.get('ID', ''),
                            emp.get('Name', ''),
                            reg_data.get('dd/mm/yyyy', ''),
                            reg_data.get('day', ''),
                            reg_data.get('current_status', ''),
                            reg_data.get('current-check-in-time', '-'),
                            reg_data.get('current-check-out-time', '-'),
                            reg_data.get('requested_check_in_time', '-'),
                            reg_data.get('requested_check_out_time', '-'),
                            reg_data.get('approved_check_in_time', '-'),
                            reg_data.get('approved_check_out_time', '-'),
                            reg_data.get('approved_status', '-'),
                            reg_data.get('reason', '-'),
                            reg_data.get('reviewed_by', '-'),
                            reg_data.get('reviewer_comments', '-'),
                            reg_data.get('manually_attendance_notes', '-'),
                        ]
                        # Alternating fill covers every cell → whole row highlights on navigation
                        reg_row_fill = LIGHT_GREY_FILL if (reg_current_row - REG_DATA_START) % 2 == 0 else WHITE_FILL
                        for ri, val in enumerate(reg_vals, 1):
                            rc           = ws_reg.cell(row=reg_row, column=ri, value=val)
                            rc.font      = DATA_FONT
                            rc.fill      = reg_row_fill
                            rc.alignment = CENTRE
                            rc.border    = FULL_BORDER
                            if ri == 1:                                    # Employee ID → back-link
                                rc.hyperlink = f"#'Monthly Attendance'!A{top_row}"
                                rc.font      = LINK_FONT
                        ws_reg.row_dimensions[reg_row].height = 16
                        reg_current_row += 1

                        # Cell colour follows same rules as normal records (no blue)
                        cell_fill = _status_fill(disp_st)
                        reg_link  = f"#Regularization!{reg_row}:{reg_row}"

                        if disp_st == 'L':                      # Leave → merged "L" + link
                            ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                            c           = ws[f'{cl}{top_row}']
                            c.value     = 'L'
                            c.fill      = cell_fill
                            c.hyperlink = reg_link
                            c.font      = LINK_FONT
                            c.alignment = CENTRE
                            c.border    = FULL_BORDER

                        elif check_in != '-' or check_out != '-':  # Has times → split, both linked
                            tc           = ws.cell(row=top_row, column=col_idx,
                                                   value=check_in if check_in != '-' else '')
                            tc.hyperlink = reg_link
                            tc.font      = LINK_FONT
                            tc.fill      = cell_fill
                            tc.alignment = CENTRE
                            tc.border    = SPLIT_TOP_BDR

                            bc           = ws.cell(row=bot_row, column=col_idx,
                                                   value=check_out if check_out != '-' else '')
                            bc.hyperlink = reg_link
                            bc.font      = LINK_FONT
                            bc.fill      = cell_fill
                            bc.alignment = CENTRE
                            bc.border    = SPLIT_BOT_BDR

                        else:                                   # No times → merged status + link
                            ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                            c           = ws[f'{cl}{top_row}']
                            c.value     = '' if disp_st == 'Late' else disp_st
                            c.fill      = cell_fill
                            c.hyperlink = reg_link
                            c.font      = LINK_FONT
                            c.alignment = CENTRE
                            c.border    = FULL_BORDER

                    # ── NORMAL ────────────────────────────────────────────────────
                    else:
                        check_in  = att.get('check-in-time',  '-')
                        check_out = att.get('check-out-time', '-')

                        if st == 'L':                           # On Leave → merged "L"
                            ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                            c           = ws[f'{cl}{top_row}']
                            c.value     = 'L'
                            c.fill      = LIGHT_GREY_FILL
                            c.font      = DATA_FONT
                            c.alignment = CENTRE
                            c.border    = FULL_BORDER

                        elif check_in == '-' and check_out == '-':  # No times → status-coloured box
                            ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                            c           = ws[f'{cl}{top_row}']
                            c.value     = '' if st == 'Late' else st
                            c.fill      = _status_fill(st)
                            c.font      = DATA_FONT
                            c.alignment = CENTRE
                            c.border    = FULL_BORDER

                        else:                                   # Has times → split cell
                            cell_fill = _status_fill(st)

                            tc           = ws.cell(row=top_row, column=col_idx,
                                                   value=check_in if check_in != '-' else '')
                            tc.font      = DATA_FONT
                            tc.fill      = cell_fill
                            tc.alignment = CENTRE
                            tc.border    = SPLIT_TOP_BDR

                            bc           = ws.cell(row=bot_row, column=col_idx,
                                                   value=check_out if check_out != '-' else '')
                            bc.font      = DATA_FONT
                            bc.fill      = cell_fill
                            bc.alignment = CENTRE
                            bc.border    = SPLIT_BOT_BDR

                # ── Count columns: A (absent days) | L (late days) ────────────────
                statuses = [a.get('status', '') for a in emp.get('attendance', [])]
                for col_idx, val in enumerate([statuses.count('A'), statuses.count('Late')], COUNT_COL_START):
                    cl = get_column_letter(col_idx)
                    ws.merge_cells(f'{cl}{top_row}:{cl}{bot_row}')
                    c           = ws[f'{cl}{top_row}']
                    c.value     = val
                    c.font      = Font(bold=True, size=9)
                    c.fill      = row_bg
                    c.alignment = CENTRE
                    c.border    = FULL_BORDER

                current_row     += 2   
                rem_current_row += 2    

            # ── 10. COLUMN WIDTHS ──────────────────────────────────────────────────
            ws.column_dimensions[get_column_letter(1)].width = 5    # S/N
            ws.column_dimensions[get_column_letter(2)].width = 13   # ID
            ws.column_dimensions[get_column_letter(3)].width = 20   # Name
            ws.column_dimensions[get_column_letter(4)].width = 16   # Designation

            for col_offset in range(num_dates):
                ws.column_dimensions[get_column_letter(5 + col_offset)].width = 11
            ws.column_dimensions[get_column_letter(COUNT_COL_START)].width     = 6   # A
            ws.column_dimensions[get_column_letter(COUNT_COL_START + 1)].width = 6   # L

            reg_widths = [13, 20, 12, 6, 10, 13, 13, 13, 13, 13, 13, 10, 22, 22, 28, 28]
            for col_i, w in enumerate(reg_widths, 1):
                ws_reg.column_dimensions[get_column_letter(col_i)].width = w

            ws_rem.column_dimensions[get_column_letter(1)].width = 5
            ws_rem.column_dimensions[get_column_letter(2)].width = 13
            ws_rem.column_dimensions[get_column_letter(3)].width = 20
            ws_rem.column_dimensions[get_column_letter(4)].width = 16
            for col_offset in range(num_dates):
                ws_rem.column_dimensions[get_column_letter(5 + col_offset)].width = 22  # wider for remarks

            # ── 11. FREEZE PANES ───────────────────────────────────────────────────
            ws.freeze_panes     = f'E{DATA_START}'
            ws_rem.freeze_panes = f'E{REM_DATA_START}'

            # ── 11b. PRINT / PAGE SETUP (fit to one page wide, repeat headers) ─────
            last_col_letter = get_column_letter(TOTAL_COLS)
            main_last_row   = current_row - 1 if result else DATA_START
            rem_last_row    = rem_current_row - 1 if result else REM_DATA_START

            for _ws, _hdr1, _hdr2, _last_row in (
                (ws,     HDR1,     HDR2,     main_last_row),
                (ws_rem, REM_HDR1, REM_HDR2, rem_last_row),
            ):
                _ws.page_setup.orientation = 'landscape'
                _ws.page_setup.paperSize   = _ws.PAPERSIZE_LEGAL
                _ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
                _ws.page_setup.fitToWidth  = 1
                _ws.page_setup.fitToHeight = 0
                _ws.print_title_rows = f'{_hdr1}:{_hdr2}'
                _ws.print_area = f'A1:{last_col_letter}{_last_row}'
                _ws.page_margins = PageMargins(
                    left=0.2, right=0.2, top=0.25, bottom=0.25, header=0.3, footer=0.3
                )

            ws_reg.page_setup.orientation = 'landscape'
            ws_reg.page_setup.paperSize   = ws_reg.PAPERSIZE_LEGAL
            ws_reg.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
            ws_reg.page_setup.fitToWidth  = 1
            ws_reg.page_setup.fitToHeight = 0
            ws_reg.print_title_rows = f'{REG_HDR_ROW}:{REG_HDR_ROW}'

            # ── 12. HTTP RESPONSE ──────────────────────────────────────────────────
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            parts = [company.name.replace(' ', '_')]
            if location:
                parts.append(location.name.replace(' ', '_'))
            if department:
                parts.append(department.name.replace(' ', '_'))
            parts.append(start_date.strftime('%Y_%m'))
            filename = f"{'_'.join(parts)}_attendance.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            wb.save(response)

            self.log_action(
                record_id=str(company.id),
                request=self.request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type':   'company_monthly_excel',
                    'company_id':    str(company.id),
                    'location_id':   location.id   if location   else '',
                    'department_id': department.id if department else '',
                    'file_name':     filename,
                },
            )
            return response, status.HTTP_200_OK

        except Exception as e:
            return (
                {'error': f'Error exporting company monthly attendance excel: {str(e)}'},
                status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    
    def export_company_monthly_calendar_attendance_pdf(self):
        try:
            # ── 1. FETCH ATTENDANCE DATA ─────────────────────────────────────────
            raw = self.export_company_monthly_attendance()
            if isinstance(raw, tuple):          # error tuple returned
                return raw
            if 'error' in raw:
                return raw, status.HTTP_500_INTERNAL_SERVER_ERROR

            result = raw['result']              # list of employee dicts

            # ── 2. RE-FETCH REQUEST PARAMS ───────────────────────────────────────
            date_str      = self.request.query_params.get('date')
            company_id    = self.request.query_params.get('company_id')
            location_id   = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')

            if not all([date_str, company_id]):
                return {'error': 'Required parameters missing'}, status.HTTP_400_BAD_REQUEST

            # parse date
            if len(date_str) == 7:
                target_date = datetime.strptime(date_str, '%Y-%m').date().replace(day=1)
            else:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()

            year, month_num = target_date.year, target_date.month
            start_date = date(year, month_num, 1)
            end_date   = (
                date(year + 1, 1, 1) if month_num == 12
                else date(year, month_num + 1, 1)
            ) - timedelta(days=1)

            PrivateUserData.can_action(self.request, company_id)

            company    = Company.objects.get(id=company_id)
            location   = (
                CompanyLocation.objects.get(id=location_id, company=company)
                if location_id else None
            )
            department = (
                CompanyDepartment.objects.get(id=department_id, company=company)
                if department_id else None
            )

            # all calendar days in the chosen month
            all_dates  = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
            num_dates  = len(all_dates)

            # ── 3. PDF DOCUMENT SETUP ────────────────────────────────────────────
            buffer = BytesIO()
            doc    = SimpleDocTemplate(
                buffer,
                pagesize=landscape(A4),
                rightMargin=0.30 * inch,
                leftMargin=0.30 * inch,
                topMargin=0.20 * inch,
                bottomMargin=0.65 * inch,
            )

            styles = getSampleStyleSheet()
            story  = []

            # ── 4. COLOUR PALETTE ────────────────────────────────────────────────
            C_DARK_GREY  = colors.white   # header row bg
            C_LIGHT_GREY = colors.Color(0.91, 0.91, 0.91)   # odd data rows
            C_WHITE      = colors.white                      # even data rows
            C_YELLOW     = colors.Color(1.00, 0.94, 0.40)   # Late
            C_RED        = colors.Color(1.00, 0.65, 0.65)   # Absent
            C_GRID       = colors.Color(0.55, 0.55, 0.55)   # grid lines

            # ── 5. PARAGRAPH STYLES ──────────────────────────────────────────────
            def _ps(name, font='Helvetica', size=6, align=1, leading=None,
                    color=colors.black, bold=False):
                return ParagraphStyle(
                    name,
                    fontName='Helvetica-Bold' if bold else font,
                    fontSize=size,
                    alignment=align,
                    leading=leading or (size + 1.5),
                    textColor=color,
                    wordWrap='CJK',
                )

            hdr_fix_s  = _ps('HF',  size=6.5, color=colors.black, bold=True)  # fixed-col headers
            hdr_date_s = _ps('HD',  size=4.5, color=colors.black, bold=True)  # date-col headers
            fix_s      = _ps('Fx',  size=6,   align=1)                        # fixed-col data
            desig_s    = _ps('Dg',  size=5.5, align=1)                        # designation (wrappable)
            tim_s      = _ps('Tm',  size=4,   align=1)                        # time inside split cell
            reg_s      = _ps('Rg',  size=5.5, align=1, bold=True)             # regularised status

            title_s    = _ps('Tt',  size=13,  align=1, bold=True, leading=16)
            sub_s      = _ps('Sb',  size=9,   align=1, leading=11)
            info_s     = _ps('If',  size=7,   align=1, leading=8.5)

            # ── 6. PAGE HEADER TABLE (logo | title | nexora) ─────────────────────
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=72, height=72)
            else:
                logo = Spacer(72, 72)

            nexora_logo = NumberedCanvas.get_nexora_logo()   # static method on your canvas class

            loc_label  = location.name   if location   else 'All Locations'
            dept_label = department.name if department else 'All Departments'

            center_inner = Table(
                [
                    [Paragraph(company.name.upper(), title_s)],
                    [Paragraph(f"Monthly Attendance Report – {start_date.strftime('%B %Y')}", sub_s)],
                    [Paragraph(
                        f"Period: {start_date.strftime('%d %b %Y')} – {end_date.strftime('%d %b %Y')}"
                        f"&nbsp;&nbsp;|&nbsp;&nbsp;Location: {loc_label}"
                        f"&nbsp;&nbsp;|&nbsp;&nbsp;Department: {dept_label}",
                        info_s,
                    )],
                ],
                colWidths=[doc.width - 180],
            )
            center_inner.setStyle(TableStyle([
                ('ALIGN',         (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING',    (0, 0), (-1, -1), 2),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('LEFTPADDING',   (0, 0), (-1, -1), 0),
                ('RIGHTPADDING',  (0, 0), (-1, -1), 0),
            ]))

            header_tbl = Table(
                [[logo, center_inner, nexora_logo]],
                colWidths=[80, doc.width - 160, 80],
                rowHeights=[82],
            )
            header_tbl.setStyle(TableStyle([
                ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN',         (0, 0), (0, 0),   'LEFT'),
                ('ALIGN',         (1, 0), (1, 0),   'CENTER'),
                ('ALIGN',         (2, 0), (2, 0),   'RIGHT'),
                ('LEFTPADDING',   (0, 0), (-1, -1), 0),
                ('RIGHTPADDING',  (0, 0), (-1, -1), 0),
                ('TOPPADDING',    (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            story.append(header_tbl)
            story.append(Spacer(1, 6))

            # ── 7. COLUMN WIDTH CALCULATIONS ────────────────────────────────────
            #  Fixed columns: SL | ID | Name | Designation
            FIXED_WIDTHS = [0.27*inch, 0.54*inch, 0.90*inch, 0.80*inch]
            fixed_total  = sum(FIXED_WIDTHS)
            #  Trailing count columns: A (absent days) | L (late days)
            COUNT_WIDTHS = [0.25*inch, 0.25*inch]
            count_total  = sum(COUNT_WIDTHS)
            # Each date column gets equal share of whatever is left; minimum 0.26"
            date_col_w   = max((doc.width - fixed_total - count_total) / num_dates, 0.26 * inch)
            col_widths   = FIXED_WIDTHS + [date_col_w] * num_dates + COUNT_WIDTHS

            # ── 8. BUILD TABLE HEADER ROW ────────────────────────────────────────
            header_row = [
                Paragraph('S/N',         hdr_fix_s),
                Paragraph('ID',          hdr_fix_s),
                Paragraph('Name',        hdr_fix_s),
                Paragraph('Designation', hdr_fix_s),
            ]
            for d in all_dates:
                # "01/05\n2025\nMon" – three tight lines
                header_row.append(
                    Paragraph(
                        f"{d.strftime('%d/%m')}<br/>{d.year}<br/>{d.strftime('%a')}",
                        hdr_date_s,
                    )
                )
            header_row += [Paragraph('A', hdr_fix_s), Paragraph('L', hdr_fix_s)]

            table_data = [header_row]

            # ── 9. HELPER – SPLIT CELL (check-in / check-out) ────────────────────
            def _split_cell(check_in: str, check_out: str) -> Table:
                """
                Returns a nested 2-row table that divides the outer cell
                horizontally: top half = check-in time, bottom half = check-out time,
                separated by a thin grey rule.
                """
                top_text    = '' if check_in  == '-' else check_in
                bottom_text = '' if check_out == '-' else check_out
                inner = Table(
                    [[Paragraph(top_text,    tim_s)],
                    [Paragraph(bottom_text, tim_s)]],
                    colWidths=[date_col_w - 2],   # 1 pt padding on each side
                )
                inner.setStyle(TableStyle([
                    ('ALIGN',         (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING',    (0, 0), (-1, -1), 0),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                    ('LEFTPADDING',   (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING',  (0, 0), (-1, -1), 0),
                    # thin dividing line between check-in and check-out rows
                    ('LINEBELOW',     (0, 0), (-1, 0), 0.5, colors.Color(0.5, 0.5, 0.5)),
                ]))
                return inner

            # ── 10. TABLE STYLE COMMANDS (global) ────────────────────────────────
            cmd = [
                # header row
                ('BACKGROUND', (0, 0),  (-1, 0),  C_DARK_GREY),
                ('TEXTCOLOR',  (0, 0),  (-1, 0),  colors.black),
                ('ALIGN',      (0, 0),  (-1, 0),  'CENTER'),
                ('VALIGN',     (0, 0),  (-1, 0),  'MIDDLE'),
                # full grid
                ('GRID',         (0, 0), (-1, -1), 0.5, C_GRID),
                # tight padding everywhere
                ('LEFTPADDING',  (0, 0), (-1, -1), 1),
                ('RIGHTPADDING', (0, 0), (-1, -1), 1),
                ('TOPPADDING',   (0, 0), (-1, -1), 1),
                ('BOTTOMPADDING',(0, 0), (-1, -1), 1),
                # fixed-col data: centred, middle-aligned
                ('ALIGN',  (0, 1), (3, -1), 'CENTER'),
                ('VALIGN', (0, 1), (3, -1), 'MIDDLE'),
                # date-col data: centred, middle-aligned
                ('ALIGN',  (4, 1), (-1, -1), 'CENTER'),
                ('VALIGN', (4, 1), (-1, -1), 'MIDDLE'),
            ]

            # ── 11. BUILD DATA ROWS ───────────────────────────────────────────────
            for row_idx, emp in enumerate(result):
                data_row_num = row_idx + 1          # row 0 = header
                row_bg       = C_LIGHT_GREY if row_idx % 2 == 0 else C_WHITE

                # alternating background on the four fixed columns
                cmd.append(('BACKGROUND', (0, data_row_num), (3, data_row_num), row_bg))

                # build a date → attendance lookup for this employee
                att_by_date: dict = {a['dd/mm/yyyy']: a for a in emp.get('attendance', [])}

                row = [
                    Paragraph(str(emp.get('S/N',         '')), fix_s),
                    Paragraph(str(emp.get('ID',          '')), fix_s),
                    Paragraph(str(emp.get('Name',        '')), fix_s),
                    Paragraph(str(emp.get('Designation', '')), desig_s),
                ]

                for col_offset, d in enumerate(all_dates):
                    col_num = 4 + col_offset
                    key     = d.strftime('%d/%m/%Y')
                    att     = att_by_date.get(key)

                    # ── no record for this date ──────────────────────────────────
                    if att is None:
                        row.append('')
                        cmd.append(('BACKGROUND',
                                    (col_num, data_row_num),
                                    (col_num, data_row_num), C_WHITE))
                        continue

                    st     = att.get('status', '')           # e.g. 'P', 'A', 'L', 'H' …

                    # Regularized records render like any other: the record already
                    # holds the approved status and check-in/check-out times.
                    check_in  = att.get('check-in-time',  '-')
                    check_out = att.get('check-out-time', '-')

                    if st == 'L':                               # On Leave → just show "L"
                        row.append(Paragraph('L', reg_s))
                        cmd.append(('BACKGROUND',
                                    (col_num, data_row_num),
                                    (col_num, data_row_num), C_LIGHT_GREY))

                    elif check_in == '-' and check_out == '-':  # No times → status-coloured box
                        if st == 'Late':                        # Late → yellow empty box
                            row.append('')
                            cmd.append(('BACKGROUND',
                                        (col_num, data_row_num),
                                        (col_num, data_row_num), C_YELLOW))
                        else:                                   # Absent or other → show status initial
                            cell_color = C_RED if st == 'A' else row_bg
                            row.append(Paragraph(st, reg_s))
                            cmd.append(('BACKGROUND',
                                        (col_num, data_row_num),
                                        (col_num, data_row_num), cell_color))

                    else:                                       # Has times → split cell
                        row.append(_split_cell(check_in, check_out))
                        cell_color = (
                            C_YELLOW if st == 'Late' else
                            C_RED    if st == 'A'    else
                            C_WHITE
                        )
                        cmd.append(('BACKGROUND',
                                    (col_num, data_row_num),
                                    (col_num, data_row_num), cell_color))

                # trailing count columns: A (absent days) | L (late days)
                statuses = [a.get('status', '') for a in emp.get('attendance', [])]
                row += [Paragraph(str(statuses.count('A')), reg_s),
                        Paragraph(str(statuses.count('Late')), reg_s)]
                cmd.append(('BACKGROUND', (-2, data_row_num), (-1, data_row_num), row_bg))

                table_data.append(row)

            # ── 12. ASSEMBLE & STYLE THE TABLE ───────────────────────────────────
            main_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            main_table.setStyle(TableStyle(cmd))
            story.append(main_table)

            # ── 13. BUILD PDF ─────────────────────────────────────────────────────
            doc.build(
                story,
                canvasmaker=lambda *a, **kw: NumberedCanvas(*a, request=self.request, **kw),
            )

            # ── 14. HTTP RESPONSE ─────────────────────────────────────────────────
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')

            name_parts = [company.name.replace(' ', '_')]
            if location:
                name_parts.append(location.name.replace(' ', '_'))
            if department:
                name_parts.append(department.name.replace(' ', '_'))
            name_parts.append(start_date.strftime('%Y_%m'))
            filename = f"{'_'.join(name_parts)}_attendance_report.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'

            self.log_action(
                record_id=str(company.id),
                request=self.request,
                action='READ',
                model_name='AttendanceRecord',
                changes={
                    'report_type':   'company_monthly_pdf',
                    'company_id':    str(company.id),
                    'location_id':   location.id   if location   else '',
                    'department_id': department.id if department else '',
                    'file_name':     filename,
                },
            )

            return response, status.HTTP_200_OK

        except Exception as e:
            return (
                {'error': f'Error exporting company monthly attendance pdf: {str(e)}'},
                status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def export_employee_custom_range_attendance(self):
        try:

            # Get parameters
            employee_id = self.request.query_params.get('employee_id')
            start_date_str = self.request.query_params.get('start_date')
            end_date_str = self.request.query_params.get('end_date')
            company_id = self.request.query_params.get('company_id')
            
            # Validate required parameters
            if not all([employee_id, start_date_str, end_date_str, company_id]):
                raise Exception("employee_id, start_date, end_date, and company_id are required.")
            
            # Parse dates
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                raise Exception("Invalid date format. Use YYYY-MM-DD.")
            
            # Validate date range
            if start_date > end_date:
                raise Exception("start_date must be before or equal to end_date.")
            
            # Limit date range
            if (end_date - start_date).days > 365:
                raise Exception("Date range cannot exceed 365 days.")
            
            # Verify company exists
            try:
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                raise Exception("Company does not exist.")
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company',
                    'employee_working_location'
                ).get(employee_id=employee_id, employee_company=company)
            except EmployeeBasicInformation.DoesNotExist:
                raise Exception("Employee does not exist.")
            
            # Get location from employee's working location
            location = employee.employee_working_location
            if not location:
                raise Exception("Employee does not have a working location assigned.")
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                raise Exception("Attendance settings not found for this company.")
            
             # Get attendance records for the date range
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('date')
            # One prefetch for the whole range: the loop below looked the record up
            # with `attendance_records.filter(date=...)`, and `attendance_records` is a
            # lazy queryset, so that re-issued a SELECT for every day. The pending-leave
            # and pending-regularization markers were two more queries per day.
            ctx = ReportContext(company, [employee], start_date, end_date)


            # Process each day in the date range
            detailed_records = []
            total_worked_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            total_late_hours = 0
            
            # Track different types of days
            working_days_count = 0
            holiday_days = []

            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = ctx.record_for(employee, current_date)
                is_holiday = attendance_record and attendance_record.status == 'holiday'
            
                if attendance_record and attendance_record.status not in ['holiday']:
                    working_days_count += 1
                
                # Track holiday and weekend days
                if is_holiday:
                    holiday_days.append({
                        'date': current_date.strftime('%Y-%m-%d'),
                        'name': 'Holiday'
                    })
                
                if attendance_record:
                    # Calculate worked hours
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    late_minutes = attendance_record.late_minutes or 0
                    late_hours = late_minutes / 60
                    
                    # Add to totals
                    total_worked_hours += worked_hours
                    total_regular_hours += regular_hours
                    total_overtime_hours += overtime_hours
                    total_late_hours += late_hours
                    
                    # Fetch punch data if strict_attendance is enabled
                    all_punches = []    
                    record_data = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday':current_date.strftime('%a'),
                        'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        'worked_hours': worked_hours,
                        'regular_hours': regular_hours,
                        'overtime_hours': overtime_hours,
                        'late_minutes': late_minutes,
                        'late_hours': late_hours,
                        'status': attendance_record.status,
                        'pending_markers': ctx.pending_markers(employee, current_date),
                        'is_holiday': is_holiday,
                        'notes': attendance_record.notes or '',
                        'check_in_location': attendance_record.check_in_location or '-',
                        'check_out_location': attendance_record.check_out_location or '-',
                        'punch_data': ' | '.join(all_punches) if all_punches else 'No punch data',
                        'total_punches': len(all_punches)
                    }
                else:
                    record_data = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday':current_date.strftime('%a'),
                        'clock_in': '--:--:--',
                        'clock_out': '--:--:--',
                        'worked_hours': 0,
                        'regular_hours': 0,
                        'overtime_hours': 0,
                        'late_minutes': 0,
                        'late_hours': 0,
                        'status': 'no record',
                        'pending_markers': ctx.pending_markers(employee, current_date),
                        'is_holiday': is_holiday,
                        'notes':'no record',
                        'check_in_location': '-',
                        'check_out_location': '-',
                        'punch_data': '-',
                        'total_punches': 0
                    }

                detailed_records.append(record_data)
                current_date += timedelta(days=1)

            total_days = (end_date - start_date).days + 1
            present_days = attendance_records.filter(status='present').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half_day').count()
            on_leave_days = attendance_records.filter(status__in=['on_leave','exchanged_leave']).count()
            holiday_days_count = attendance_records.filter(status='holiday').count()
            total_present_days = present_days + late_days + half_days + on_leave_days
            attendance_percentage = rate_or_zero(attendance_rate(
                present=present_days, late=late_days, half_day=half_days,
                on_leave=on_leave_days, exchanged_leave=0,
                working_days=working_days_count,
            ))

            return {
                'company': company,
                'employee': employee,
                'total_days': total_days,
                'start_date': start_date,
                'end_date': end_date,
                'location': location,
                'working_days_count': working_days_count,
                'holiday_days': holiday_days_count,
                'present_days': present_days,
                'absent_days': absent_days,
                'late_days': late_days,
                'half_days': half_days,
                'on_leave_days': on_leave_days,
                'attendance_percentage': attendance_percentage,
                'detailed_records': detailed_records,
                'total_worked_hours': total_worked_hours,
                'total_regular_hours': total_regular_hours,
                'total_overtime_hours': total_overtime_hours,
                'total_late_hours': total_late_hours

            }
    
        except Exception as e:
            return {'error':f'Error exporting employee custom range attendance: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
        
    def export_employee_custom_range_attendance_excel(self):
        try:
            result = self.export_employee_custom_range_attendance()
            if isinstance(result, tuple):
                return result
            employee = result['employee']
            company = result['company']
            total_days = result['total_days']
            start_date = result['start_date']
            end_date = result['end_date']
            location = result['location']
            working_days_count = result['working_days_count']
            present_days = result['present_days']
            absent_days = result['absent_days']
            late_days = result['late_days']
            half_days = result['half_days']
            on_leave_days = result['on_leave_days']
            holiday_days = result['holiday_days']
            attendance_percentage = result['attendance_percentage']
            detailed_records = result['detailed_records']
            total_worked_hours = result['total_worked_hours']
            total_regular_hours = result['total_regular_hours']
            total_overtime_hours = result['total_overtime_hours']
            total_late_hours = result['total_late_hours']
            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = f"Custom Range Report - {employee.employee_first_name}"
            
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
            columns_count = 14
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = f"CUSTOM RANGE ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Employee details
            employee_info = [
                ['Employee ID:', employee.employee_id, 'Department:', employee.employee_department.name if employee.employee_department else '-'],
                ['Employee Name:', employee.employee_full_name(), 'Location:', location.name],
                ['Designation:', employee.employee_designation.title if employee.employee_designation else '-', 'Date Range:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['', '', 'Total Days:', total_days]
            ]
            
            for info_row in employee_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:
                        cell.font = info_font
                row += 1
            
            # Summary Section
            row += 1
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = "ATTENDANCE SUMMARY"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            
            row += 1
            summary_data = [
                ['Total Days:', total_days, 'Working Days:', working_days_count],
                ['Present Days:', present_days, 'Absent Days:', absent_days],
                ['Late Days:', late_days, 'Half Days:', half_days],
                ['Leave Days:', on_leave_days, 'Attendance ((P + L + Half + Leave)/ Working Days) %:', f"{attendance_percentage:.1f}%"],
                ['Holidays:', holiday_days],
                ['Total Hours:', self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints", 'Overtime Hours:', self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints"],
                ['Regular Hours:', self.format_hours_minutes(total_regular_hours) if total_regular_hours else "0 hrs 0 mints", 'Total Late Hours:', self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints"]
            ]
            
            for summary_row in summary_data:
                for col, value in enumerate(summary_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:
                        cell.font = info_font
                row += 1
            
            # Daily Attendance Table
            row += 2
            headers = ['SL no.','Date', 'Day', 'Check In', 'Check Out', 'Work Hours', 'Regular Hours', 'Overtime', 'Late Mins', 'Late Hours', 'Status', 'In Location', 'Out Location', 'Notes']
            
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
                    self.format_hours_minutes(record['worked_hours']) if record['worked_hours'] else "0 hrs 0 mints",
                    self.format_hours_minutes(record['regular_hours']) if record['regular_hours'] else "0 hrs 0 mints",
                    self.format_hours_minutes(record['overtime_hours']) if record['overtime_hours'] else "0 hrs 0 mints",
                    record['late_minutes'],
                    self.format_hours_minutes(record['late_hours']) if record['late_hours'] else "0 hrs 0 mints",
                    self.build_status_cell_text(record['pending_markers'], record['status'].upper()),
                    record['check_in_location'],
                    record['check_out_location'],
                    record['notes']
                ]
                
                for col, value in enumerate(data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    
                    notes_col = 14
                    punch_data_col = None
                    
                    if col == notes_col:
                        cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                    elif col == punch_data_col:
                        cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                    elif col == 11 and record['pending_markers']:
                        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                    else:
                        cell.alignment = center_alignment
                
                # Color coding
                status_ = record['status']
                for c in range(1, len(headers) + 1):
                    if c == 11 or c == 4 or c ==5:  # Status, Check In, Check Out columns
                        ws.cell(row=row, column=c).fill = PatternFill(start_color=STATUS_COLORS_EXCEL[status_], end_color=STATUS_COLORS_EXCEL[status_], fill_type="solid")            
                ws.row_dimensions[row].height = 30
                row += 1
            
            # Create HTTP response
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{employee.employee_id}_{location.name}_{start_date.strftime("%Y_%m_%d")}_to_{end_date.strftime("%Y_%m_%d")}_Attendance_Report.xlsx"'
            wb.save(response)
            
            # Log the report generation
            self.log_action(
                record_id=str(employee.employee_id),
                request=self.request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_custom_range_excel',
                    'employee_id': str(employee.employee_id),
                    'company_id': str(company.id),
                    'location_id': str(location.id) if location else '',
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'file_name': f"{employee.employee_id}_{location.name}_{start_date.strftime('%Y_%m_%d')}_to_{end_date.strftime('%Y_%m_%d')}_Attendance_Report.xlsx"
                }
            )
            return response, status.HTTP_200_OK
        
        except Exception as e:
            return {'error':f'Error exporting employee custom range attendance excel: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def export_employee_custom_range_attendance_pdf(self):
        try:
            result = self.export_employee_custom_range_attendance()
            if isinstance(result, tuple):
                return result
            employee = result['employee']
            company = result['company']
            total_days = result['total_days']
            start_date = result['start_date']
            end_date = result['end_date']
            location = result['location']
            working_days_count = result['working_days_count']
            present_days = result['present_days']
            absent_days = result['absent_days']
            late_days = result['late_days']
            half_days = result['half_days']
            on_leave_days = result['on_leave_days']
            holiday_days = result['holiday_days']
            attendance_percentage = result['attendance_percentage']
            detailed_records = result['detailed_records']
            total_worked_hours = result['total_worked_hours']
            total_regular_hours = result['total_regular_hours']
            total_overtime_hours = result['total_overtime_hours']
            total_late_hours = result['total_late_hours']


            # Generate PDF
            buffer = BytesIO()
            doc = SimpleDocTemplate(
                buffer,
                pagesize=A4,
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.1*inch,
                bottomMargin=0.7*inch
            )
            
            elements = []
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
            
            text_style = ParagraphStyle(
                'TextStyle',
                parent=styles['Normal'],
                fontSize=6,
                alignment=1,
                wordWrap='CJK'
            )

            # Remarks style for text wrapping
            remarks_style = ParagraphStyle(
                'RemarksStyle',
                parent=styles['Normal'],
                fontSize=6,
                alignment=0,
                wordWrap='CJK'
            )

            # Prepare logo
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=100, height=100)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            # Title text
            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            sub_heading = Paragraph(f"Employee Attendance Report<br/>{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}", subtitle_style)
            nexora_logo = NumberedCanvas.get_nexora_logo()

            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )

            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            elements.append(header_table)
            elements.append(Spacer(1, 5))
            elements.append(sub_heading)
            elements.append(Spacer(1, 5))
            
            # Employee Information
            emp_info_data = [
                ['Employee ID:', employee.employee_id],
                ['Name:', employee.employee_full_name()],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Designation:', employee.employee_designation.title if employee.employee_designation else 'N/A'],
                ['Location:', location.name],
                ['Company:', company.name]
            ]
            
            emp_table = Table(emp_info_data, colWidths=[2*inch, 3*inch])
            emp_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            
            elements.append(emp_table)
            elements.append(Spacer(1, 10))
            
            # Daily Attendance Table
            attendance_data = [['Date', 'Day', 'Check In', 'Check Out', 'Worked Hours', 'Late Hrs', 'Status', 'Remarks']]
            for record in detailed_records:
                # Append data for ALL dates
                attendance_data.append([
                    Paragraph(record['date'], text_style),
                    Paragraph(record['weekday'], text_style),
                    Paragraph(record['clock_in'], text_style),
                    Paragraph(record['clock_out'], text_style),
                    Paragraph(str(record['worked_hours']), text_style),
                    Paragraph(str(record['late_hours']), text_style),
                    Paragraph(self.build_status_paragraph_text(record['pending_markers'], record['status']), text_style),
                    Paragraph(record['notes'], remarks_style)
                ])
            # Summary Information with formatted hours
            summary_data = [
                ['Total Days:', str(total_days)],
                ['Working Days:', str(working_days_count)],
                ['Present Days:', str(present_days)],
                ['Absent Days:', str(absent_days)],
                ['Late Days:', str(late_days)],
                ['Holidays:', holiday_days],
                ['Leave Days:', on_leave_days],
                ['Total Worked Hours:',total_worked_hours],
                ['Total Late Hours:', total_late_hours]
            ]
            
            summary_table = Table(summary_data, colWidths=[2*inch, 1.5*inch])
            summary_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            
            elements.append(summary_table)
            elements.append(Spacer(1, 10))
            
            # Create attendance table with adjusted column widths for wrapped text
            attendance_table = Table(attendance_data, colWidths=[0.75*inch, 0.65*inch, 0.65*inch, 0.65*inch, 0.55*inch, 0.55*inch, 0.7*inch, 1.8*inch], repeatRows=1)
            
            # Base table style
            table_style = [
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 6),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (7, 1), (7, -1), 'LEFT'),
            ]
            
            # Apply color coding based on status
            for i in range(1, len(attendance_data)):  # Skip header
                # Use the raw status from the source record (display text may carry pending markers)
                status_text = detailed_records[i - 1]['status'].lower()

                late_hrs_para = attendance_data[i][5]
                if hasattr(late_hrs_para, 'text'):
                    late_hrs_text = late_hrs_para.text
                else:
                    late_hrs_text = str(late_hrs_para)
                
                # Convert late hours text to float for comparison
                try:
                    late_hrs_value = 0
                    if late_hrs_text and late_hrs_text != "0h 0m":
                        import re
                        hours_match = re.search(r'(\d+)h', late_hrs_text)
                        mins_match = re.search(r'(\d+)m', late_hrs_text)
                        if hours_match:
                            late_hrs_value += int(hours_match.group(1))
                        if mins_match:
                            late_hrs_value += int(mins_match.group(1)) / 60
                except:
                    late_hrs_value = 0
                
                table_style.extend([
                    ('BACKGROUND', (2, i), (2, i),STATUS_COLORS_PDF[status_text]),
                    ('TEXTCOLOR',  (2, i), (2, i), colors.black),
                    ('BACKGROUND', (3, i), (3, i),STATUS_COLORS_PDF[status_text]),
                    ('TEXTCOLOR',  (3, i), (3, i), colors.black),
                    ('BACKGROUND', (6, i), (6, i),STATUS_COLORS_PDF[status_text]),
                    ('TEXTCOLOR',  (6, i), (6, i), colors.black),
                ])
            
            attendance_table.setStyle(TableStyle(table_style))
            elements.append(attendance_table)
            
            # Build PDF
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
            
            # Create HTTP response
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="Attendance_Report_{employee.employee_id}_{location.name}_{start_date.strftime("%Y-%m-%d")}_{end_date.strftime("%Y-%m-%d")}.pdf"'
            
            # Log the PDF generation
            self.log_action(
                request=self.request,
                record_id=str(employee.employee_id),
                action='PDF_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_custom_range_pdf',
                    'employee_id': str(employee.employee_id),
                    'company_id':str(company.id),
                    'location_id': str(location.id) if location else ''
                }
            )
            
            return response, status.HTTP_200_OK
        except Exception as e:
            return {'error':f'Error exporting employee custom range attendance pdf: {str(e)}'}, status.HTTP_500_INTERNAL_SERVER_ERROR
    
    def filter_employee_for_month(self,start_date,end_date,employee_queryset):
        """
        Employees still employed at any point from ``start_date`` onwards. An exit date
        is the first day gone, so leaving on ``start_date`` itself means not employed.

        Expressed in SQL rather than by pulling the whole employee table into Python
        and filtering it there. ``employee_inactive_date`` is included here but not in
        the ORM-level ``filter_employee_for_date_range``, so the two are not
        interchangeable - this keeps its own condition.
        """
        return employee_queryset.filter(
            Q(employee_termination_date__isnull=True) | Q(employee_termination_date__gt=start_date),
            Q(employee_retired_date__isnull=True) | Q(employee_retired_date__gt=start_date),
            Q(employee_resigned_date__isnull=True) | Q(employee_resigned_date__gt=start_date),
            Q(employee_inactive_date__isnull=True) | Q(employee_inactive_date__gt=start_date),
        )
    
    def filter_employee_for_daily(self, target_date, employee_queryset):
        """Employees still employed on ``target_date``. SQL, not a Python scan."""
        return employee_queryset.filter(
            Q(employee_termination_date__isnull=True) | Q(employee_termination_date__gt=target_date),
            Q(employee_retired_date__isnull=True) | Q(employee_retired_date__gt=target_date),
            Q(employee_resigned_date__isnull=True) | Q(employee_resigned_date__gt=target_date),
            Q(employee_inactive_date__isnull=True) | Q(employee_inactive_date__gt=target_date),
        )
    
    def export_company_custom_range_excel(self):
        try:
            start_date_str = self.request.query_params.get('start_date')
            end_date_str = self.request.query_params.get('end_date')
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')

            if not all([start_date_str, end_date_str, company_id]):
                return {'detail': 'start_date, end_date, and company_id are required.'}, status.HTTP_400_BAD_REQUEST

            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return {'detail': 'Invalid date format. Use YYYY-MM-DD.'}, status.HTTP_400_BAD_REQUEST

            if start_date > end_date:
                return {'detail': 'start_date must be before or equal to end_date.'}, status.HTTP_400_BAD_REQUEST

            if (end_date - start_date).days > 90:
                return {'detail': 'Date range cannot exceed 90 days for Excel reports.'}, status.HTTP_400_BAD_REQUEST

            try:
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'detail': f'Company with ID {company_id} not found.'}, status.HTTP_404_NOT_FOUND

            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return {'detail': f'Location with ID {location_id} not found for this company.'}, status.HTTP_404_NOT_FOUND

            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return {'detail': f'Department with ID {department_id} not found for this company.'}, status.HTTP_404_NOT_FOUND

            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return {'detail': 'Attendance settings not found for this company.'}, status.HTTP_400_BAD_REQUEST

            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status__in=['Active', 'On Leave', 'Resigned', 'Terminated', 'Retired'],
                employee_joining_date__lte=end_date,
            ).select_related('employee_department', 'employee_designation', 'employee_working_location')

            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            locations = PrivateUserData._get_user_company_and_location(self.request)[1]
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)

            employee_queryset = employee_queryset.order_by('employee_id')
            employee_queryset = self.filter_employee_for_date_range(start_date, end_date, employee_queryset)

            if not employee_queryset.exists():
                return {'detail': 'No active employees found with the specified criteria.'}, status.HTTP_404_NOT_FOUND

            wb = Workbook()
            ws_summary = wb.active
            ws_summary.title = "Attendance Summary"
            ws_detailed = wb.create_sheet(title="Daily Details")

            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'), right=Side(style='thin'),
                top=Side(style='thin'), bottom=Side(style='thin')
            )

            total_days = (end_date - start_date).days + 1

            row = 1
            ws_summary.merge_cells(f'A{row}:R{row}')
            cell = ws_summary[f'A{row}']
            cell.value = f"CUSTOM RANGE ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment

            row += 2
            report_info = [
                ['Company:', company.name, 'Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['Location:', location.name if location else 'All Locations', 'Total Days:', total_days],
                ['Department:', department.name if department else 'All Departments', '', '']
            ]
            for info_row in report_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws_summary.cell(row=row, column=col, value=value)
                    if col % 2 == 1:
                        cell.font = info_font
                row += 1

            row += 2
            summary_headers = [
                'SL no.', 'Employee ID', 'Employee Name', 'Department', 'Designation', 'Location',
                'Working Days', 'Present', 'Absent', 'Late', 'Late Hours', 'Half Day', 'On Leave',
                'Total Hours', 'Regular Hours', 'Overtime', 'Attendance %', 'Status'
            ]
            for col, header in enumerate(summary_headers, 1):
                cell = ws_summary.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            row += 1

            company_totals = {
                'total_employees': 0, 'total_present': 0, 'total_absent': 0,
                'total_late': 0, 'total_late_hours': 0, 'total_half_day': 0,
                'total_on_leave': 0, 'total_worked_hours': 0,
                'total_regular_hours': 0, 'total_overtime_hours': 0, 'total_working_days': 0
            }

            # One prefetch for the whole report. This method ran two loops over the
            # same employees: the summary loop below cost eight queries per employee,
            # and the detail loop after it cost three per employee-day - one for the
            # record and two for the pending-leave / pending-regularization markers.
            employee_list = list(employee_queryset)
            ctx = ReportContext(company, employee_list, start_date, end_date)
            company_tz_info = pytz.timezone(attendance_settings.time_zone)

            for index, employee in enumerate(employee_list, start=1):
                company_totals['total_employees'] += 1

                stats = ctx.summary_for(employee)
                working_days_count = stats['working_days']
                total_late_hours = stats['total_late_hours']
                present_days = stats['present']
                absent_days = stats['absent']
                late_days = stats['late']
                half_days = stats['half_day']
                on_leave_days = stats['on_leave']
                total_worked_hours = stats['total_worked_hours']
                total_overtime_hours = stats['total_overtime_hours']
                total_regular_hours = stats['total_regular_hours']

                attendance_percentage = rate_or_zero(attendance_rate(
                    present=present_days, late=late_days, half_day=half_days,
                    on_leave=on_leave_days, exchanged_leave=0,
                    working_days=working_days_count,
                ))

                if attendance_percentage >= 95:
                    att_status = "Excellent"
                elif attendance_percentage >= 85:
                    att_status = "Good"
                elif attendance_percentage >= 75:
                    att_status = "Average"
                else:
                    att_status = "Poor"

                company_totals['total_present'] += present_days
                company_totals['total_absent'] += absent_days
                company_totals['total_late'] += late_days
                company_totals['total_late_hours'] += total_late_hours
                company_totals['total_half_day'] += half_days
                company_totals['total_on_leave'] += on_leave_days
                company_totals['total_worked_hours'] += total_worked_hours
                company_totals['total_regular_hours'] += total_regular_hours
                company_totals['total_overtime_hours'] += total_overtime_hours
                company_totals['total_working_days'] += working_days_count

                summary_data = [
                    index, employee.employee_id, employee.employee_full_name(),
                    employee.employee_department.name if employee.employee_department else 'N/A',
                    employee.employee_designation.title if employee.employee_designation else 'N/A',
                    employee.employee_working_location.name if employee.employee_working_location else 'N/A',
                    working_days_count, present_days, absent_days, late_days,
                    self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints",
                    half_days, on_leave_days,
                    self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints",
                    self.format_hours_minutes(total_regular_hours) if total_regular_hours else "0 hrs 0 mints",
                    self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints",
                    f"{attendance_percentage:.1f}%", att_status
                ]

                for col, value in enumerate(summary_data, 1):
                    cell = ws_summary.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    if col == 17:
                        if attendance_percentage >= 95:
                            cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                        elif attendance_percentage >= 85:
                            cell.fill = PatternFill(start_color="FFFF99", end_color="FFFF99", fill_type="solid")
                        elif attendance_percentage >= 75:
                            cell.fill = PatternFill(start_color="FFA500", end_color="FFA500", fill_type="solid")
                        else:
                            cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                row += 1

            # Same numerator as every employee row above it. This divided
            # `total_present` alone by the working days, so the TOTAL line
            # contradicted the rows it was totalling.
            company_attendance_percentage = rate_or_zero(attendance_rate(
                present=company_totals['total_present'], late=company_totals['total_late'],
                half_day=company_totals['total_half_day'], on_leave=company_totals['total_on_leave'],
                exchanged_leave=0, working_days=company_totals['total_working_days'],
            ))

            total_data = [
                '', 'TOTAL', f"{company_totals['total_employees']} Employees", '', '', '',
                company_totals['total_working_days'],
                company_totals['total_present'], company_totals['total_absent'],
                company_totals['total_late'],
                self.format_hours_minutes(company_totals['total_late_hours']) if company_totals['total_late_hours'] else "0 hrs 0 mints",
                company_totals['total_half_day'], company_totals['total_on_leave'],
                self.format_hours_minutes(company_totals['total_worked_hours']) if company_totals['total_worked_hours'] else "0 hrs 0 mints",
                self.format_hours_minutes(company_totals['total_regular_hours']) if company_totals['total_regular_hours'] else "0 hrs 0 mints",
                self.format_hours_minutes(company_totals['total_overtime_hours']) if company_totals['total_overtime_hours'] else "0 hrs 0 mints",
                f"{company_attendance_percentage:.1f}%", ''
            ]
            for col, value in enumerate(total_data, 1):
                cell = ws_summary.cell(row=row, column=col, value=value)
                cell.font = Font(bold=True)
                cell.border = border
                cell.alignment = center_alignment
                cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")

            detailed_headers = [
                'Employee ID', 'Employee Name', 'Date', 'Day', 'Check In', 'Check Out',
                'Work Hours', 'Regular Hours', 'Overtime', 'Late Hours', 'Status', 'Notes',
                'Check In Location', 'Check Out Location'
            ]
            for col, header in enumerate(detailed_headers, 1):
                cell = ws_detailed.cell(row=1, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border

            detail_row = 2
            for employee in employee_list:
                effective_start = max(start_date, employee.employee_joining_date) if employee.employee_joining_date else start_date

                leave_dates = [
                    d for d in [
                        employee.employee_termination_date,
                        employee.employee_retired_date,
                        employee.employee_resigned_date,
                    ] if d
                ]
                # An exit date is the first day gone, so the last day shown is the day before.
                effective_end = (
                    min(end_date, min(leave_dates) - timedelta(days=1)) if leave_dates else end_date
                )

                current_date = effective_start
                while current_date <= effective_end:
                    attendance_record = ctx.record_for(employee, current_date)
                    markers = ctx.pending_markers(employee, current_date)
                    weekday = current_date.strftime('%A')

                    if attendance_record:
                        worked_hours = attendance_record.workhours or 0
                        overtime_hours = attendance_record.overtime_hours or 0
                        regular_hours = max(0, worked_hours - overtime_hours)
                        late_hours = (attendance_record.late_minutes or 0) / 60

                        detailed_data = [
                            employee.employee_id, employee.employee_full_name(),
                            current_date.strftime('%Y-%m-%d'), weekday,
                            attendance_record.check_in_time.astimezone(company_tz_info).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                            attendance_record.check_out_time.astimezone(company_tz_info).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                            self.format_hours_minutes(worked_hours) if worked_hours else "0 hrs 0 mints",
                            self.format_hours_minutes(regular_hours) if regular_hours else "0 hrs 0 mints",
                            self.format_hours_minutes(overtime_hours) if overtime_hours else "0 hrs 0 mints",
                            self.format_hours_minutes(late_hours) if late_hours else "0 hrs 0 mints",
                            self.build_status_cell_text(markers, attendance_record.status), attendance_record.notes or '',
                            attendance_record.check_in_location or 'N/A',
                            attendance_record.check_out_location or 'N/A',
                        ]
                    else:
                        detailed_data = [
                            employee.employee_id, employee.employee_full_name(),
                            current_date.strftime('%Y-%m-%d'), weekday,
                            '--:--:--', '--:--:--', '0.00', '0.00', '0.00', '0.00',
                            self.build_status_cell_text(markers, 'no record'), 'no record', 'N/A', 'N/A',
                        ]

                    for col, value in enumerate(detailed_data, 1):
                        cell = ws_detailed.cell(row=detail_row, column=col, value=value)
                        cell.border = border
                        if col in [3, 4, 5, 6]:
                            cell.alignment = center_alignment
                        elif col == 11 and isinstance(value, str) and '\n' in value:
                            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                    detail_row += 1
                    current_date += timedelta(days=1)

            for sheet in [ws_summary, ws_detailed]:
                for column in sheet.columns:
                    max_length = 0
                    column_letter = get_column_letter(column[0].column)
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except Exception:
                            pass
                    sheet.column_dimensions[column_letter].width = min(max_length + 2, 50)

            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.extend([start_date.strftime('%Y_%m_%d'), 'to', end_date.strftime('%Y_%m_%d')])
            filename = f"Custom_Range_Report_{'_'.join(filename_parts)}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            wb.save(response)
            return response, status.HTTP_200_OK

        except Exception as e:
            return {'detail': str(e)}, status.HTTP_400_BAD_REQUEST

    def export_company_custom_range_pdf(self):
        try:
            start_date_str = self.request.query_params.get('start_date')
            end_date_str = self.request.query_params.get('end_date')
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')

            if not all([start_date_str, end_date_str, company_id]):
                return {'detail': 'start_date, end_date, and company_id are required.'}, status.HTTP_400_BAD_REQUEST

            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return {'detail': 'Invalid date format. Use YYYY-MM-DD.'}, status.HTTP_400_BAD_REQUEST

            if start_date > end_date:
                return {'detail': 'start_date must be before or equal to end_date.'}, status.HTTP_400_BAD_REQUEST

            try:
                PrivateUserData.can_action(self.request, company_id)
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return {'detail': f'Company with ID {company_id} not found.'}, status.HTTP_404_NOT_FOUND

            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return {'detail': f'Location with ID {location_id} not found for this company.'}, status.HTTP_404_NOT_FOUND

            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return {'detail': f'Department with ID {department_id} not found for this company.'}, status.HTTP_404_NOT_FOUND

            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return {'detail': 'Attendance settings not found for this company.'}, status.HTTP_400_BAD_REQUEST

            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status__in=['Active', 'On Leave', 'Resigned', 'Terminated', 'Retired'],
                employee_joining_date__lte=end_date,
            ).select_related('employee_department', 'employee_designation', 'employee_working_location')

            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            locations = PrivateUserData._get_user_company_and_location(self.request)[1]
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)

            employee_queryset = employee_queryset.order_by('employee_id')
            employee_queryset = self.filter_employee_for_date_range(start_date, end_date, employee_queryset)

            if not employee_queryset.exists():
                return {'detail': 'No active employees found with the specified criteria.'}, status.HTTP_404_NOT_FOUND

            def wrap_hours_text_for_pdf(hours_text, max_length=10):
                if not hours_text:
                    return "0h 0m"
                text = str(hours_text)
                text = text.replace(" hrs ", "h ").replace(" hr ", "h ")
                text = text.replace(" mints", "m").replace(" mint", "m").replace(" minutes", "m").replace(" minute", "m")
                text = text.replace("hrs", "h").replace("hr", "h")
                text = text.replace("mints", "m").replace("mint", "m")
                if len(text) <= max_length:
                    return text
                if ' ' in text and len(text) > max_length:
                    parts = text.split(' ')
                    if len(parts) == 2 and len(parts[0]) <= max_length:
                        return f"{parts[0]}\n{parts[1]}"
                    elif len(parts) >= 2:
                        first_line = parts[0]
                        remaining = ' '.join(parts[1:])
                        if len(first_line) <= max_length:
                            return f"{first_line}\n{remaining[:max_length-1]}{'...' if len(remaining) > max_length-1 else ''}"
                return text[:max_length-3] + "..." if len(text) > max_length else text

            def format_hours_for_pdf(hours_value):
                if not hours_value or hours_value == 0:
                    return "0h 0m"
                return wrap_hours_text_for_pdf(self.format_hours_minutes(hours_value))

            buffer = BytesIO()
            doc = SimpleDocTemplate(
                buffer,
                pagesize=landscape(A4),
                rightMargin=0.5*inch, leftMargin=0.5*inch,
                topMargin=0.3*inch, bottomMargin=0.7*inch
            )

            elements = []
            styles = getSampleStyleSheet()

            title_style = ParagraphStyle(
                'CustomTitle', parent=styles['Heading1'],
                fontSize=18, spaceBefore=0, spaceAfter=5, alignment=1
            )
            subtitle_style = ParagraphStyle(
                'CustomSubtitle', parent=styles['Heading2'],
                fontSize=15, spaceBefore=1, spaceAfter=2, alignment=1
            )

            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=120, height=120)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 80)

            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            sub_heading = Paragraph("ATTENDANCE REPORT", subtitle_style)
            nexora_logo = NumberedCanvas.get_nexora_logo()

            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90], rowHeights=90
            )
            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            elements.append(header_table)
            elements.append(Spacer(1, 5))
            elements.append(sub_heading)
            elements.append(Spacer(1, 5))

            summary_col_widths = [
                0.3*inch, 0.6*inch, 1.8*inch, 1.6*inch,
                0.6*inch, 0.5*inch, 0.5*inch, 0.4*inch, 0.6*inch,
                0.5*inch, 0.5*inch, 0.7*inch, 0.7*inch, 0.5*inch, 0.6*inch
            ]
            total_summary_width = sum(summary_col_widths)

            total_days = (end_date - start_date).days + 1
            info_data = [
                ['Period', ':', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}", '', '', ''],
                ['Total Days', ':', str(total_days)],
                ['Location', ':', location.name if location else 'All Locations'],
                ['Department', ':', department.name if department else 'All Departments', '', '', '']
            ]
            info_col_widths = [1.5*inch, 0.2*inch, 3.0*inch, 1.5*inch, 0.2*inch, 1.5*inch]
            info_col_widths[-1] = total_summary_width - sum(info_col_widths[:-1])
            info_table = Table(info_data, colWidths=info_col_widths)
            info_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                ('FONTNAME', (3, 0), (3, -1), 'Helvetica-Bold'),
                ('ALIGN', (0, 0), (0, -1), 'LEFT'),
                ('ALIGN', (1, 0), (1, -1), 'CENTER'),
                ('ALIGN', (2, 0), (2, -1), 'LEFT'),
                ('ALIGN', (3, 0), (3, -1), 'LEFT'),
                ('ALIGN', (4, 0), (4, -1), 'CENTER'),
                ('ALIGN', (5, 0), (5, -1), 'LEFT'),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ]))
            elements.append(info_table)
            elements.append(Spacer(1, 15))

            summary_headers = [
                'SL', 'Emp ID', 'Employee Name', 'Designation',
                'Work Days', 'Present', 'Absent', 'Late', 'Late Hrs', 'Half Day', 'On Leave',
                'Total Hrs', 'Overtime', 'Attend %', 'Status'
            ]
            summary_data = [summary_headers]

            company_totals = {
                'total_employees': 0, 'total_present': 0, 'total_absent': 0,
                'total_late': 0, 'total_half_day': 0, 'total_on_leave': 0,
                'total_worked_hours': 0, 'total_overtime_hours': 0, 'total_working_days': 0
            }

            # Eight queries per employee replaced by one prefetch for the whole report.
            employee_list = list(employee_queryset)
            ctx = ReportContext(company, employee_list, start_date, end_date)

            for index, employee in enumerate(employee_list, start=1):
                company_totals['total_employees'] += 1

                stats = ctx.summary_for(employee)
                employee_working_days = stats['working_days']
                company_totals['total_working_days'] += employee_working_days

                total_late_hours = stats['total_late_hours']
                present_days = stats['present']
                absent_days = stats['absent']
                late_days = stats['late']
                half_days = stats['half_day']
                on_leave_days = stats['on_leave']
                total_worked_hours = stats['total_worked_hours']
                total_overtime_hours = stats['total_overtime_hours']

                attendance_percentage = rate_or_zero(attendance_rate(
                    present=present_days, late=late_days, half_day=half_days,
                    on_leave=on_leave_days, exchanged_leave=0,
                    working_days=employee_working_days,
                ))

                if attendance_percentage >= 95:
                    attendance_status = "Excellent"
                elif attendance_percentage >= 85:
                    attendance_status = "Good"
                elif attendance_percentage >= 75:
                    attendance_status = "Average"
                else:
                    attendance_status = "Poor"

                company_totals['total_present'] += present_days
                company_totals['total_absent'] += absent_days
                company_totals['total_late'] += late_days
                company_totals['total_half_day'] += half_days
                company_totals['total_on_leave'] += on_leave_days
                company_totals['total_worked_hours'] += total_worked_hours
                company_totals['total_overtime_hours'] += total_overtime_hours

                emp_name = employee.employee_full_name()
                if len(emp_name) > 60:
                    emp_name = emp_name[:55] + "..."
                desig_name = employee.employee_designation.title if employee.employee_designation else 'N/A'
                if len(desig_name) > 55:
                    desig_name = desig_name[:50] + "..."

                summary_data.append([
                    str(index), employee.employee_id, emp_name, desig_name,
                    str(employee_working_days), str(present_days), str(absent_days), str(late_days),
                    format_hours_for_pdf(total_late_hours) if total_late_hours else "0h 0m",
                    str(half_days), str(on_leave_days),
                    format_hours_for_pdf(total_worked_hours) if total_worked_hours else "0h 0m",
                    format_hours_for_pdf(total_overtime_hours) if total_overtime_hours else "0h 0m",
                    f"{attendance_percentage:.1f}%", attendance_status
                ])

            # Same numerator as every employee row above it. This divided
            # `total_present` alone by the working days, so the TOTAL line
            # contradicted the rows it was totalling.
            company_attendance_percentage = rate_or_zero(attendance_rate(
                present=company_totals['total_present'], late=company_totals['total_late'],
                half_day=company_totals['total_half_day'], on_leave=company_totals['total_on_leave'],
                exchanged_leave=0, working_days=company_totals['total_working_days'],
            ))

            summary_data.append([
                '', 'TOTAL', f"{company_totals['total_employees']} Emps", '',
                str(company_totals['total_working_days']),
                str(company_totals['total_present']), str(company_totals['total_absent']),
                str(company_totals['total_late']), '',
                str(company_totals['total_half_day']), str(company_totals['total_on_leave']),
                format_hours_for_pdf(company_totals['total_worked_hours']) if company_totals['total_worked_hours'] else "0h 0m",
                format_hours_for_pdf(company_totals['total_overtime_hours']) if company_totals['total_overtime_hours'] else "0h 0m",
                f"{company_attendance_percentage:.1f}%", ''
            ])

            summary_table = Table(summary_data, colWidths=summary_col_widths, repeatRows=1)
            summary_table_style = [
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
                ('VALIGN', (0, 1), (-1, -1), 'TOP'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ]
            for i in range(1, len(summary_data) - 1):
                try:
                    attendance_val = float(summary_data[i][13].replace('%', ''))
                    if attendance_val >= 95:
                        bg_color = colors.lightgreen
                    elif attendance_val >= 85:
                        bg_color = colors.lightyellow
                    elif attendance_val >= 75:
                        bg_color = colors.orange
                    else:
                        bg_color = colors.lightpink
                    summary_table_style.append(('BACKGROUND', (13, i), (13, i), bg_color))
                except (ValueError, IndexError):
                    pass

            summary_table.setStyle(TableStyle(summary_table_style))
            elements.append(summary_table)

            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))

            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.extend([start_date.strftime('%Y_%m_%d'), 'to', end_date.strftime('%Y_%m_%d')])
            filename = f"Attendance_Reports_{'_'.join(filename_parts)}.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            buffer.close()
            return response, status.HTTP_200_OK

        except Exception as e:
            return {'detail': str(e)}, status.HTTP_400_BAD_REQUEST

    def filter_employee_for_date_range(self, start_date, end_date, employee_queryset):
        return employee_queryset.filter(
            Q(employee_termination_date__isnull=True) | Q(employee_termination_date__gt=start_date),
            Q(employee_retired_date__isnull=True) | Q(employee_retired_date__gt=start_date),
            Q(employee_resigned_date__isnull=True) | Q(employee_resigned_date__gt=start_date),
        )
    
    def prefetch_pending_markers(self, records):
        """
        Pending-leave / pending-regularization markers for a set of records, in two
        queries instead of two *per record*.

        Returns ``{(employee_id, date): '*AFL *AFR'}``. Use this whenever the caller
        already holds the records - :meth:`get_pending_markers` is the single-row
        fallback and issues two EXISTS queries every time it is called.
        """
        records = list(records)
        if not records:
            return {}

        employee_ids = {record.employee_id for record in records}
        dates = {record.date for record in records}
        start, end = min(dates), max(dates)

        markers = {}

        leave_rows = LeaveRequest.objects.filter(
            employee_id__in=employee_ids,
            leave_start_date__lte=end,
            leave_end_date__gte=start,
            status='Pending',
        ).values_list('employee_id', 'leave_start_date', 'leave_end_date')

        pending_leave = set()
        for employee_id, leave_start, leave_end in leave_rows:
            for record_date in dates:
                if leave_start <= record_date <= leave_end:
                    pending_leave.add((employee_id, record_date))

        pending_regularization = set(
            AttendanceRegularizationRequest.objects.filter(
                employee_id__in=employee_ids,
                attendance_record__date__range=(start, end),
                status='pending',
            ).values_list('employee_id', 'attendance_record__date')
        )

        for record in records:
            key = (record.employee_id, record.date)
            parts = []
            if key in pending_leave:
                parts.append('*AFL')
            if key in pending_regularization:
                parts.append('*AFR')
            markers[key] = ' '.join(parts)

        return markers

    def get_pending_markers(self, employee, record_date):
        """Return '*AFL', '*AFR', '*AFL *AFR', or '' depending on whether the
        employee has a pending leave request and/or a pending regularization
        request covering the given date."""
        if not employee or not record_date:
            return ''

        markers = []
        if LeaveRequest.objects.filter(
            employee=employee,
            leave_start_date__lte=record_date,
            leave_end_date__gte=record_date,
            status='Pending'
        ).exists():
            markers.append('*AFL')

        if AttendanceRegularizationRequest.objects.filter(
            employee=employee,
            attendance_record__date=record_date,
            status='pending'
        ).exists():
            markers.append('*AFR')

        return ' '.join(markers)

    def build_status_cell_text(self, markers, status_text):
        """Plain-text status value for Excel cells, with pending markers on their own line above the status."""
        return f"{markers}\n{status_text}" if markers else status_text

    def build_status_paragraph_text(self, markers, status_text):
        """Reportlab Paragraph-ready status text, with pending markers on their own line above the status."""
        return f"{markers}<br/>{status_text}" if markers else status_text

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
    