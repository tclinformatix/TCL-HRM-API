import io
import os
from datetime import datetime
from decimal import Decimal
from django.http import HttpResponse
from django.db.models import Prefetch
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from ...models import SalaryAdvance, AdvanceRecovery,PayPeriod,EmployeeBasicInformation
from system_manager.utils.numbered_canvas import NumberedCanvas
from django.utils.timezone import localtime, now
class AdvanceAnalytics:

    def __init__(self,request):
        self.request = request
    
    def export_employee_advance_period_details_pdf(self, company, employee_id=None, status_filter=None, location_id=None, pay_period_id=None):
        
        queryset = SalaryAdvance.objects.filter(
            employee__employee_company_id=company.id
        ).select_related(
            'employee__employee_department',
            'employee__employee_designation',
            'employee__employee_working_location',
            'recovery_start_period'
        ).prefetch_related(
            Prefetch(
                'recoveries',
                queryset=AdvanceRecovery.objects.select_related('pay_period').order_by('recovery_date')
            )
        ).order_by('employee__employee_id')
        
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if location_id:
            queryset = queryset.filter(employee__employee_working_location__id=location_id)
        
        selected_period = None
        if pay_period_id:
            selected_period = PayPeriod.objects.get(id=pay_period_id)
            
            # Filter advances that have recoveries due in the selected period
            advance_ids_with_recoveries = []
            for advance in queryset:
                if advance.status in ['APPROVED', 'PAID'] and advance.remaining_balance > 0:
                    recoveries = advance.recoveries.all()
                    last_recovery = recoveries.last()
                    
                    # Determine next recovery date
                    if last_recovery:
                        next_start_date = last_recovery.recovery_date
                    else:
                        next_start_date = advance.recovery_start_period.start_date
                    
                    if selected_period.end_date >= next_start_date:
                        advance_ids_with_recoveries.append(advance.id)
            
            queryset = queryset.filter(id__in=advance_ids_with_recoveries)
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=landscape(A4),
            rightMargin=0.5*inch,
            leftMargin=0.5*inch,
            topMargin=0.3*inch,
            bottomMargin=0.7*inch
        )
        
        styles = getSampleStyleSheet()
        story = []
        
        # Define styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=15,
            spaceAfter=10,
            alignment=1
        )
        
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Heading2'],
            fontSize=12,
            spaceAfter=10,
            alignment=1
        )
        
        cell_style = ParagraphStyle(
            'CellStyle',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=0,
            spaceAfter=5
        )
        
        cell_style_center = ParagraphStyle(
            'CellStyleCenter',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=1
        )
        
        header_style_center = ParagraphStyle(
            'HeaderStyleCenter',
            parent=styles['Normal'],
            fontSize=8,
            leading=9,
            alignment=1,
            textColor=colors.white
        )
        
        cell_style_right = ParagraphStyle(
            'CellStyleRight',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=2
        )
        
        # Header with company logo
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=90, height=90)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 90)
        
        title = Paragraph(f"{company.name.upper()}<br/>", title_style)
        
        filter_text = "Employee Salary Advance Period Details Report"
        if employee_id:
            emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
            if emp:
                filter_text += f"<br/>Employee: {emp.employee_full_name()} ({employee_id})"
        if status_filter:
            filter_text += f"<br/>Status: {status_filter}"
        if pay_period_id:
            filter_text += f"<br/>For the Pay Period: {selected_period.period_name}"
        
        sub_heading = Paragraph(filter_text, subtitle_style)
        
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
        ]))
        
        story.append(header_table)
        story.append(Spacer(1, 5))
        story.append(sub_heading)
        story.append(Spacer(1, 15))

        # Summary table for selected pay period
        if pay_period_id and queryset.exists():
            story.append(Paragraph("<b>Summary - Advance Recoveries for Pay Period</b>", 
                ParagraphStyle('SummaryTitle', parent=styles['Normal'], fontSize=10, spaceAfter=5, alignment=1)))
            
            summary_data = [[
                Paragraph('<b>S/N</b>', header_style_center),
                Paragraph('<b>Name (ID)</b>', header_style_center),
                Paragraph('<b>Designation</b>', header_style_center),
                Paragraph('<b>Department</b>', header_style_center),
                Paragraph('<b>Advance Date</b>', header_style_center),
                Paragraph('<b>Advance Amount</b>', header_style_center),
                Paragraph('<b>Total Recovered</b>', header_style_center),
                Paragraph('<b>Amount to Recover</b>', header_style_center),
            ]]
            
            total_recovery = Decimal('0')
            for idx, advance in enumerate(queryset, start=1):
                employee = advance.employee
                
                # Calculate amount to be recovered in this period
                recoveries = advance.recoveries.all()
                projected_balance = advance.advance_amount
                for recovery in recoveries:
                    projected_balance -= recovery.amount_recovered
                
                recovery_amt = min(advance.installment_amount, projected_balance)
                total_recovery += recovery_amt
                
                summary_data.append([
                    Paragraph(str(idx), cell_style_center),
                    Paragraph(f"{employee.employee_full_name()} ({employee.employee_id})", cell_style),
                    Paragraph(employee.employee_designation.title if employee.employee_designation else 'N/A', cell_style),
                    Paragraph(employee.employee_department.name if employee.employee_department else 'N/A', cell_style),
                    Paragraph(advance.advance_date.strftime('%Y-%m-%d'), cell_style_center),
                    Paragraph(f"{advance.advance_amount:,.2f}", cell_style_right),
                    Paragraph(f"{advance.total_recovered:,.2f}", cell_style_right),
                    Paragraph(f"{recovery_amt:,.2f}", cell_style_right),
                ])
            
            # Total row
            summary_data.append([
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('<b>Total:</b>', cell_style_right),
                Paragraph(f"<b>{total_recovery:,.2f}</b>", cell_style_right),
            ])
            
            summary_table = Table(summary_data, colWidths=[0.5*inch, 2.0*inch, 1.5*inch, 1.5*inch, 1.0*inch, 1.2*inch, 1.2*inch, 1.2*inch])
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('BACKGROUND', (0, -1), (-1, -1), colors.lightgrey),
            ]))
            
            story.append(summary_table)
            story.append(Spacer(1, 20))
            story.append(Paragraph('_' * 70, ParagraphStyle('Sep', parent=styles['Normal'], fontSize=8, textColor=colors.grey, alignment=1)))
            story.append(Spacer(1, 20))
        
        # Detailed advance information
        for advance in queryset:
            employee = advance.employee
            
            advance_header = Paragraph(
                f"<b>{employee.employee_full_name()} ({employee.employee_id})</b> - "
                f"{employee.employee_department.name if employee.employee_department else 'N/A'}, "
                f"{employee.employee_designation.title if employee.employee_designation else 'N/A'}",
                ParagraphStyle('AdvanceHeader', parent=styles['Normal'], fontSize=10, textColor=colors.black, spaceAfter=5)
            )
            header_wrapper = Table([[advance_header]], colWidths=[10.1*inch])
            header_wrapper.setStyle(TableStyle([
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            story.append(header_wrapper)
            
            advance_info_data = [[
                Paragraph('<b>Advance Date</b>', header_style_center),
                Paragraph('<b>Advance Amount</b>', header_style_center),
                Paragraph('<b>Installments</b>', header_style_center),
                Paragraph('<b>Installment Amt</b>', header_style_center),
                Paragraph('<b>Total Recovered</b>', header_style_center),
                Paragraph('<b>Remaining</b>', header_style_center),
                Paragraph('<b>Status</b>', header_style_center),
            ]]
            
            advance_info_data.append([
                Paragraph(advance.advance_date.strftime('%Y-%m-%d'), cell_style_center),
                Paragraph(f"{advance.advance_amount:,.2f}", cell_style_right),
                Paragraph(str(advance.recovery_installments), cell_style_center),
                Paragraph(f"{advance.installment_amount:,.2f}", cell_style_right),
                Paragraph(f"{advance.total_recovered:,.2f}", cell_style_right),
                Paragraph(f"{advance.remaining_balance:,.2f}", cell_style_right),
                Paragraph(advance.get_status_display(), cell_style_center),
            ])
            
            advance_info_table = Table(advance_info_data, colWidths=[1.5*inch, 1.5*inch, 1.2*inch, 1.5*inch, 1.5*inch, 1.5*inch, 1.4*inch])
            advance_info_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]))
            
            story.append(advance_info_table)
            story.append(Spacer(1, 10))
            
            recoveries = advance.recoveries.all()
            
            # Past Recoveries
            if recoveries.exists():
                past_recoveries = recoveries
                if pay_period_id:
                    past_recoveries = recoveries.filter(pay_period__end_date__lt=selected_period.start_date)
                
                if past_recoveries.exists():
                    past_label = Table([[Paragraph("<b>Past Recoveries:</b>", cell_style)]], colWidths=[10.1*inch])
                    past_label.setStyle(TableStyle([
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                    ]))
                    story.append(past_label)
                    
                    recovery_data = [[
                        Paragraph('<b>S/N</b>', header_style_center),
                        Paragraph('<b>Pay Period</b>', header_style_center),
                        Paragraph('<b>Recovery Date</b>', header_style_center),
                        Paragraph('<b>Amount Recovered</b>', header_style_center),
                        Paragraph('<b>Balance After</b>', header_style_center),
                        Paragraph('<b>Remarks</b>', header_style_center),
                    ]]
                    
                    running_balance = advance.advance_amount
                    for idx, recovery in enumerate(past_recoveries, start=1):
                        running_balance -= recovery.amount_recovered
                        recovery_data.append([
                            Paragraph(str(idx), cell_style_center),
                            Paragraph(recovery.pay_period.period_name if recovery.pay_period else 'Manual', cell_style),
                            Paragraph(recovery.recovery_date.strftime('%Y-%m-%d'), cell_style_center),
                            Paragraph(f"{recovery.amount_recovered:,.2f}", cell_style_right),
                            Paragraph(f"{max(running_balance, 0):,.2f}", cell_style_right),
                            Paragraph(recovery.remarks[:30] + '...' if len(recovery.remarks) > 30 else recovery.remarks, cell_style),
                        ])
                    
                    recovery_table = Table(recovery_data, colWidths=[0.6*inch, 2.2*inch, 1.5*inch, 1.7*inch, 1.7*inch, 2.4*inch])
                    recovery_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, 0), (-1, 0), colors.gray),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('FONTSIZE', (0, 0), (-1, 0), 8),
                    ]))
                    
                    story.append(recovery_table)
                    story.append(Spacer(1, 10))
            
            # Upcoming/Current Period Recoveries
            if advance.status in ['APPROVED', 'PAID'] and advance.remaining_balance > 0:
                remaining_installments = advance.recovery_installments - recoveries.count()
                if remaining_installments > 0:
                    last_recovery = recoveries.last()
                    
                    if last_recovery:
                        next_start_date = last_recovery.recovery_date
                    else:
                        next_start_date = advance.recovery_start_period.start_date
                    
                    if pay_period_id:
                        upcoming_label_text = f"<b>To be recovered in {selected_period.period_name}:</b>"
                    else:
                        upcoming_label_text = "<b>Upcoming Recoveries:</b>"
                    
                    upcoming_label = Table([[Paragraph(upcoming_label_text, cell_style)]], colWidths=[10.1*inch])
                    upcoming_label.setStyle(TableStyle([
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                    ]))
                    story.append(upcoming_label)
                    
                    if pay_period_id:
                        future_pay_periods = PayPeriod.objects.filter(company=company, id=pay_period_id)
                        projected_balance = advance.advance_amount
                        for recovery in recoveries:
                            projected_balance -= recovery.amount_recovered
                    else:
                        future_pay_periods = PayPeriod.objects.filter(
                            company=company,
                            end_date__gte=next_start_date
                        ).order_by('start_date')[:remaining_installments]
                        projected_balance = advance.remaining_balance
                    
                    upcoming_data = [[
                        Paragraph('<b>S/N</b>', header_style_center),
                        Paragraph('<b>Pay Period</b>', header_style_center),
                        Paragraph('<b>Expected Date</b>', header_style_center),
                        Paragraph('<b>Expected Amount</b>', header_style_center),
                        Paragraph('<b>Remaining Balance</b>', header_style_center),
                    ]]
                    
                    recovery_counter = 0
                    for period in future_pay_periods:
                        recovery_amt = min(advance.installment_amount, projected_balance)
                        
                        if recovery_amt > 0:
                            recovery_counter += 1
                            projected_balance -= recovery_amt
                            
                            upcoming_data.append([
                                Paragraph(str(recovery_counter), cell_style_center),
                                Paragraph(period.period_name, cell_style),
                                Paragraph(period.end_date.strftime('%Y-%m-%d'), cell_style_center),
                                Paragraph(f"{recovery_amt:,.2f}", cell_style_right),
                                Paragraph(f"{max(projected_balance, 0):,.2f}", cell_style_right),
                            ])
                    
                    if len(upcoming_data) > 1:
                        upcoming_table = Table(upcoming_data, colWidths=[0.6*inch, 2.5*inch, 1.8*inch, 2.5*inch, 2.7*inch])
                        upcoming_table.setStyle(TableStyle([
                            ('BACKGROUND', (0, 0), (-1, 0), colors.gray),
                            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                            ('FONTSIZE', (0, 0), (-1, 0), 8),
                        ]))
                        
                        story.append(upcoming_table)

            story.append(Spacer(1, 20))
            story.append(Paragraph('_' * 70, ParagraphStyle('Sep', parent=styles['Normal'], fontSize=8, textColor=colors.grey, alignment=1)))
            story.append(Spacer(1, 20))
        
        doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        filename = f'{company.name}_Advance_Period_Details_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        return response

    def export_employee_advance_period_details_excel(self, company, employee_id=None, status_filter=None, location_id=None, pay_period_id=None):

        queryset = SalaryAdvance.objects.filter(
            employee__employee_company_id=company.id
        ).select_related(
            'employee__employee_department',
            'employee__employee_designation',
            'employee__employee_working_location',
            'recovery_start_period'
        ).prefetch_related(
            Prefetch(
                'recoveries',
                queryset=AdvanceRecovery.objects.select_related('pay_period').order_by('recovery_date')
            )
        ).order_by('employee__employee_id')
        
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if location_id:
            queryset = queryset.filter(employee__employee_working_location__id=location_id)
        
        selected_period = None
        if pay_period_id:
            selected_period = PayPeriod.objects.get(id=pay_period_id)
            
            # Filter advances that have recoveries due in the selected period
            advance_ids_with_recoveries = []
            for advance in queryset:
                if advance.status in ['APPROVED', 'PAID'] and advance.remaining_balance > 0:
                    recoveries = advance.recoveries.all()
                    last_recovery = recoveries.last()
                    
                    if last_recovery:
                        next_start_date = last_recovery.recovery_date
                    else:
                        next_start_date = advance.recovery_start_period.start_date
                    
                    if selected_period.end_date >= next_start_date:
                        advance_ids_with_recoveries.append(advance.id)
            
            queryset = queryset.filter(id__in=advance_ids_with_recoveries)
        
        wb = Workbook()
        wb.remove(wb.active)
        
        # Define styles
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid") 
        header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        title_font = Font(bold=True, size=14)
        title_alignment = Alignment(horizontal="center", vertical="center")

        border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )
        
        # Summary sheet for selected pay period
        if pay_period_id and queryset.exists():
            ws_summary = wb.create_sheet(title="Summary")
            
            ws_summary.merge_cells('A1:H1')
            ws_summary['A1'] = f"{company.name.upper()} - Advance Recoveries Summary"
            ws_summary['A1'].font = title_font
            ws_summary['A1'].alignment = title_alignment
            
            ws_summary.merge_cells('A2:H2')
            ws_summary['A2'] = f"For Pay Period: {selected_period.period_name}"
            ws_summary['A2'].alignment = Alignment(horizontal="center")
            
            current_row = 4
            
            summary_headers = ['S/N', 'Name (ID)', 'Designation', 'Department', 'Advance Date', 'Advance Amount', 'Total Recovered', 'Amount to Recover']
            for col, header in enumerate(summary_headers, start=1):
                cell = ws_summary.cell(row=current_row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = border
            current_row += 1
            
            total_recovery = Decimal('0')
            for idx, advance in enumerate(queryset, start=1):
                employee = advance.employee
                
                # Calculate amount to be recovered in this period
                recoveries = advance.recoveries.all()
                projected_balance = advance.advance_amount
                for recovery in recoveries:
                    projected_balance -= recovery.amount_recovered
                
                recovery_amt = min(advance.installment_amount, projected_balance)
                total_recovery += recovery_amt
                
                summary_data = [
                    idx,
                    f"{employee.employee_full_name()} ({employee.employee_id})",
                    employee.employee_designation.title if employee.employee_designation else 'N/A',
                    employee.employee_department.name if employee.employee_department else 'N/A',
                    advance.advance_date.strftime('%Y-%m-%d'),
                    float(advance.advance_amount),
                    float(advance.total_recovered),
                    float(recovery_amt)
                ]
                
                for col, value in enumerate(summary_data, start=1):
                    cell = ws_summary.cell(row=current_row, column=col, value=value)
                    cell.border = border
                    if col in [6, 7, 8]:
                        cell.number_format = '#,##0.00'
                        cell.alignment = Alignment(horizontal="right")
                    elif col == 1:
                        cell.alignment = Alignment(horizontal="center")
                    else:
                        cell.alignment = Alignment(horizontal="left")
                current_row += 1
            
            # Total row
            for col in range(1, 7):
                cell = ws_summary.cell(row=current_row, column=col, value='')
                cell.border = border
                cell.fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
            
            cell = ws_summary.cell(row=current_row, column=7, value='Total:')
            cell.font = Font(bold=True)
            cell.border = border
            cell.fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
            cell.alignment = Alignment(horizontal="right")
            
            cell = ws_summary.cell(row=current_row, column=8, value=float(total_recovery))
            cell.font = Font(bold=True)
            cell.border = border
            cell.fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
            cell.number_format = '#,##0.00'
            cell.alignment = Alignment(horizontal="right")
            
            summary_column_widths = {
                'A': 8,
                'B': 30,
                'C': 20,
                'D': 20,
                'E': 15,
                'F': 18,
                'G': 18,
                'H': 20
            }
            
            for col_letter, width in summary_column_widths.items():
                ws_summary.column_dimensions[col_letter].width = width
        
        # Individual employee sheets
        for advance in queryset:
            employee = advance.employee

            sheet_name = f"{employee.employee_full_name()}({employee.employee_id})"[:31]
            ws = wb.create_sheet(title=sheet_name)

            current_row = 1

            ws.merge_cells('A1:G1')
            ws['A1'] = f"{company.name.upper()} - Employee Salary Advance Details"
            ws['A1'].font = title_font
            ws['A1'].alignment = title_alignment

            filter_info_sheet = f"Generated: {localtime(now()).strftime('%Y-%m-%d %H:%M:%S')}"
            filter_info_sheet += f" | Employee: {employee.employee_full_name()} ({employee.employee_id})"
            if status_filter:
                filter_info_sheet += f" | Status: {status_filter}"
            if pay_period_id:
                filter_info_sheet += f" | For Pay Period: {selected_period.period_name}"

            ws.merge_cells('A2:G2')
            ws['A2'] = filter_info_sheet
            ws['A2'].alignment = Alignment(horizontal="center")            

            current_row = 4

            ws.merge_cells(f'A{current_row}:G{current_row}')
            ws[f'A{current_row}'] = f"{employee.employee_full_name()} ({employee.employee_id}) - {employee.employee_department.name if employee.employee_department else 'N/A'}"
            ws[f'A{current_row}'].font = Font(bold=True, size=12, color="FFFFFF")
            ws[f'A{current_row}'].fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
            ws[f'A{current_row}'].alignment = Alignment(horizontal="center")
            current_row += 1
            
            advance_headers = ['Advance Date', 'Advance Amount', 'Installments', 'Installment Amt', 'Total Recovered', 'Remaining Balance', 'Status']
            for col, header in enumerate(advance_headers, start=1):
                cell = ws.cell(row=current_row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = border
            current_row += 1

            advance_data = [
                advance.advance_date.strftime('%Y-%m-%d'),
                float(advance.advance_amount),
                advance.recovery_installments,
                float(advance.installment_amount),
                float(advance.total_recovered),
                float(advance.remaining_balance),
                advance.get_status_display()
            ]

            for col, value in enumerate(advance_data, start=1):
                cell = ws.cell(row=current_row, column=col, value=value)
                cell.border = border
                if col in [2, 4, 5, 6]:
                    cell.number_format = '#,##0.00'
                    cell.alignment = Alignment(horizontal="right")
                else:
                    cell.alignment = Alignment(horizontal="center")
            current_row += 2
            
            recoveries = advance.recoveries.all()
            
            # Past Recoveries
            past_recoveries = recoveries
            if pay_period_id:
                past_recoveries = recoveries.filter(pay_period__end_date__lt=selected_period.start_date)
            
            if past_recoveries.exists():
                ws[f'A{current_row}'] = "Past Recoveries"
                ws[f'A{current_row}'].font = Font(bold=True, size=11)
                current_row += 1
                
                recovery_headers = ['S/N', 'Pay Period', 'Recovery Date', 'Amount Recovered', 'Balance After', 'Remarks']
                for col, header in enumerate(recovery_headers, start=1):
                    cell = ws.cell(row=current_row, column=col, value=header)
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill(start_color="808080", end_color="808080", fill_type="solid")
                    cell.alignment = header_alignment
                    cell.border = border
                current_row += 1

                running_balance = advance.advance_amount
                for idx, recovery in enumerate(past_recoveries, start=1):
                    running_balance -= recovery.amount_recovered
                    
                    recovery_data = [
                        idx,
                        recovery.pay_period.period_name if recovery.pay_period else 'Manual',
                        recovery.recovery_date.strftime('%Y-%m-%d'),
                        float(recovery.amount_recovered),
                        float(max(running_balance, 0)),
                        recovery.remarks[:50] if recovery.remarks else ''
                    ]
                    
                    for col, value in enumerate(recovery_data, start=1):
                        cell = ws.cell(row=current_row, column=col, value=value)
                        cell.border = border
                        if col in [4, 5]:
                            cell.number_format = '#,##0.00'
                            cell.alignment = Alignment(horizontal="right")
                        else:
                            cell.alignment = Alignment(horizontal="center" if col != 6 else "left")
                    current_row += 1
                
                current_row += 1
            
            # Upcoming/Current Period Recoveries
            if advance.status in ['APPROVED', 'PAID'] and advance.remaining_balance > 0:
                remaining_installments = advance.recovery_installments - recoveries.count()
                if remaining_installments > 0:
                    last_recovery = recoveries.last()
                    
                    if last_recovery:
                        next_start_date = last_recovery.recovery_date
                    else:
                        next_start_date = advance.recovery_start_period.start_date
                    
                    if pay_period_id:
                        ws[f'A{current_row}'] = f"To be recovered in {selected_period.period_name}"
                        future_pay_periods = PayPeriod.objects.filter(company=company, id=pay_period_id)
                        projected_balance = advance.advance_amount
                        for recovery in recoveries:
                            projected_balance -= recovery.amount_recovered
                    else:
                        ws[f'A{current_row}'] = "Upcoming Recoveries"
                        future_pay_periods = PayPeriod.objects.filter(
                            company=company,
                            end_date__gte=next_start_date
                        ).order_by('start_date')[:remaining_installments]
                        projected_balance = advance.remaining_balance
                    
                    ws[f'A{current_row}'].font = Font(bold=True, size=11)
                    current_row += 1
                    
                    upcoming_headers = ['S/N', 'Pay Period', 'Expected Date', 'Expected Amount', 'Remaining Balance']
                    for col, header in enumerate(upcoming_headers, start=1):
                        cell = ws.cell(row=current_row, column=col, value=header)
                        cell.font = Font(bold=True, color="FFFFFF")
                        cell.fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
                        cell.alignment = header_alignment
                        cell.border = border
                    current_row += 1
                    
                    recovery_counter = 0
                    for period in future_pay_periods:
                        recovery_amt = min(advance.installment_amount, projected_balance)
                        
                        if recovery_amt > 0:
                            recovery_counter += 1
                            projected_balance -= recovery_amt
                            
                            upcoming_data = [
                                recovery_counter,
                                period.period_name,
                                period.end_date.strftime('%Y-%m-%d'),
                                float(recovery_amt),
                                float(max(projected_balance, 0))
                            ]
                            
                            for col, value in enumerate(upcoming_data, start=1):
                                cell = ws.cell(row=current_row, column=col, value=value)
                                cell.border = border
                                if col in [4, 5]:
                                    cell.number_format = '#,##0.00'
                                    cell.alignment = Alignment(horizontal="right")
                                else:
                                    cell.alignment = Alignment(horizontal="center")
                            current_row += 1
            
            column_widths = {
                'A': 18,
                'B': 18,
                'C': 15,
                'D': 15,
                'E': 18,
                'F': 18,
                'G': 15
            }
            
            for col_letter, width in column_widths.items():
                ws.column_dimensions[col_letter].width = width
        
        buffer = io.BytesIO()
        wb.save(buffer)
        
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        filename = f'{company.name}_Advance_Period_Details_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.xlsx'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        return response