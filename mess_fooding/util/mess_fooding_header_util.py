import io,os
import logging
from decimal import Decimal
from django.db.models import DecimalField, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.db import transaction
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    BaseDocTemplate, Flowable, Frame, Image, NextPageTemplate, PageBreak, PageTemplate, Paragraph,
    SimpleDocTemplate, Spacer, Table, TableStyle,
)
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
from service_payroll.models import PayPeriod, PayrollRecord
from service_payroll.reports.base.payroll_records import EXCLUDED_RUN_STATUSES
from service_payroll.utils.utils_payroll.payroll_location import (
    EMPLOYEE_LOCATION_SELECT, payroll_location_name,
)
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


class _VerticalLabel(Flowable):
    """Text rotated 90° to read bottom-to-top — an axis label down a table's side."""

    def __init__(self, text, font_name='Helvetica-Bold', font_size=8):
        super().__init__()
        self.text = text
        self.font_name = font_name
        self.font_size = font_size

    def wrap(self, available_width, available_height):
        self.width = self.font_size + 2
        self.height = stringWidth(self.text, self.font_name, self.font_size)
        return self.width, self.height

    def draw(self):
        canvas = self.canv
        canvas.saveState()
        canvas.rotate(90)
        canvas.setFont(self.font_name, self.font_size)
        # Rotated, x runs up the cell and y runs to the left; the baseline sits near the
        # cell's right edge so the glyphs fill the column.
        canvas.drawString(0, -(self.width - 2), self.text)
        canvas.restoreState()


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

    # ── PDF export ───────────────────────────────────────────────────────────
    #
    # One location's report (the detail page's download) and the pay-period summary share
    # the same pieces: the scoped header queryset, the per-header context, and the elements
    # that draw one report. The summary is a disbursement grid followed by each location's
    # report on its own pages, built exactly as the single download builds it.

    def _export_headers(self, pay_period_pk, header_pks=None):
        """The caller's headers for a pay period, prefetched for the export."""
        debited_qs = MessFoodingDebited.objects.select_related(
            'employee', *(f'employee__{path}' for path in EMPLOYEE_LOCATION_SELECT)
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

        if header_pks is not None:
            headers = headers.filter(pk__in=header_pks)
        return headers

    @staticmethod
    def _period_salary_locations(pay_period_pk, headers):
        """
        ``{employee pk: location name}`` — each charged employee's salary location *for this
        pay period*, as frozen on their payroll record.

        A record's ``payroll_location`` is snapshotted at calculation (salary location, else
        working location) and corrected in place by an admin, so it is what that period was
        actually paid against; reading the employee instead would move past periods along with
        every later transfer. Cancelled runs are ignored, as in the payroll reports, and where
        an employee sits in more than one run the latest wins.
        """
        employee_ids = {
            debit.employee_id for header in headers for debit in header.mess_fooding_debited.all()
        }
        if not employee_ids:
            return {}
        records = (
            PayrollRecord.objects
            .filter(payroll_run__pay_period_id=pay_period_pk, employee_id__in=employee_ids,
                    payroll_location__isnull=False)
            .exclude(payroll_run__status__in=EXCLUDED_RUN_STATUSES)
            .order_by('payroll_run_id', 'pk')
            .values_list('employee_id', 'payroll_location__name')
        )
        return dict(records)

    def _build_context(self, headers, payroll_collections, salary_locations=None):
        """The report context for ``headers`` (a non-empty list or queryset).

        ``salary_locations`` is :meth:`_period_salary_locations` for these headers; computed
        here when not given.
        """
        headers = list(headers)
        if salary_locations is None:
            salary_locations = self._period_salary_locations(headers[0].pay_period_id, headers)
        location_names = []
        table_data = {}
        summary = {}  # keyed by employee's salary location for the period

        for header in headers:
            location_name = header.mess_fooding.location.name
            location_names.append(location_name)

            total_credited = sum(c.amount for c in header.mess_fooding_credited.all())

            debited_entries = []
            total_debited = 0
            for sn, debit in enumerate(header.mess_fooding_debited.all(), start=1):
                # The period's payroll record when payroll has run; until then (mess fooding is
                # usually settled before payroll) the employee's current salary location, else
                # working location — the same rule payroll itself applies.
                emp_loc = (
                    salary_locations.get(debit.employee_id)
                    or payroll_location_name(debit.employee, default='N/A')
                )
                debited_entries.append({
                    'sn': sn,
                    'employee_id': debit.employee.employee_id,
                    'employee_name': debit.employee.employee_full_name(),
                    'location': emp_loc,
                    'salary_location': emp_loc,
                    'amount': debit.amount,
                })
                total_debited += debit.amount

                if emp_loc not in summary:
                    summary[emp_loc] = {'total_debited': 0}
                summary[emp_loc]['total_debited'] += debit.amount

            # Sorted in Python rather than with .order_by(), which would bypass the prefetch
            # and query once per header.
            credited_entries = []
            credits = sorted(header.mess_fooding_credited.all(), key=lambda c: (c.date, c.pk))
            for sn, credit in enumerate(credits, start=1):
                credited_entries.append({
                    'sn': sn,
                    'date': credit.date,
                    'amount': credit.amount,
                })

            # What payroll actually withheld against each header, and on which voucher. The
            # export used to end at "total debited" — what the sheet asked for — with nothing
            # saying whether the money was ever collected.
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

        return {
            'header_information': {
                'title': 'Mess Fooding Adjustment',
                'company_logo': headers[0].mess_fooding.company.logo,
                'pay_period_name': headers[0].pay_period.period_name,
                'locations': location_names,
            },
            'table_data': table_data,
            'summary': summary,
            'grand_total_credited': grand_total_credited,
            'grand_total_debited':  grand_total_debited,
            'grand_total_collected_by_payroll': grand_total_collected,
        }

    def export_context(self, pay_period_pk, mess_fooding_header_pk=None):
        header_pks = [mess_fooding_header_pk] if mess_fooding_header_pk else None
        headers = list(self._export_headers(pay_period_pk, header_pks))
        if not headers:
            return {}
        # Resolved once for every header in the export rather than inside the loop.
        payroll_collections = collections_for_headers([h.pk for h in headers])
        return self._build_context(
            headers, payroll_collections,
            self._period_salary_locations(pay_period_pk, headers),
        )

    def export_pdf(self, pay_period_pk, mess_fooding_header_pk=None):
        context = self.export_context(pay_period_pk, mess_fooding_header_pk)
        if not context:
            return None
        return self._generate_pdf(context)

    def export_summary_pdf(self, pay_period_pk, header_pks=None, company_id=None):
        """
        One PDF for a pay period: a first page summarising each location's disbursements,
        then every location's own report, each starting on a new page.

        ``header_pks`` narrows it to those headers (still within the caller's scope); None
        means every header of the period. Returns None when nothing matches.
        """
        headers = self._export_headers(pay_period_pk, header_pks)
        if company_id:
            headers = headers.filter(mess_fooding__company__id=company_id)
        headers = list(headers.order_by('mess_fooding__location__name', 'pk'))
        if not headers:
            return None

        payroll_collections = collections_for_headers([h.pk for h in headers])
        salary_locations = self._period_salary_locations(pay_period_pk, headers)
        contexts = [
            self._build_context([header], payroll_collections, salary_locations)
            for header in headers
        ]

        buffer = io.BytesIO()
        doc = self._mixed_orientation_doc(buffer)
        styles = self._pdf_styles()

        # The summary is a wide matrix, so its page is landscape; the location reports that
        # follow keep the portrait layout of the single-location download.
        elements = self._summary_elements(
            contexts, doc.landscape_width, doc.landscape_height, styles,
        )
        elements.append(NextPageTemplate('portrait'))
        for context in contexts:
            elements.append(PageBreak())
            elements.extend(self._report_elements(context, doc, styles))

        self._build_pdf(doc, elements)
        buffer.seek(0)
        return buffer

    # ── PDF building blocks ──

    @staticmethod
    def _pdf_doc(buffer):
        return SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=20,
            leftMargin=20,
            topMargin=10,
            bottomMargin=50,
        )

    @staticmethod
    def _mixed_orientation_doc(buffer):
        """A doc whose first page is landscape A4 and whose later pages are portrait A4.

        ``doc.width`` is the portrait frame's width (what the location reports lay out
        against); ``doc.landscape_width`` / ``doc.landscape_height`` are the landscape
        frame's usable size.
        """
        margins = dict(rightMargin=20, leftMargin=20, topMargin=10, bottomMargin=50)
        doc = BaseDocTemplate(buffer, pagesize=A4, **margins)

        def frame(pagesize, frame_id):
            page_w, page_h = pagesize
            return Frame(
                margins['leftMargin'], margins['bottomMargin'],
                page_w - margins['leftMargin'] - margins['rightMargin'],
                page_h - margins['topMargin'] - margins['bottomMargin'],
                id=frame_id, leftPadding=6, rightPadding=6, topPadding=6, bottomPadding=6,
            )

        landscape_size = landscape(A4)
        doc.addPageTemplates([
            PageTemplate(id='landscape', frames=[frame(landscape_size, 'landscape')], pagesize=landscape_size),
            PageTemplate(id='portrait', frames=[frame(A4, 'portrait')], pagesize=A4),
        ])
        # The frames mirror SimpleDocTemplate's (margins, 6pt padding), so doc.width - what
        # every portrait table is sized against - matches the single-location download. The
        # landscape width is the frame's usable width, inside the padding.
        doc.landscape_width = landscape_size[0] - margins['leftMargin'] - margins['rightMargin'] - 12
        doc.landscape_height = landscape_size[1] - margins['topMargin'] - margins['bottomMargin'] - 12
        return doc

    def _build_pdf(self, doc, elements):
        doc.build(
            elements,
            canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs),
        )

    @staticmethod
    def _pdf_styles():
        sample = getSampleStyleSheet()
        return {
            'title': ParagraphStyle(
                'MFTitle', parent=sample['Heading1'],
                fontSize=16, alignment=TA_CENTER,
                fontName='Helvetica-Bold', spaceAfter=0,
            ),
            'subtitle': ParagraphStyle(
                'MFSubtitle', parent=sample['Normal'],
                fontSize=9, alignment=TA_CENTER,
                textColor=colors.grey, fontName='Helvetica',
            ),
            'section': ParagraphStyle(
                'MFSection', fontSize=10, alignment=TA_LEFT,
                fontName='Helvetica-Bold', textColor=colors.black,
                spaceBefore=10, spaceAfter=4,
            ),
            'header_cell': ParagraphStyle(
                'MFHeaderCell', fontSize=8, alignment=TA_CENTER,
                textColor=colors.black, fontName='Helvetica-Bold', leading=10,
            ),
            'data_cell': ParagraphStyle(
                'MFDataCell', fontSize=8, alignment=TA_LEFT,
                textColor=colors.black, fontName='Helvetica', leading=10,
            ),
            'amount_cell': ParagraphStyle(
                'MFAmountCell', fontSize=8, alignment=TA_RIGHT,
                textColor=colors.black, fontName='Helvetica', leading=10,
            ),
            'total_label': ParagraphStyle(
                'MFTotalLabel', fontSize=8, alignment=TA_LEFT,
                fontName='Helvetica-Bold', textColor=colors.black,
            ),
            'total_amount': ParagraphStyle(
                'MFTotalAmount', fontSize=8, alignment=TA_RIGHT,
                fontName='Helvetica-Bold', textColor=colors.black,
            ),
            'summary_title': ParagraphStyle(
                'MFSummaryTitle', fontSize=11, alignment=TA_LEFT,
                fontName='Helvetica-Bold', spaceBefore=10, spaceAfter=4,
            ),
        }

    @staticmethod
    def _header_band(width, styles, title, company_logo_field, subtitle_lines):
        """Company logo | title | Nexora logo, then centred subtitle lines."""
        elements = []
        if company_logo_field and field_file_exists(company_logo_field):
            company_logo_img = Image(read_field_file(company_logo_field), width=60, height=60)
            company_logo_img.hAlign = 'LEFT'
        else:
            company_logo_img = Spacer(1, 60)

        nexora_logo = NumberedCanvas.get_nexora_logo(width=60, height=60)

        header_table = Table(
            [[company_logo_img, Paragraph(title, styles['title']), nexora_logo]],
            colWidths=[70, width - 140, 70],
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
        for line in subtitle_lines:
            elements.append(Paragraph(line, styles['subtitle']))
        elements.append(Spacer(1, 15))
        return elements

    @staticmethod
    def _grand_table(width, rows):
        grand_col_w = 120
        grand_table = Table(rows, colWidths=[width - grand_col_w, grand_col_w])
        grand_table.setStyle(TableStyle([
            ('BACKGROUND',    (0, 0), (-1, -1), colors.Color(0.78, 0.87, 0.78)),
            ('GRID',          (0, 0), (-1, -1), 0.5, colors.grey),
            ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING',    (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('LEFTPADDING',   (0, 0), (-1, -1), 4),
            ('RIGHTPADDING',  (0, 0), (-1, -1), 4),
        ]))
        return grand_table

    @staticmethod
    def _location_matrix(contexts):
        """
        Cross-tab of collections: rows are the mess locations (headers), columns the
        employees' working locations, and each cell what the row's mess collected from
        employees of the column's location.
        """
        rows = []
        cells = {}
        employee_locations = set()
        for context in contexts:
            for mess_location, loc_data in context['table_data'].items():
                rows.append(mess_location)
                for entry in loc_data['debited_entries']:
                    key = (mess_location, entry['location'])
                    cells[key] = cells.get(key, Decimal('0.00')) + Decimal(entry['amount'])
                    employee_locations.add(entry['location'])

        # Sites that are both a mess and an employee location first, in row order, so they
        # line up on the diagonal; then the rest alphabetically, with no location last.
        columns = [row for row in rows if row in employee_locations]
        columns += sorted(employee_locations - set(columns) - {'N/A'})
        if 'N/A' in employee_locations and 'N/A' not in columns:
            columns.append('N/A')

        row_totals = {
            row: sum((cells.get((row, col), Decimal('0.00')) for col in columns), Decimal('0.00'))
            for row in rows
        }
        col_totals = {
            col: sum((cells.get((row, col), Decimal('0.00')) for row in rows), Decimal('0.00'))
            for col in columns
        }
        return {
            'rows': rows,
            'columns': columns,
            'cells': cells,
            'row_totals': row_totals,
            'col_totals': col_totals,
            'grand_total': sum(row_totals.values(), Decimal('0.00')),
        }

    @staticmethod
    def _matrix_amount(value):
        if not value:
            return ''
        value = Decimal(value)
        return f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"

    def _summary_elements(self, contexts, width, height, styles):
        """
        The summary page (landscape): a matrix of what each mess location collected from
        employees of each working location, with row totals (each mess location's total
        disbursement) and column totals (what each location's employees were charged).
        """
        first = contexts[0]['header_information']
        elements = self._header_band(
            width, styles,
            'Mess Fooding Disbursement Summary',
            first['company_logo'],
            [
                f"Pay Period: {first['pay_period_name']}",
                f"Location(s): {len(contexts)}",
            ],
        )

        matrix = self._location_matrix(contexts)
        rows, columns, cells = matrix['rows'], matrix['columns'], matrix['cells']

        n = len(columns)
        font_size = 8 if n <= 12 else 7 if n <= 18 else 6

        def style(name, bold=False, align=TA_LEFT):
            return ParagraphStyle(
                f'MFMatrix{name}', fontSize=font_size, leading=font_size + 2, alignment=align,
                fontName='Helvetica-Bold' if bold else 'Helvetica', textColor=colors.black,
            )

        head = style('Head', bold=True, align=TA_CENTER)
        head_left = style('HeadLeft', bold=True)
        name = style('Name', bold=True)
        cell = style('Cell', align=TA_RIGHT)
        bold_cell = style('BoldCell', bold=True, align=TA_RIGHT)

        label_w, first_w, total_w = 14, 95, 70
        grid_w = width - label_w
        loc_w = (grid_w - first_w - total_w) / max(n, 1)
        filler = [''] if not n else []  # keeps the grid's shape when nothing was collected
        last = max(n, 1) + 1  # index of the Total column
        light = colors.Color(0.93, 0.93, 0.93)

        # Axis captions, written as plain text outside the grid: "Employee Location" centred
        # over the location columns, "Disbursed At" running up the left of the rows.
        caption_style = ParagraphStyle(
            'MFMatrixColumnCaption', fontSize=font_size + 1, leading=font_size + 3,
            alignment=TA_CENTER, fontName='Helvetica-Bold',
            leftIndent=label_w + first_w, rightIndent=total_w, spaceAfter=3,
        )

        def column_caption():
            return Paragraph('Employee Location', caption_style)

        def matrix_table(row_names, with_total):
            """The matrix for ``row_names``; the Total Collected row only on the last part."""
            data = [
                [Paragraph('Location', head_left)]
                + [Paragraph(col, head) for col in columns]
                + filler
                + [Paragraph('Total Disbursement', head)],
            ]
            for row in row_names:
                data.append(
                    [Paragraph(row, name)]
                    + [Paragraph(self._matrix_amount(cells.get((row, col))), cell) for col in columns]
                    + filler
                    + [Paragraph(self._matrix_amount(matrix['row_totals'][row]) or '-', bold_cell)]
                )
            table_style = [
                ('BACKGROUND',    (0, 0), (-1, 0), colors.Color(0.85, 0.85, 0.85)),
                ('BACKGROUND',    (0, 1), (0, -1), light),
                ('BACKGROUND',    (last, 1), (last, -1), colors.Color(0.96, 0.72, 0.55)),
                ('GRID',          (0, 0), (-1, -1), 0.5, colors.grey),
                ('LINEBELOW',     (0, 0), (-1, 0), 1, colors.black),
                ('LINEBEFORE',    (last, 0), (last, -1), 1, colors.black),
                ('LINEAFTER',     (0, 0), (0, -1), 1, colors.black),
                ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING',    (0, 0), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ('LEFTPADDING',   (0, 0), (-1, -1), 3),
                ('RIGHTPADDING',  (0, 0), (-1, -1), 3),
            ]
            if with_total:
                total_idx = len(data)
                data.append(
                    [Paragraph('Total Collected', head_left)]
                    + [Paragraph(self._matrix_amount(matrix['col_totals'][col]) or '-', bold_cell)
                       for col in columns]
                    + filler
                    + [Paragraph(self._matrix_amount(matrix['grand_total']) or '-', bold_cell)]
                )
                table_style += [
                    ('BACKGROUND', (1, total_idx), (last - 1, total_idx), light),
                    ('LINEABOVE',  (0, total_idx), (-1, total_idx), 1, colors.black),
                ]
            grid = Table(data, colWidths=[first_w] + [loc_w] * max(n, 1) + [total_w])
            grid.setStyle(TableStyle(table_style))

            # An invisible layout table puts the vertical caption beside the grid.
            layout = Table(
                [[_VerticalLabel('Disbursed At', font_size=font_size + 1), grid]],
                colWidths=[label_w, grid_w],
            )
            layout.setStyle(TableStyle([
                ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN',         (0, 0), (0, 0), 'CENTER'),
                ('LEFTPADDING',   (0, 0), (-1, -1), 0),
                ('RIGHTPADDING',  (0, 0), (-1, -1), 0),
                ('TOPPADDING',    (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            return layout

        # The grid sits inside a layout cell, and a cell cannot split across pages, so the
        # matrix is cut into page-sized parts here, measured rather than estimated. Each part
        # repeats the captions and header row; only the last carries Total Collected.
        caption = column_caption()
        caption_h = caption.wrap(width, height)[1] + caption.getSpaceAfter()
        used = sum(element.wrap(width, height)[1] for element in elements)
        available = height - used - caption_h - 4
        start = 0
        while start < len(rows):
            count = 1
            while start + count < len(rows):
                ends = start + count + 1 == len(rows)
                candidate = matrix_table(rows[start:start + count + 1], with_total=ends)
                if candidate.wrap(width, available)[1] > available:
                    break
                count += 1
            end = start + count
            table = matrix_table(rows[start:end], with_total=end == len(rows))
            if end == len(rows) and count > 1 and table.wrap(width, available)[1] > available:
                # The rows fit but not with the total beneath them: leave the last row for a
                # final page so the total stays with at least one row.
                end -= 1
                table = matrix_table(rows[start:end], with_total=False)
            if start:
                elements.append(PageBreak())
            elements.append(column_caption())
            elements.append(table)
            start = end
            available = height - caption_h - 4
        return elements

    def _report_elements(self, context, doc, styles):
        """Every element of one report — what the single-header download prints."""
        header_cell_style = styles['header_cell']
        data_cell_style = styles['data_cell']
        amount_cell_style = styles['amount_cell']
        total_label_style = styles['total_label']
        total_amount_style = styles['total_amount']
        section_style = styles['section']
        summary_title_style = styles['summary_title']

        header_info = context['header_information']
        locations_text = ', '.join(header_info['locations']) if header_info['locations'] else 'All Locations'
        elements = self._header_band(
            doc.width, styles,
            header_info['title'],
            header_info['company_logo'],
            [
                f"Location(s): {locations_text}",
                f"Pay Period: {header_info['pay_period_name']}",
            ],
        )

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
                Paragraph('Salary Location',    header_cell_style),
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
        elements.append(self._grand_table(doc.width, grand_rows))
        return elements

    def _generate_pdf(self, context):
        buffer = io.BytesIO()
        doc = self._pdf_doc(buffer)
        self._build_pdf(doc, self._report_elements(context, doc, self._pdf_styles()))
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
