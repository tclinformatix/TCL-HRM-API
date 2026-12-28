from employee.models import (EmployeeBasicInformation)
from rest_framework.response import Response
from rest_framework import status
from ...serializers import (EmployeeLoanSerializer)
from ...models import (EmployeeLoan)
from notification.utils.service import notification_service
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from signatory_bridge.client import ERPSignatoryClient
from django.db import transaction
from rest_framework.exceptions import ValidationError

from system_manager.utils.numbered_canvas import NumberedCanvas
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment,Border, Side
from django.http import HttpResponse
import os,io
from django.db import transaction
from django.db.models import Sum
from django.utils.timezone import localtime, now
from business_company.models import Company
from datetime import date
from dateutil.relativedelta import relativedelta
from utils.storage_helpers import field_file_exists, read_field_file

class LoanUtils:

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def suggestive_recovery_date(self, employee, loan_type_id):
        """
        Suggest a recovery start date for a new loan of the given type.

        If the loan type allows multiple concurrent loans, the suggestion is based
        on the latest not-yet-completed loan of that type (recovery starts after it
        finishes its installments). If the loan type only allows a single loan at a
        time, the suggestion is based on the currently active/approved loan instead,
        since that is the only loan that can exist for that type.
        """
        from ...models import LoanType

        try:
            loan_type = LoanType.objects.get(pk=loan_type_id)
        except LoanType.DoesNotExist:
            raise ValidationError('Invalid loan type')

        if loan_type.allow_multiple:
            reference_loan = EmployeeLoan.objects.filter(
                employee=employee,
                loan_type=loan_type,
                status__in=('PENDING',) + EmployeeLoan.LIVE_STATUSES
            ).order_by('-loan_date').first()
        else:
            # LIVE_STATUSES — the suggestion has to see a disbursed loan, or it would
            # propose a recovery start date that overlaps one already being repaid.
            reference_loan = EmployeeLoan.objects.filter(
                employee=employee,
                loan_type=loan_type,
                status__in=EmployeeLoan.LIVE_STATUSES
            ).order_by('-loan_date').first()

        today = date.today()
        # Recovery should never be suggested to start in the current month - always
        # push it out to at least the 1st of next month
        next_month_start = date(today.year, today.month, today.day) + relativedelta(months=1)

        if not reference_loan:
            suggestive_date = next_month_start
        else:
            base_date = reference_loan.repayment_start_date or reference_loan.loan_date
            suggestive_date = base_date + relativedelta(months=reference_loan.total_installments)
            if suggestive_date < next_month_start:
                suggestive_date = next_month_start

        return {
            'loan_type_id': loan_type.id,
            'loan_type_name': loan_type.loan_name,
            'allow_multiple': loan_type.allow_multiple,
            'reference_loan_id': reference_loan.id if reference_loan else None,
            'suggestive_recovery_start_date': suggestive_date,
        }
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        pay_period = self.request.query_params.get("pay_period","false")
        loan_type = self.request.query_params.get("loan_type","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            builder.add_choices("status",EmployeeLoan.STATUS_CHOICES)
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if pay_period == "true":
            builder.add_pay_period()
        if loan_type == "true":
            builder.add_loan_type()
        if location == "true":
            builder.add_location()

        return builder.build()

    def create_loan_request(self):
        data = self.request.data

        employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=data.get("employee"))
        PrivateUserData.can_action(self.request,employee.employee_company.pk)

        serializer = EmployeeLoanSerializer(data=data,context={'request': self.request})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            return EmployeeLoanSerializer(instance,context={'request': self.request}).data
        else:
            raise ValidationError(serializer.errors)

    def create_employee_loan_request(self):
        data = self.request.data
        data['employee'] = self.request.user.username
        employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=data.get("employee"))
        PrivateUserData.can_action(self.request,employee.employee_company.pk)
        serializer = EmployeeLoanSerializer(data=data,context={'request': self.request,'all_false':True})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            return EmployeeLoanSerializer(instance,context={'request': self.request,'all_false':True}).data
        else:
            raise ValidationError(serializer.errors)

    def _assert_own(self, instance):
        """Self-service acts on the signed-in employee's requests only; HR uses management."""
        if instance.employee.employee_id != self.request.user.username:
            raise ValidationError('Permission Denied')

    @transaction.atomic
    def submit(self,loan_id,all_false=False,own_only=False):
        # Locked: a second submit must wait, or it would archive the chain this one creates.
        instance = EmployeeLoan.objects.select_for_update(of=('self',)).select_related('employee','employee__employee_company').get(pk=loan_id)
        PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
        if own_only:
            self._assert_own(instance)
        if instance.status != 'DRAFT':
            raise ValidationError('Only draft status can be submitted')
        self._push_erp_signatory(instance.pk)
        return EmployeeLoanSerializer(instance,context={'request': self.request,'all_false':all_false}).data

    def _push_erp_signatory(self, employee_loan_id):
        employee_loan = EmployeeLoan.objects.select_related(
            'employee', 'employee__employee_company'
        ).get(pk=employee_loan_id)

        if employee_loan.status != 'DRAFT':
            return

        employee_loan.status = 'PENDING'
        employee_loan.save(update_fields=['status'])

        employee = employee_loan.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route employee loan {employee_loan_id} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )

        line_managers = employee_loan._get_line_managers(employee) or []
        department_heads = employee_loan._get_department_heads(employee) or []
        project_managers = employee_loan._get_project_managers(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        project_manager_ids = [p.employee_id for p in project_managers if p.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type='employee_loan',
            hrm_object_id=employee_loan.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            project_manager_employee_ids=project_manager_ids,
            status='pending',
            payload={
                'loan_amount': str(employee_loan.loan_amount)
            },
        )
       
    def update_employee_loan_request(self, loan_pk):
        try:
            data = self.request.data
            instance = EmployeeLoan.objects.select_related('employee','employee__employee_company').get(pk=loan_pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            self._assert_own(instance)
            if instance.status != 'DRAFT':
                raise ValidationError('Cannot update, as not in draft status')
            serializer = EmployeeLoanSerializer(instance=instance,data=data, partial=True,context={'request':self.request,'all_false':True})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)
        except Exception as e:
            raise ValidationError(f'Error updating employee loan: {str(e)}')
        
    def update_loan_request(self, loan_pk):
        try:
            data = self.request.data
            instance = EmployeeLoan.objects.select_related('employee','employee__employee_company').get(pk=loan_pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            if instance.status != 'DRAFT':
                raise ValidationError('Cannot update, as not in draft status')
            serializer = EmployeeLoanSerializer(instance=instance,data=data, partial=True,context={'request':self.request})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)  
        except Exception as e:
           raise ValidationError(f'Error updating loan: {str(e)}')
        
    def delete_loan_request(self,loan_pk,own_only=False):
        try:
            instance = EmployeeLoan.objects.select_related('employee','employee__employee_company').get(pk=loan_pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            if own_only:
                self._assert_own(instance)
            if instance.status != 'DRAFT':
                raise ValidationError('Cannot delete, as not in draft status')
            instance.delete()
            return {'id':f'id:{loan_pk} deleted'}
        except Exception as e:
            raise ValidationError(f'Error deleting loan: {str(e)}')

    def export_loan_pdf(self):
        try:
            company_id = self.request.query_params.get('company_id')
            employee_id = self.request.query_params.get('employee_id')
            status_filter = self.request.query_params.get('status')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            location_id = self.request.query_params.get('location_id')
            loan_type_id = self.request.query_params.get('loan_type_id')
            
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": f"Company with ID {company_id} not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            queryset = EmployeeLoan.objects.filter(
                employee__employee_company_id=company_id
            ).select_related(
                'employee__employee_department',
                'employee__employee_designation',
                'employee__employee_working_location',
                'loan_type',
                'approved_by'
            ).order_by('employee__employee_id')
            
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if start_date:
                queryset = queryset.filter(loan_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(loan_date__lte=end_date)
            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if loan_type_id:
                queryset = queryset.filter(loan_type__id=loan_type_id)

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)
            
            queryset = queryset.order_by('-loan_date')
            
            if not queryset.exists():
                return Response(
                    {"error": "No loan data found for the specified criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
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
            
            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=90, height=90)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 90)
            
            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            
            filter_text = "Employee Loan Report"
            if employee_id:
                emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
                if emp:
                    filter_text += f"<br/>Employee: {emp.employee_full_name()} ({employee_id})"
            if status_filter:
                filter_text += f"<br/>Status: {status_filter}"
            if start_date or end_date:
                date_range = f"<br/>Period: {start_date or 'Start'} to {end_date or 'Present'}"
                filter_text += date_range
            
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
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            
            story.append(header_table)
            story.append(Spacer(1, 5))
            story.append(sub_heading)
            story.append(Spacer(1, 15))
            
            total_loans = queryset.count()
            total_amount = queryset.aggregate(Sum('loan_amount'))['loan_amount__sum'] or 0
            total_paid = queryset.aggregate(Sum('total_paid'))['total_paid__sum'] or 0
            total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
            summary_style = ParagraphStyle(
                'Summary',
                parent=styles['Normal'],
                fontSize=10,
                spaceAfter=5
            )
            
            summary_text = f"""
            <b>Summary:</b> Total Loans: {total_loans} | 
            Total Amount: {total_amount:,.2f} | 
            Total Paid: {total_paid:,.2f} | 
            Outstanding: {total_outstanding:,.2f}
            """
            story.append(Paragraph(summary_text, summary_style))
            story.append(Spacer(1, 10))

            cell_style = ParagraphStyle(
                'CellStyle',
                parent=styles['Normal'],
                fontSize=7,
                leading=9,
                alignment=0
            )

            cell_style_center = ParagraphStyle(
                'CellStyleCenter',
                parent=styles['Normal'],
                fontSize=7,
                leading=9,
                alignment=1
            )

            header_style_center = ParagraphStyle(
                'CellStyleCenter',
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
            
            table_data = [[
                Paragraph('<b>S/N</b>', header_style_center),
                Paragraph('<b>Employee ID</b>', header_style_center),
                Paragraph('<b>Employee Name</b>', header_style_center),
                Paragraph('<b>Department</b>', header_style_center),
                Paragraph('<b>Designation</b>', header_style_center),
                Paragraph('<b>Loan Type</b>', header_style_center),
                Paragraph('<b>Loan Date</b>', header_style_center),
                Paragraph('<b>Amount</b>', header_style_center),
                Paragraph('<b>Interest Rate</b>', header_style_center),
                Paragraph('<b>Paid</b>', header_style_center),
                Paragraph('<b>Balance</b>', header_style_center),
                Paragraph('<b>Installments</b>', header_style_center),
                Paragraph('<b>Installment Amount</b>', header_style_center),
                Paragraph('<b>Status</b>', header_style_center),
                Paragraph('<b>Approved By</b>', header_style_center)
            ]]
            
            for idx, loan in enumerate(queryset, start=1):
                table_data.append([
                    Paragraph(str(idx), cell_style_center),
                    Paragraph(loan.employee.employee_id, cell_style),
                    Paragraph(loan.employee.employee_full_name(), cell_style),
                    Paragraph(loan.employee.employee_department.name if loan.employee.employee_department else 'N/A', cell_style),
                    Paragraph(loan.employee.employee_designation.title if loan.employee.employee_designation else 'N/A', cell_style),
                    Paragraph(loan.loan_type.loan_name, cell_style),
                    Paragraph(loan.loan_date.strftime('%Y-%m-%d'), cell_style_center),
                    Paragraph(f"{loan.loan_amount:,.2f}", cell_style_right),
                    Paragraph(f"{loan.interest_rate}%", cell_style_center),
                    Paragraph(f"{loan.total_paid:,.2f}", cell_style_right),
                    Paragraph(f"{loan.remaining_balance:,.2f}", cell_style_right),
                    Paragraph(str(loan.total_installments), cell_style_center),
                    Paragraph(str(loan.installment_amount), cell_style_center),
                    Paragraph(loan.get_status_display(), cell_style_center),
                    Paragraph(loan.approved_by.employee_full_name() if loan.approved_by else 'N/A', cell_style)
                ])
            
            totals_row = [
                Paragraph('<b>TOTAL</b>', header_style_center),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph(f"<b>{total_amount:,.2f}</b>", cell_style_right),
                Paragraph('', cell_style),
                Paragraph(f"<b>{total_paid:,.2f}</b>", cell_style_right),
                Paragraph(f"<b>{total_outstanding:,.2f}</b>", cell_style_right),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style)
            ]
            table_data.append(totals_row)
            
            col_widths = [
                0.35*inch,   # S/N
                0.7*inch,    # Employee ID
                1.0*inch,    # Employee Name
                0.75*inch,   # Department
                0.75*inch,   # Designation
                0.75*inch,   # Loan Type
                0.7*inch,    # Loan Date
                0.7*inch,    # Amount
                0.55*inch,   # Interest Rate
                0.7*inch,    # Paid
                0.7*inch,    # Balance
                0.55*inch,   # Installments
                0.7*inch,    # Installment Amount
                0.75*inch,   # Status
                1.0*inch     # Approved By
            ]
            
            data_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            data_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                ('ALIGN', (0, 1), (0, -1), 'CENTER'),
                ('ALIGN', (1, 1), (5, -1), 'LEFT'),
                ('ALIGN', (6, 1), (6, -1), 'CENTER'),
                ('ALIGN', (7, 1), (7, -1), 'RIGHT'),
                ('ALIGN', (8, 1), (8, -1), 'CENTER'),
                ('ALIGN', (9, 1), (10, -1), 'RIGHT'),
                ('ALIGN', (11, 1), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 3),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ]))
            
            story.append(data_table)
            
            doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
            
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            filename = f'{company.name}_Employee_Loans_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
        except Exception:
            raise

    def export_loan_excel(self):
        try:
            company_id = self.request.query_params.get('company_id')
            employee_id = self.request.query_params.get('employee_id')
            status_filter = self.request.query_params.get('status')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            location_id = self.request.query_params.get('location_id')
            loan_type_id = self.request.query_params.get('loan_type_id')
            
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": f"Company with ID {company_id} not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            queryset = EmployeeLoan.objects.filter(
                employee__employee_company_id=company_id
            ).select_related(
                'employee__employee_department',
                'employee__employee_designation',
                'employee__employee_working_location',
                'loan_type',
                'approved_by'
            ).order_by('employee__employee_id')
            
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if start_date:
                queryset = queryset.filter(loan_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(loan_date__lte=end_date)
            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if loan_type_id:
                queryset = queryset.filter(loan_type__id=loan_type_id)

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)
            
            queryset = queryset.order_by('-loan_date')
            
            if not queryset.exists():
                return Response(
                    {"error": "No loan data found for the specified criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            wb = Workbook()
            ws = wb.active
            ws.title = "Employee Loans"
            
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
            
            ws.merge_cells('A1:Q1')
            ws['A1'] = f"{company.name.upper()} - Employee Loan Report"
            ws['A1'].font = title_font
            ws['A1'].alignment = title_alignment
            
            filter_info = f"Generated: {localtime(now()).strftime('%Y-%m-%d %H:%M:%S')}"
            if employee_id:
                emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
                if emp:
                    filter_info += f" | Employee: {emp.employee_full_name()} ({employee_id})"
            if status_filter:
                filter_info += f" | Status: {status_filter}"
            if start_date or end_date:
                filter_info += f" | Period: {start_date or 'Start'} to {end_date or 'Present'}"
            
            ws.merge_cells('A2:Q2')
            ws['A2'] = filter_info
            ws['A2'].alignment = Alignment(horizontal="center")
            
            total_loans = queryset.count()
            total_amount = queryset.aggregate(Sum('loan_amount'))['loan_amount__sum'] or 0
            total_paid = queryset.aggregate(Sum('total_paid'))['total_paid__sum'] or 0
            total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
            ws.merge_cells('A4:Q4')
            summary_text = (f"Summary: Total Loans: {total_loans} | "
                        f"Total Amount: {total_amount:,.2f} | "
                        f"Total Paid: {total_paid:,.2f} | "
                        f"Outstanding: {total_outstanding:,.2f}")
            ws['A4'] = summary_text
            ws['A4'].font = Font(bold=True)
            ws['A4'].alignment = Alignment(horizontal="center")
            
            headers = [
                'S/N',
                'Employee ID',
                'Employee Name',
                'Department',
                'Designation',
                'Location',
                'Loan Type',
                'Loan Date',
                'Repayment Start',
                'Amount',
                'Interest Rate',
                'Installments',
                'Installment Amount',
                'Total Paid',
                'Balance',
                'Status',
                'Approved By',
                'Approved Date',
                'Remarks'
            ]
            
            row = 6
            for col, header in enumerate(headers, start=1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = border
            
            row = 7
            for idx, loan in enumerate(queryset, start=1):
                ws.cell(row=row, column=1, value=idx)
                ws.cell(row=row, column=2, value=loan.employee.employee_id)
                ws.cell(row=row, column=3, value=loan.employee.employee_full_name())
                ws.cell(row=row, column=4, value=loan.employee.employee_department.name if loan.employee.employee_department else 'N/A')
                ws.cell(row=row, column=5, value=loan.employee.employee_designation.title if loan.employee.employee_designation else 'N/A')
                ws.cell(row=row, column=6, value=loan.employee.employee_working_location.name if loan.employee.employee_working_location else 'N/A')
                ws.cell(row=row, column=7, value=loan.loan_type.loan_name)
                ws.cell(row=row, column=8, value=loan.loan_date.strftime('%Y-%m-%d'))
                ws.cell(row=row, column=9, value=loan.repayment_start_date.strftime('%Y-%m-%d') if loan.repayment_start_date else 'N/A')
                ws.cell(row=row, column=10, value=float(loan.loan_amount))
                ws.cell(row=row, column=11, value=float(loan.interest_rate))
                ws.cell(row=row, column=12, value=loan.total_installments)
                ws.cell(row=row, column=13, value=float(loan.installment_amount))
                ws.cell(row=row, column=14, value=float(loan.total_paid))
                ws.cell(row=row, column=15, value=float(loan.remaining_balance))
                ws.cell(row=row, column=16, value=loan.get_status_display())
                ws.cell(row=row, column=17, value=loan.approved_by.employee_full_name() if loan.approved_by else 'N/A')
                ws.cell(row=row, column=18, value=loan.approved_at.strftime('%Y-%m-%d %H:%M') if loan.approved_at else 'N/A')
                ws.cell(row=row, column=19, value=loan.remarks or '')
                
                for col in range(1, 20):
                    cell = ws.cell(row=row, column=col)
                    cell.border = border
                    if col == 1:
                        cell.alignment = Alignment(horizontal="center")
                    elif col in [10, 13, 14, 15]:
                        cell.alignment = Alignment(horizontal="right")
                        cell.number_format = '#,##0.00'
                    elif col == 11:
                        cell.alignment = Alignment(horizontal="center")
                        cell.number_format = '0.00"%"'
                    elif col == 12:
                        cell.alignment = Alignment(horizontal="center")
                
                row += 1

            totals_row = row
            ws.cell(row=totals_row, column=1, value='TOTAL').font = Font(bold=True)
            ws.cell(row=totals_row, column=10, value=float(total_amount)).font = Font(bold=True)
            ws.cell(row=totals_row, column=10).number_format = '#,##0.00'
            ws.cell(row=totals_row, column=14, value=float(total_paid)).font = Font(bold=True)
            ws.cell(row=totals_row, column=14).number_format = '#,##0.00'
            ws.cell(row=totals_row, column=15, value=float(total_outstanding)).font = Font(bold=True)
            ws.cell(row=totals_row, column=15).number_format = '#,##0.00'
            
            totals_fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
            for col in range(1, 20):
                cell = ws.cell(row=totals_row, column=col)
                cell.fill = totals_fill
                cell.border = border
                if col in [10, 14, 15]:
                    cell.alignment = Alignment(horizontal="right")
                elif col == 1:
                    cell.alignment = Alignment(horizontal="center")
            
            column_widths = {
                'A': 6,   # S/N
                'B': 12,  # Employee ID
                'C': 20,  # Employee Name
                'D': 15,  # Department
                'E': 15,  # Designation
                'F': 15,  # Location
                'G': 15,  # Loan Type
                'H': 12,  # Loan Date
                'I': 15,  # Repayment Start
                'J': 12,  # Amount
                'K': 12,  # Interest Rate
                'L': 12,  # Installments
                'M': 15,  # Installment Amount
                'N': 12,  # Total Paid
                'O': 12,  # Balance
                'P': 15,  # Status
                'Q': 20,  # Approved By
                'R': 18,  # Approved Date
                'S': 30   # Remarks
            }
            
            for col_letter, width in column_widths.items():
                ws.column_dimensions[col_letter].width = width
            
            ws.freeze_panes = 'B7'
            
            buffer = io.BytesIO()
            wb.save(buffer)
            
            buffer.seek(0)
            response = HttpResponse(
                buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            filename = f'{company.name}_Employee_Loans_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.xlsx'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
        
        except Exception:
            raise