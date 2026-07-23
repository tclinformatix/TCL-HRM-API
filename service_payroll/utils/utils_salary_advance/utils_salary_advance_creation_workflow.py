import logging
from rest_framework.response import Response
from rest_framework import status
from ...serializers import (SalaryAdvanceSerializer,PayPeriodSerializer)
from ...models import (SalaryAdvance,PayPeriod)
from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import Company
from business_company.serializers import CompanyListSerializer
from django.utils import timezone
import io,os
from datetime import datetime
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from system_manager.utils.numbered_canvas import NumberedCanvas
from django.http import HttpResponse
from system_manager.utils.metadata_builder import MetadataBuilder
from signatory_bridge.client import ERPSignatoryClient

logger = logging.getLogger(__name__)

class SalaryAdvanceUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_employee_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        pay_period = self.request.query_params.get("pay_period")
        if static == "true":
            companies = PrivateUserData._get_user_company_and_location(self.request)[0]
            builder.add_choices("status",SalaryAdvance.STATUS_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if pay_period == "true":
            builder.add_pay_period(all=False)

        return builder.build()

    def create_salary_advance_request(self):
        data = self.request.data
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request})
        if serializer.is_valid():
            instance = serializer.save()
            # Deliberately not caught here: a failed ERP push means this
            # advance has no approval chain at all, which is worse than
            # failing the request — letting it propagate up through the
            # view's transaction.atomic() rolls back the SalaryAdvance
            # created above, and the view's own exception handler turns it
            # into a clean {"error": ...} response.
            self._push_erp_signatory(instance.id)
            # Re-serialize after the ERP push so signatory_details/
            # signatory_history (which query ERP) reflect the approval chain
            # that now actually exists, instead of the pre-push empty state.
            return SalaryAdvanceSerializer(instance, context={'request': self.request}).data
        else:
            return serializer.errors

    def create_employee_salary_advance_request(self):
        data = self.request.data
        data['employee'] = self.request.user.username
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request})
        if serializer.is_valid():
            instance = serializer.save()
            self._push_erp_signatory(instance.id)
            return SalaryAdvanceSerializer(instance, context={'request': self.request}).data
        else:
            return serializer.errors

    def _push_erp_signatory(self, salary_advance_id):
        """
        Create this salary advance's approval chain in ERP's signatory
        engine, which is the sole authority for approve/reject/override
        decisions from here on (see the generic /api/signatory/ endpoints in
        signatory_bridge.views) — no local SalaryAdvanceSignatoryApprovalLayer
        rows are created or consulted anywhere in this flow anymore.

        Raises on failure (does not swallow) — a salary advance that fails to
        get an ERP approval chain must not silently exist in 'PENDING' with
        no way to ever be approved; the caller lets this abort the creation
        transaction instead.
        """
        salary_advance = SalaryAdvance.objects.select_related(
            'employee', 'employee__employee_company'
        ).get(pk=salary_advance_id)

        if salary_advance.status != 'PENDING':
            # Already resolved (e.g. the requester is themselves the
            # top-level signatory) — nothing to route.
            return

        employee = salary_advance.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route salary advance {salary_advance_id} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )

        # HRM resolves *who* the current line manager(s) / department head(s)
        # are (the one thing the engine can't compute itself — no reporting-
        # hierarchy data on the ERP side); whether they're actually used as a
        # layer is entirely the engine's call
        # (allow_line_manager_first_signatory / allow_department_head_first_signatory).
        line_managers = salary_advance._get_line_managers(employee) or []
        department_heads = salary_advance._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]

        # company_id/status/payload create-or-update the HRMTaskSnapshot on
        # ERP's side synchronously as part of this same call — no dependency
        # on the async hrm_task outbox push having landed first.
        ERPSignatoryClient().create_approvals(
            task_type='salary_advance',
            hrm_object_id=salary_advance.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            status='pending',
            payload={
                'advance_amount': str(salary_advance.advance_amount),
                'reason': salary_advance.reason,
            },
        )

    def update_employee_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            data['employee'] = self.request.user.username
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                return {'error': 'Cannot update, as not in pending status'}
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def update_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                return {'error': 'Cannot update, as not in pending status'}
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def delete_salary_advance_request(self,salary_advance_pk):
        try:
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                return {'error':'Cannot cancel, as not in pending status'}
            instance.delete()
            return {'id':f'id:{salary_advance_pk} deleted'}
        except Exception as e:
            return {'error':f'Error deleting salary advance: {str(e)}'}

    # approve_salary_advance / reject_salary_advance / override_salary_advance_by_highest_layer
    # are gone — they were pure pass-throughs to ERPSignatoryClient with no
    # salary-advance-specific logic left, so they're now the generic
    # /api/signatory/<approval_pk>/approve/, /reject/, /override/ endpoints
    # (signatory_bridge.views) shared by every HRM task_type instead.

    # def export_advance_signatory_details(self,salary_advance_pk):

    #     try:
    #         salary_advance = SalaryAdvance.objects.select_related('employee','employee__employee_company','employee__employee_designation',
    #                                                               'employee__employee_department').get(pk=salary_advance_pk)
    #         company = Company.objects.get(pk=salary_advance.employee.employee_company.pk)
    #         return self.generate_salary_advance_pdf(salary_advance,company)

    #     except Exception as e:
    #         return Response({'error': f'Error fetching advance signatory details: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    # def generate_salary_advance_pdf(self, advance, company):
    
    #     buffer = io.BytesIO()
    #     doc = SimpleDocTemplate(
    #         buffer,
    #         pagesize=A4,
    #         rightMargin=0.5 * inch,
    #         leftMargin=0.5 * inch,
    #         topMargin=0.3 * inch,
    #         bottomMargin=0.7 * inch
    #     )

    #     styles = getSampleStyleSheet()
    #     story = []

    #     title_style = ParagraphStyle(
    #         'CustomTitle', parent=styles['Heading1'],
    #         fontSize=15, spaceAfter=10, alignment=1
    #     )
    #     subtitle_style = ParagraphStyle(
    #         'CustomSubtitle', parent=styles['Heading2'],
    #         fontSize=12, spaceAfter=10, alignment=1
    #     )
    #     cell_style = ParagraphStyle(
    #         'CellStyle', parent=styles['Normal'],
    #         fontSize=7, leading=9, alignment=0
    #     )
    #     cell_style_center = ParagraphStyle(
    #         'CellStyleCenter', parent=styles['Normal'],
    #         fontSize=7, leading=9, alignment=1
    #     )
    #     cell_style_right = ParagraphStyle(
    #         'CellStyleRight', parent=styles['Normal'],
    #         fontSize=7, leading=9, alignment=2
    #     )
    #     header_style = ParagraphStyle(
    #         'HeaderStyle', parent=styles['Normal'],
    #         fontSize=7, leading=9, alignment=1, textColor=colors.white
    #     )
    #     approval_name_style = ParagraphStyle(
    #         'ApprovalName', parent=styles['Normal'],
    #         fontSize=9, leading=11, alignment=1, fontName='Helvetica-Bold'
    #     )
    #     approval_detail_style = ParagraphStyle(
    #         'ApprovalDetail', parent=styles['Normal'],
    #         fontSize=7, leading=9, alignment=1, textColor=colors.grey
    #     )
    #     approval_date_style = ParagraphStyle(
    #         'ApprovalDate', parent=styles['Normal'],
    #         fontSize=7, leading=9, alignment=1, textColor=colors.black
    #     )

    #     # ── Header ──
    #     if company.logo and os.path.exists(company.logo.path):
    #         logo = Image(company.logo.path, width=70, height=70)
    #         logo.hAlign = 'LEFT'
    #     else:
    #         logo = Spacer(1, 70)

    #     company_title = Paragraph(f"{company.name.upper()}", title_style)
    #     nexora_logo = NumberedCanvas.get_nexora_logo()

    #     header_table = Table(
    #         [[logo, company_title, nexora_logo]],
    #         colWidths=[70, doc.width - 140, 70],
    #         rowHeights=70
    #     )
    #     header_table.setStyle(TableStyle([
    #         ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #         ('ALIGN', (0, 0), (0, 0), 'LEFT'),
    #         ('ALIGN', (1, 0), (1, 0), 'CENTER'),
    #         ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
    #         ('LEFTPADDING', (0, 0), (-1, -1), 0),
    #         ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    #     ]))
    #     story.append(header_table)
    #     story.append(Spacer(1, 5))

    #     # ── Title ──
    #     employee = advance.employee
    #     emp_name = employee.employee_full_name()
    #     emp_id = employee.employee_id
    #     story.append(Paragraph(f"Salary Advance for {emp_name} ({emp_id})", subtitle_style))
    #     story.append(Spacer(1, 15))

    #     # ── Advance Details Table (portrait-friendly widths) ──
    #     detail_headers = [
    #         Paragraph('<b>Advance Date</b>', header_style),
    #         Paragraph('<b>Advance Amt</b>', header_style),
    #         Paragraph('<b>Installments</b>', header_style),
    #         Paragraph('<b>Inst. Amt</b>', header_style),
    #         Paragraph('<b>Recovered</b>', header_style),
    #         Paragraph('<b>Remaining</b>', header_style),
    #         Paragraph('<b>Status</b>', header_style),
    #     ]
    #     detail_values = [
    #         Paragraph(advance.advance_date.strftime('%Y-%m-%d'), cell_style_center),
    #         Paragraph(f"{advance.advance_amount:,.2f}", cell_style_right),
    #         Paragraph(str(advance.recovery_installments), cell_style_center),
    #         Paragraph(f"{advance.installment_amount:,.2f}", cell_style_right),
    #         Paragraph(f"{advance.total_recovered:,.2f}", cell_style_right),
    #         Paragraph(f"{advance.remaining_balance:,.2f}", cell_style_right),
    #         Paragraph(advance.get_status_display(), cell_style_center),
    #     ]

    #     col_w = doc.width / 7
    #     detail_table = Table(
    #         [detail_headers, detail_values],
    #         colWidths=[col_w] * 7
    #     )
    #     detail_table.setStyle(TableStyle([
    #         ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
    #         ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
    #         ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    #         ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #         ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
    #     ]))
    #     story.append(detail_table)
    #     story.append(Spacer(1, 25))

    #     # ── Approval Section (only approved layers) ──
    #     all_approval_layers = advance.approval_layers.all().order_by('layer_order', 'pk')

    #     approved_blocks = []
    #     processed_layers = set()

    #     for layer in all_approval_layers:
    #         layer_key = (layer.layer_order, layer.layer_type)
    #         if layer_key in processed_layers:
    #             continue
    #         processed_layers.add(layer_key)

    #         if layer.layer_type in ('LINE_MANAGER', 'DEPARTMENT_HEAD'):
    #             same_level = all_approval_layers.filter(
    #                 layer_order=layer.layer_order,
    #                 layer_type=layer.layer_type
    #             )
    #             for sl in same_level:
    #                 if sl.status == 'Approved' and sl.action_by:
    #                     action_by = sl.action_by
    #                     approved_blocks.append({
    #                         'name': action_by.employee_full_name(),
    #                         'designation': action_by.employee_designation.title if action_by.employee_designation else '',
    #                         'department': action_by.employee_department.name if action_by.employee_department else '',
    #                         'action_date': sl.updated_at,
    #                     })
    #         else:
    #             if layer.status == 'Approved' and layer.action_by:
    #                 action_by = layer.action_by
    #                 approved_blocks.append({
    #                     'name': action_by.employee_full_name(),
    #                     'designation': action_by.employee_designation.title if action_by.employee_designation else '',
    #                     'department': action_by.employee_department.name if action_by.employee_department else '',
    #                     'action_date': layer.updated_at,
    #                 })

    #     if approved_blocks:
    #         story.append(Paragraph("<b>Approved By</b>", ParagraphStyle(
    #             'ApprovedByTitle', parent=styles['Normal'], fontSize=11, spaceAfter=10, alignment=0
    #         )))
    #         story.append(Spacer(1, 5))

    #         cards_per_row = 3
    #         card_width = doc.width / cards_per_row

    #         rows_of_cards = [
    #             approved_blocks[i:i + cards_per_row]
    #             for i in range(0, len(approved_blocks), cards_per_row)
    #         ]

    #         for row_blocks in rows_of_cards:
    #             row_cells = []
    #             for block in row_blocks:
    #                 action_date_str = ''
    #                 if block['action_date']:
    #                     action_date_str = block['action_date'].strftime('%Y-%m-%d %H:%M')

    #                 desg_dept = ', '.join(filter(None, [block['designation'], block['department']]))
    #                 line = '—' * 18

    #                 inner = Table([
    #                     [Paragraph(block['name'], approval_name_style)],
    #                     [Paragraph(desg_dept, approval_detail_style)],
    #                     [Paragraph(line, approval_detail_style)],
    #                     [Paragraph(action_date_str, approval_date_style)],
    #                 ], colWidths=[card_width - 10])

    #                 inner.setStyle(TableStyle([
    #                     ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #                     ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
    #                     ('TOPPADDING', (0, 0), (-1, -1), 2),
    #                     ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    #                     ('LEFTPADDING', (0, 0), (-1, -1), 4),
    #                     ('RIGHTPADDING', (0, 0), (-1, -1), 4),
    #                 ]))
    #                 row_cells.append(inner)

    #             while len(row_cells) < cards_per_row:
    #                 row_cells.append(Paragraph('', cell_style))

    #             approval_row_table = Table(
    #                 [row_cells],
    #                 colWidths=[card_width] * cards_per_row
    #             )
    #             approval_row_table.setStyle(TableStyle([
    #                 ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    #                 ('LEFTPADDING', (0, 0), (-1, -1), 0),
    #                 ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    #             ]))
    #             story.append(approval_row_table)
    #             story.append(Spacer(1, 10))

    #     # ── Build PDF ──
    #     doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
    #     buffer.seek(0)

    #     response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    #     response['Content-Disposition'] = f'attachment; filename="Salary_Advance_Signatory_Details_{employee.employee_id}_{timezone.now().strftime("%d/%m/%Y %I:%M:%S %p")}"'
    #     return response


    