import io,os
import logging
from decimal import Decimal
from django.db.models import DecimalField, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.db import transaction
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from ..models import (
    MessFoodingHeader, MessFooding, MessFoodingCredited, MessFoodingDebited,
    MessFoodingPayrollCollection,
)
from ..serializer.mess_fooding_header_serializer import (
    MessFoodingHeaderDetailSerializer, MessFoodingHeaderTableSerializer,
    MessFoodingHeaderCreateSerializer, MessFoodingHeaderUpdateSerializer,
)
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.numbered_canvas import NumberedCanvas
from service_payroll.serializers import PayPeriodListSerializer
from service_payroll.models import PayPeriod
from ..serializer.mess_fooding_serializer import MessFoodingListSerializer
from .mess_fooding_payroll_collection_util import collections_for_headers
from business_company.serializers import CompanyListSerializer
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from notification.utils.service import notification_service
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.metadata_builder import MetadataBuilder
from utils.storage_helpers import field_file_exists, read_field_file

logger = logging.getLogger(__name__)

#: The most headers one bulk submit / finalize request may name.
BULK_ACTION_LIMIT = 500


def _header_total(model):
    """Sum of `model.amount` for the outer header, as a correlated subquery (0 when none)."""
    total = (
        model.objects
        .filter(mess_fooding_header=OuterRef('pk'))
        .values('mess_fooding_header')
        .annotate(total=Sum('amount'))
        .values('total')[:1]
    )
    return Coalesce(
        Subquery(total), Value(Decimal('0.00')),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )


def with_totals(qs):
    """Headers annotated with what MessFoodingHeaderTableSerializer reads."""
    return qs.annotate(
        total_disbursed=_header_total(MessFoodingCredited),
        total_collectable=_header_total(MessFoodingDebited),
        total_collected=_header_total(MessFoodingPayrollCollection),
    )


class MessFoodingHeaderUtil(AuditLogMixin):

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations

    def utility_information(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get('static', 'false')
        pay_period = self.request.query_params.get('pay_period', 'false')
        mess_fooding = self.request.query_params.get('mess_fooding', 'false')

        if static == "true":
            builder.add_choices("status",MessFoodingHeader.STATUS_CHOICES)
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
        if pay_period == "true":
            builder.add_pay_period()
        if mess_fooding == "true":
            builder.add_mess_fooding()

        return builder.build()

    def fetch_mess_fooding_header(self):
        try:
            company_id = self.request.query_params.get('company_id')
            mess_fooding_id = self.request.query_params.get('mess_fooding_id')
            pay_period_id = self.request.query_params.get('pay_period_id')
            status = self.request.query_params.get('status')
            search = self.request.query_params.get('search')

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            
            qs = MessFoodingHeader.objects.filter(
                mess_fooding__company__id=company_id,
                mess_fooding__location__in=self.locations,
            ).select_related(
                'mess_fooding__company', 'mess_fooding__location', 'pay_period',
            ).order_by('-created_at')

            if mess_fooding_id:
                qs = qs.filter(mess_fooding__id=mess_fooding_id)
            if pay_period_id:
                qs = qs.filter(pay_period__id=pay_period_id)
            if status:
                qs = qs.filter(status=status)
            if search:
                qs = qs.filter(
                    Q(mess_fooding__company__name__icontains=search) |
                    Q(mess_fooding__location__name__icontains=search) |
                    Q(pay_period__period_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(with_totals(qs), self.request)
            # Resolved for the whole page at once — two queries, not two per row. See
            # MessFoodingHeaderListSerializer.get_payroll_collections.
            serializer = MessFoodingHeaderTableSerializer(
                page, many=True,
                context={
                    'payroll_collections': collections_for_headers(
                        [header.pk for header in page]
                    ),
                },
            )
            data = paginator.get_paginated_response(serializer.data)

            # A pay period's grand totals, across every matching header — not just this page —
            # for the list's footer row.
            if pay_period_id:
                fields = ('total_disbursed', 'total_collectable', 'total_collected')
                sums = with_totals(qs).aggregate(**{f'sum_{field}': Sum(field) for field in fields})
                sums = {field: sums[f'sum_{field}'] or Decimal('0.00') for field in fields}
                data['totals'] = {
                    **{key: f'{value:.2f}' for key, value in sums.items()},
                    'net_balance': f"{sums['total_disbursed'] - sums['total_collectable']:.2f}",
                }

            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingHeader',
                record_id='all'
            )

            return data

        except Exception:
            raise

    def get_mess_fooding_header(self, pk):
        try:
            instance = MessFoodingHeader.objects.select_related('mess_fooding').get(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
                pk=pk
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding.company.id, instance.mess_fooding.location.id)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='MessFoodingHeader',
                record_id=f"{pk}"
            )
            return MessFoodingHeaderDetailSerializer(instance).data
        except Exception:
            raise

    @transaction.atomic
    def create_mess_fooding_header(self):
        try:
            data = self.request.data.copy()
            serializer = MessFoodingHeaderCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            mess_fooding = serializer.validated_data['mess_fooding']
            PrivateUserData.can_action(self.request, mess_fooding.company_id, mess_fooding.location_id)
            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='MessFoodingHeader',
                record_id=f'{instance.pk}'
            )

            return MessFoodingHeaderDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def update_mess_fooding_header(self, pk):
        try:
            instance = MessFoodingHeader.objects.select_related('mess_fooding').get(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding.company.id, instance.mess_fooding.location.id)
            if instance.status != 'DRAFT':
                raise ValidationError(f"Mess Fooding Header is '{instance.status}' and cannot be edited.")
            data = self.request.data.copy()
            old_data = MessFoodingHeaderDetailSerializer(instance).data
            serializer = MessFoodingHeaderUpdateSerializer(instance, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            mess_fooding = serializer.validated_data.get('mess_fooding', instance.mess_fooding)
            PrivateUserData.can_action(self.request, mess_fooding.company_id, mess_fooding.location_id)
            updated = serializer.save()
            new_data = MessFoodingHeaderDetailSerializer(instance).data
            changes = self._get_changes(old_data, new_data)

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='MessFoodingHeader',
                record_id=str(updated.pk),
                changes=changes
            )

            return MessFoodingHeaderDetailSerializer(instance).data

        except Exception:
            raise

    @transaction.atomic
    def delete_mess_fooding_header(self, pk):
        try:
            instance = MessFoodingHeader.objects.select_related('mess_fooding').get(
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
                pk=pk,
            )
            PrivateUserData.can_action(self.request, instance.mess_fooding.company.id, instance.mess_fooding.location.id)
            if instance.status != 'DRAFT':
                raise ValidationError(f"Mess Fooding Header is '{instance.status}' and cannot be deleted.")
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='MessFoodingHeader',
                record_id=str(instance.pk)
            )
            instance.delete()
        except Exception:
            raise

    def export_context(self, pay_period_pk, mess_fooding_header_pk=None):
        try:
            debited_qs = MessFoodingDebited.objects.select_related(
                'employee', 'employee__employee_working_location'
            )

            # Scoped to the caller's companies and locations like every other read here: a pay
            # period spans every location of its company, and the export used to include them
            # all, checking access against whichever header happened to come first.
            headers = MessFoodingHeader.objects.select_related(
                'mess_fooding', 'mess_fooding__location', 'mess_fooding__company', 'pay_period'
            ).prefetch_related(
                'mess_fooding_credited',
                Prefetch('mess_fooding_debited', queryset=debited_qs),
            ).filter(
                pay_period__id=pay_period_pk,
                mess_fooding__company__in=self.companies,
                mess_fooding__location__in=self.locations,
            )

            if mess_fooding_header_pk:
                headers = headers.filter(pk=mess_fooding_header_pk)

            if not headers.exists():
                return {}

            company_logo = headers.first().mess_fooding.company.logo
            location_names = []
            table_data = {}
            summary = {}  # keyed by employee's working location

            # What payroll actually withheld against each header, and on which voucher. The
            # export used to end at "total debited" — what the sheet asked for — with nothing
            # saying whether the money was ever collected. Resolved once for every header in
            # the export rather than inside the loop.
            payroll_collections = collections_for_headers([h.pk for h in headers])

            for header in headers:
                location_name = header.mess_fooding.location.name
                location_names.append(location_name)

                total_credited = sum(c.amount for c in header.mess_fooding_credited.all())

                debited_entries = []
                total_debited = 0
                for sn, debit in enumerate(header.mess_fooding_debited.all(), start=1):
                    emp_loc = (
                        debit.employee.employee_working_location.name
                        if debit.employee.employee_working_location_id
                        else 'N/A'
                    )
                    debited_entries.append({
                        'sn': sn,
                        'employee_id': debit.employee.employee_id,
                        'employee_name': debit.employee.employee_full_name(),
                        'location': emp_loc,
                        'working_location': emp_loc,
                        'amount': debit.amount,
                    })
                    total_debited += debit.amount

                    if emp_loc not in summary:
                        summary[emp_loc] = {'total_debited': 0}
                    summary[emp_loc]['total_debited'] += debit.amount

                credited_entries = []
                for sn, credit in enumerate(header.mess_fooding_credited.all().order_by('date'), start=1):
                    credited_entries.append({
                        'sn': sn,
                        'date': credit.date,
                        'amount': credit.amount,
                    })

                collections = payroll_collections.get(header.pk, [])
                table_data[location_name] = {
                    'status': header.get_status_display(),
                    'debited_entries': debited_entries,
                    'credited_entries': credited_entries,
                    'total_credited': total_credited,
                    'total_debited': total_debited,
                    'payroll_collections': collections,
                    'total_collected_by_payroll': sum(
                        (Decimal(c['amount']) for c in collections), Decimal('0.00')
                    ),
                }

            grand_total_credited = sum(v['total_credited'] for v in table_data.values())
            grand_total_debited  = sum(v['total_debited']  for v in table_data.values())
            grand_total_collected = sum(
                (v['total_collected_by_payroll'] for v in table_data.values()), Decimal('0.00')
            )

            context = {
                'header_information': {
                    'title': 'Mess Fooding Adjustment',
                    'company_logo': company_logo,
                    'pay_period_name': headers.first().pay_period.period_name,
                    'locations': location_names,
                },
                'table_data': table_data,
                'summary': summary,
                'grand_total_credited': grand_total_credited,
                'grand_total_debited':  grand_total_debited,
                'grand_total_collected_by_payroll': grand_total_collected,
            }

            return context

        except Exception:
            raise

    def export_pdf(self, pay_period_pk, mess_fooding_header_pk=None):
        try:
            context = self.export_context(pay_period_pk, mess_fooding_header_pk)
            if not context:
                return None
            return self._generate_pdf(context)
        except Exception:
            raise

    def _generate_pdf(self, context):
        buffer = io.BytesIO()

        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=20,
            leftMargin=20,
            topMargin=10,
            bottomMargin=50,
        )

        styles = getSampleStyleSheet()

        title_style = ParagraphStyle(
            'MFTitle', parent=styles['Heading1'],
            fontSize=16, alignment=TA_CENTER,
            fontName='Helvetica-Bold', spaceAfter=0,
        )
        subtitle_style = ParagraphStyle(
            'MFSubtitle', parent=styles['Normal'],
            fontSize=9, alignment=TA_CENTER,
            textColor=colors.grey, fontName='Helvetica',
        )
        section_style = ParagraphStyle(
            'MFSection', fontSize=10, alignment=TA_LEFT,
            fontName='Helvetica-Bold', textColor=colors.black,
            spaceBefore=10, spaceAfter=4,
        )
        header_cell_style = ParagraphStyle(
            'MFHeaderCell', fontSize=8, alignment=TA_CENTER,
            textColor=colors.black, fontName='Helvetica-Bold', leading=10,
        )
        data_cell_style = ParagraphStyle(
            'MFDataCell', fontSize=8, alignment=TA_LEFT,
            textColor=colors.black, fontName='Helvetica', leading=10,
        )
        amount_cell_style = ParagraphStyle(
            'MFAmountCell', fontSize=8, alignment=TA_RIGHT,
            textColor=colors.black, fontName='Helvetica', leading=10,
        )
        total_label_style = ParagraphStyle(
            'MFTotalLabel', fontSize=8, alignment=TA_LEFT,
            fontName='Helvetica-Bold', textColor=colors.black,
        )
        total_amount_style = ParagraphStyle(
            'MFTotalAmount', fontSize=8, alignment=TA_RIGHT,
            fontName='Helvetica-Bold', textColor=colors.black,
        )
        summary_title_style = ParagraphStyle(
            'MFSummaryTitle', fontSize=11, alignment=TA_LEFT,
            fontName='Helvetica-Bold', spaceBefore=10, spaceAfter=4,
        )

        elements = []

        # Header band
        header_info = context['header_information']
        company_logo_field = header_info['company_logo']

        if company_logo_field and field_file_exists(company_logo_field):
            company_logo_img = Image(read_field_file(company_logo_field), width=60, height=60)
            company_logo_img.hAlign = 'LEFT'
        else:
            company_logo_img = Spacer(1, 60)

        nexora_logo = NumberedCanvas.get_nexora_logo(width=60, height=60)
        title = Paragraph(header_info['title'], title_style)

        header_table = Table(
            [[company_logo_img, title, nexora_logo]],
            colWidths=[70, doc.width - 140, 70],
        )
        header_table.setStyle(TableStyle([
            ('VALIGN',       (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN',        (0, 0), (0, 0),   'LEFT'),
            ('ALIGN',        (1, 0), (1, 0),   'CENTER'),
            ('ALIGN',        (2, 0), (2, 0),   'RIGHT'),
            ('LEFTPADDING',  (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 5))

        locations_text = ', '.join(header_info['locations']) if header_info['locations'] else 'All Locations'
        elements.append(Paragraph(f"Location(s): {locations_text}", subtitle_style))
        elements.append(Paragraph(f"Pay Period: {context['header_information']['pay_period_name']}", subtitle_style))
        elements.append(Spacer(1, 15))

        # Per-location tables
        sn_w, emp_id_w, loc_w, amount_w = 30, 65, 110, 75
        name_w = doc.width - sn_w - emp_id_w - loc_w - amount_w

        for location_name, loc_data in context['table_data'].items():
            elements.append(Paragraph(f"Location: {location_name} | Status: {loc_data['status']}", section_style))

            # Credited entries table for this location
            credited_entries = loc_data['credited_entries']
            if credited_entries:
                elements.append(Paragraph("Disbursement Breakdown", section_style))
                credit_amount_w = 80
                credit_rows = [[
                    Paragraph('S/N',    header_cell_style),
                    Paragraph('Date',   header_cell_style),
                    Paragraph('Amount', header_cell_style),
                ]]
                for entry in credited_entries:
                    credit_rows.append([
                        Paragraph(str(entry['sn']),                                      data_cell_style),
                        Paragraph(entry['date'].strftime('%d/%m/%Y'),                    data_cell_style),
                        Paragraph(f"{entry['amount']:,.2f}",                             amount_cell_style),
                    ])

                credit_total_idx = len(credit_rows)
                credit_rows.append([
                    Paragraph('', data_cell_style),
                    Paragraph('Total Disbursement', total_label_style),
                    Paragraph(f"{loc_data['total_credited']:,.2f}", total_amount_style),
                ])

                credit_table = Table(
                    credit_rows,
                    colWidths=[sn_w, doc.width - sn_w - credit_amount_w, credit_amount_w],
                    repeatRows=1,
                )
                credit_table.setStyle(TableStyle([
                    ('BACKGROUND',    (0, 0),                (-1, 0),                    colors.Color(0.85, 0.85, 0.85)),
                    ('GRID',          (0, 0),                (-1, credit_total_idx - 1), 0.5, colors.grey),
                    ('LINEABOVE',     (0, credit_total_idx), (-1, credit_total_idx),      1, colors.grey),
                    ('ROWBACKGROUNDS',(0, 1),                (-1, credit_total_idx - 1), [colors.white, colors.Color(0.95, 0.95, 0.95)]),
                    ('VALIGN',        (0, 0),                (-1, -1),                   'MIDDLE'),
                    ('TOPPADDING',    (0, 0),                (-1, -1),                   4),
                    ('BOTTOMPADDING', (0, 0),                (-1, -1),                   4),
                    ('LEFTPADDING',   (0, 0),                (-1, -1),                   4),
                    ('RIGHTPADDING',  (0, 0),                (-1, -1),                   4),
                ]))
                elements.append(credit_table)
                elements.append(Spacer(1, 8))

            elements.append(Paragraph("Collection Breakdown", section_style))
            rows = [[
                Paragraph('S/N',               header_cell_style),
                Paragraph('Employee ID',        header_cell_style),
                Paragraph('Employee Name',      header_cell_style),
                Paragraph('Working Location',   header_cell_style),
                Paragraph('Amount',             header_cell_style),
            ]]

            for entry in loc_data['debited_entries']:
                rows.append([
                    Paragraph(str(entry['sn']),          data_cell_style),
                    Paragraph(str(entry['employee_id']), data_cell_style),
                    Paragraph(entry['employee_name'],    data_cell_style),
                    Paragraph(entry['location'],         data_cell_style),
                    Paragraph(f"{entry['amount']:,.2f}", amount_cell_style),
                ])

            total_idx = len(rows)
            rows.append([
                Paragraph('', data_cell_style),
                Paragraph('', data_cell_style),
                Paragraph('', data_cell_style),
                Paragraph('Total Collection', total_label_style),
                Paragraph(f"{loc_data['total_debited']:,.2f}", total_amount_style),
            ])

            loc_table = Table(rows, colWidths=[sn_w, emp_id_w, name_w, loc_w, amount_w], repeatRows=1)
            loc_table.setStyle(TableStyle([
                ('BACKGROUND',    (0, 0),          (-1, 0),              colors.Color(0.85, 0.85, 0.85)),
                ('GRID',          (0, 0),          (-1, total_idx - 1),  0.5, colors.grey),
                ('LINEABOVE',     (0, total_idx),  (-1, total_idx),      1, colors.grey),
                ('ROWBACKGROUNDS',(0, 1),          (-1, total_idx - 1),  [colors.white, colors.Color(0.95, 0.95, 0.95)]),
                ('VALIGN',        (0, 0),          (-1, -1),             'MIDDLE'),
                ('TOPPADDING',    (0, 0),          (-1, -1),             4),
                ('BOTTOMPADDING', (0, 0),          (-1, -1),             4),
                ('LEFTPADDING',   (0, 0),          (-1, -1),             4),
                ('RIGHTPADDING',  (0, 0),          (-1, -1),             4),
            ]))
            elements.append(loc_table)
            elements.append(Spacer(1, 15))

            # What payroll actually withheld against this location, and where it went in the
            # ledger. "Total Collection" above is what the sheet asked for; this is what was
            # taken. They differ whenever a salary could not cover the deduction, and the
            # voucher is built from this figure, not that one — so both belong on the page.
            collections = loc_data.get('payroll_collections') or []
            if collections:
                elements.append(Paragraph("Collected by Payroll", summary_title_style))
                payroll_rows = [[
                    Paragraph('Payroll Run',   header_cell_style),
                    Paragraph('Employees',     header_cell_style),
                    Paragraph('Voucher',       header_cell_style),
                    Paragraph('Voucher Status',header_cell_style),
                    Paragraph('Collected',     header_cell_style),
                ]]
                for collection in collections:
                    payroll_rows.append([
                        Paragraph(collection['payroll_run_name'] or '-', data_cell_style),
                        Paragraph(str(collection['employee_count']),     data_cell_style),
                        Paragraph(collection['voucher_no'] or '-',       data_cell_style),
                        # No voucher yet is a real state, not a gap: the salary was withheld
                        # and the accrual has not posted. Say so rather than leaving a blank.
                        Paragraph(collection['voucher_status'] or 'Not posted', data_cell_style),
                        Paragraph(f"{Decimal(collection['amount']):,.2f}", amount_cell_style),
                    ])
                payroll_table = Table(
                    payroll_rows,
                    colWidths=[doc.width - 330, 60, 100, 90, 80],
                    repeatRows=1,
                )
                payroll_table.setStyle(TableStyle([
                    ('BACKGROUND',    (0, 0), (-1, 0),  colors.Color(0.85, 0.85, 0.85)),
                    ('GRID',          (0, 0), (-1, -1), 0.5, colors.grey),
                    ('ROWBACKGROUNDS',(0, 1), (-1, -1), [colors.white, colors.Color(0.95, 0.95, 0.95)]),
                    ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING',    (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ('LEFTPADDING',   (0, 0), (-1, -1), 4),
                    ('RIGHTPADDING',  (0, 0), (-1, -1), 4),
                ]))
                elements.append(payroll_table)
                elements.append(Spacer(1, 15))

        # Summary — total debited per employee's working location
        if context['summary']:
            elements.append(Paragraph("Summary by Employee Location", summary_title_style))

            summary_rows = [[
                Paragraph('Employee Location', header_cell_style),
                Paragraph('Total Disbursement',     header_cell_style),
            ]]
            for loc_name, totals in context['summary'].items():
                summary_rows.append([
                    Paragraph(loc_name,                          data_cell_style),
                    Paragraph(f"{totals['total_debited']:,.2f}", amount_cell_style),
                ])

            summary_col_w = 120
            summary_table = Table(
                summary_rows,
                colWidths=[doc.width - summary_col_w, summary_col_w],
                repeatRows=1,
            )
            summary_table.setStyle(TableStyle([
                ('BACKGROUND',    (0, 0), (-1, 0), colors.Color(0.85, 0.85, 0.85)),
                ('GRID',          (0, 0), (-1, -1), 0.5, colors.grey),
                ('ROWBACKGROUNDS',(0, 1), (-1, -1), [colors.white, colors.Color(0.95, 0.95, 0.95)]),
                ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING',    (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('LEFTPADDING',   (0, 0), (-1, -1), 4),
                ('RIGHTPADDING',  (0, 0), (-1, -1), 4),
            ]))
            elements.append(summary_table)
            elements.append(Spacer(1, 12))

        # Grand totals
        grand_col_w = 120
        grand_rows = [
            [
                Paragraph('Grand Disbursement',    total_label_style),
                Paragraph(f"{context['grand_total_credited']:,.2f}", total_amount_style),
            ],
            [
                Paragraph('Grand Collection',  total_label_style),
                Paragraph(f"{context['grand_total_debited']:,.2f}",  total_amount_style),
            ],
        ]
        # Only when there is something to say. A period whose payroll has not been approved
        # yet would otherwise show a 0.00 that reads as "payroll collected nothing" rather
        # than "payroll has not run".
        if context.get('grand_total_collected_by_payroll'):
            grand_rows.append([
                Paragraph('Collected by Payroll', total_label_style),
                Paragraph(
                    f"{context['grand_total_collected_by_payroll']:,.2f}", total_amount_style),
            ])
        grand_table = Table(
            grand_rows,
            colWidths=[doc.width - grand_col_w, grand_col_w],
        )
        grand_table.setStyle(TableStyle([
            ('BACKGROUND',    (0, 0), (-1, -1), colors.Color(0.78, 0.87, 0.78)),
            ('GRID',          (0, 0), (-1, -1), 0.5, colors.grey),
            ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING',    (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('LEFTPADDING',   (0, 0), (-1, -1), 4),
            ('RIGHTPADDING',  (0, 0), (-1, -1), 4),
        ]))
        elements.append(grand_table)

        doc.build(
            elements,
            canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs),
        )
        buffer.seek(0)
        return buffer

    # ── Submit / finalize ────────────────────────────────────────────────────
    #
    # One header and many share the same two steps; the bulk versions run each header in its
    # own transaction so one that cannot move (no entries, wrong status) does not hold back
    # the rest, and report per header what happened.

    def _scoped_header(self, pk, company_id=None):
        """A header the caller may act on, or MessFoodingHeader.DoesNotExist."""
        qs = MessFoodingHeader.objects.select_related(
            'mess_fooding__company', 'mess_fooding__location', 'pay_period',
        ).filter(
            mess_fooding__company__in=self.companies,
            mess_fooding__location__in=self.locations,
        )
        if company_id:
            qs = qs.filter(mess_fooding__company__id=company_id)
        instance = qs.get(pk=pk)
        PrivateUserData.can_action(self.request, instance.mess_fooding.company.id, instance.mess_fooding.location.id)
        return instance

    def _submit(self, instance):
        if not MessFoodingDebited.objects.filter(mess_fooding_header=instance).exists():
            raise ValidationError("No Employees added. Cannot submit")
        if instance.status != 'DRAFT':
            raise ValidationError(
                f"Cannot submit. Header is already in '{instance.get_status_display()}' status."
            )

        instance.status = 'SUBMITTED'
        instance.save(update_fields=['status', 'updated_at'])
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='MessFoodingHeader',
            record_id=str(instance.pk),
            changes={'status': {'old': 'Draft', 'new': 'Submitted'}}
        )

    def _finalize(self, instance):
        if instance.status != 'SUBMITTED':
            raise ValidationError(
                f"Cannot finalize. Header is already in '{instance.get_status_display()}' status."
            )

        instance.status = 'FINALIZED'
        instance.save(update_fields=['status', 'updated_at'])
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='MessFoodingHeader',
            record_id=str(instance.pk),
            changes={'status': {'old': 'Submitted', 'new': 'Finalized'}}
        )

    def _notify_finalizers(self, headers):
        """Tell everyone who can finalize that `headers` are waiting — one notification."""
        permissions = Permission.objects.filter(
            feature__name='mess-fooding-management',
            action__name__in=['finalize']
        )
        users = ManagePermission.get_users_with_permission(permissions)
        company = headers[0].mess_fooding.company

        if len(headers) == 1:
            header = headers[0]
            link = f'mess-fooding/mess-fooding-management/{header.pk}?company={company.pk}'
            description = (
                f"Finalize Mess Fooding Record for the pay period: {header.pay_period.period_name}. "
                f"Location: {header.mess_fooding.location.name}"
            )
        else:
            periods = {header.pay_period_id: header.pay_period.period_name for header in headers}
            link = f'mess-fooding/mess-fooding-management?company={company.pk}'
            if len(periods) == 1:
                link += f'&pay_period_id={next(iter(periods))}'
            locations = ', '.join(sorted({header.mess_fooding.location.name for header in headers}))
            description = (
                f"Finalize {len(headers)} Mess Fooding Records for the pay period: "
                f"{', '.join(sorted(periods.values()))}. Locations: {locations}"
            )

        notification = notification_service.create_notification(
            title="Finalize Mess Fooding Records",
            description=description,
            link=notification_service.generate_link(link),
            company=company,
        )
        notification_service.send_to_multiple_users(notification=notification, users=users)

    @transaction.atomic
    def submit_mess_fooding_header(self, pk):
        instance = self._scoped_header(pk)
        self._submit(instance)
        self._notify_finalizers([instance])
        return MessFoodingHeaderDetailSerializer(instance).data

    @transaction.atomic
    def finalize_mess_fooding_header(self, pk):
        instance = self._scoped_header(pk)
        self._finalize(instance)
        return MessFoodingHeaderDetailSerializer(instance).data

    def _bulk(self, step, done_message):
        """
        Run `step` on every header in `request.data['ids']`, each in its own transaction.

        Returns `(payload, headers that moved)`. A header that is missing, outside the
        caller's scope or in the wrong status is reported, not raised.
        """
        company_id = self.request.data.get('company_id')
        ids = self.request.data.get('ids')
        if not company_id:
            raise ValidationError("Company ID is required")
        if not isinstance(ids, list) or not ids:
            raise ValidationError("Select at least one mess fooding header.")
        if len(ids) > BULK_ACTION_LIMIT:
            raise ValidationError(f"At most {BULK_ACTION_LIMIT} headers can be processed at once.")
        PrivateUserData.can_action(self.request, company_id)

        results, moved = [], []
        for pk in dict.fromkeys(ids):
            row = {'id': pk, 'location': None, 'pay_period': None}
            try:
                with transaction.atomic():
                    instance = self._scoped_header(pk, company_id=company_id)
                    row['location'] = instance.mess_fooding.location.name
                    row['pay_period'] = instance.pay_period.period_name
                    step(instance)
            except (MessFoodingHeader.DoesNotExist, ValueError, TypeError):
                row.update(success=False, message='Not found, or outside the locations you can manage.')
            except (ValidationError, DjangoValidationError) as e:
                row.update(success=False, message=flatten_error(e))
            except Exception as e:
                logger.error(f"Bulk action failed for mess fooding header {pk}: {flatten_error(e)}", exc_info=True)
                row.update(success=False, message=f'Could not be processed: {flatten_error(e)}')
            else:
                moved.append(instance)
                row.update(success=True, status=instance.get_status_display(), message=done_message)
            results.append(row)

        succeeded = len(moved)
        return {
            'results': results,
            'success_count': succeeded,
            'failed_count': len(results) - succeeded,
        }, moved

    def bulk_submit_mess_fooding_headers(self):
        payload, moved = self._bulk(self._submit, 'Submitted for finalization.')
        if moved:
            # One notification for the batch, not one per header.
            self._notify_finalizers(moved)
        payload['message'] = f"{payload['success_count']} of {len(payload['results'])} header(s) submitted."
        return payload

    def bulk_finalize_mess_fooding_headers(self):
        payload, _moved = self._bulk(self._finalize, 'Finalized.')
        payload['message'] = f"{payload['success_count']} of {len(payload['results'])} header(s) finalized."
        return payload
