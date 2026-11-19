import io
from django.db.models import Sum
import openpyxl
from openpyxl.styles import Font, Alignment
from openpyxl.utils import get_column_letter
from rest_framework.exceptions import ValidationError
from ..models import MessFoodingHeader, MessFoodingCredited, MessFoodingDebited
from system_manager.utils.private_user_data import PrivateUserData

# Bulk upload is handled by the bulk_operations engine
# (mess_fooding/bulk_upload/specs/mess_fooding_debited.py); this sheet is an export only.

_ROW_CREDITED    = 1
_ROW_NET_BALANCE = 2
_ROW_DEBITED     = 3
_ROW_HEADER      = 5
_ROW_DATA_START  = 6

_COL_SN     = 1   # A
_COL_EMP    = 2   # B
_COL_DATE   = 3   # C
_COL_AMOUNT = 4   # D

_AMOUNT_COL_LETTER = get_column_letter(_COL_AMOUNT)


class MessFoodingDebitedExcelUtil:

    def __init__(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        self.request   = request
        self.companies = companies
        self.locations = locations

    def generate_export(self):
        """Returns `(buffer, filename)`."""
        company_id             = self.request.query_params.get('company_id')
        pay_period_id          = self.request.query_params.get('pay_period_id')
        mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')

        if not company_id:
            raise ValidationError("Company ID is required")
        if not pay_period_id:
            raise ValidationError("Pay Period ID is required")
        if not mess_fooding_header_id:
            raise ValidationError("Mess Fooding Header ID is required")

        header = MessFoodingHeader.objects.select_related(
            'mess_fooding__company', 'mess_fooding__location', 'pay_period'
        ).get(
            mess_fooding__company__in=self.companies,
            mess_fooding__location__in=self.locations,
            mess_fooding__company__id=company_id,
            pay_period__id=pay_period_id,
            pk=mess_fooding_header_id,
        )

        total_credited = MessFoodingCredited.objects.filter(
            mess_fooding_header=header
        ).aggregate(total=Sum('amount'))['total'] or 0

        existing_records = list(
            MessFoodingDebited.objects
            .filter(mess_fooding_header=header)
            .select_related('employee')
            .order_by('date', 'employee__employee_id')
            .values('employee__employee_id', 'date', 'amount')
        )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Mess Fooding Collection"

        self._build_sheet(ws, float(total_credited), existing_records)

        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        period_name = str(header.pay_period.period_name).replace(' ', '_')
        return buffer, f"Mess_Fooding_Collection_{period_name}.xlsx"

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_sheet(self, ws, total_credited, existing_records):
        _col = get_column_letter

        # ── Styles ──────────────────────────────────────────────────────
        info_label_font = Font(bold=True, size=11)
        info_value_font = Font(bold=True, size=11, color="1F4E79")
        net_value_font  = Font(bold=True, size=11, color="375623")
        table_hdr_font  = Font(bold=True, size=11)
        left            = Alignment(horizontal="left", vertical="center")

        al  = _AMOUNT_COL_LETTER
        last_row = max(_ROW_DATA_START, _ROW_DATA_START + len(existing_records) - 1)

        # ── Row 1: Total Disbursed ───────────────────────────────────────
        ws.merge_cells(f"A{_ROW_CREDITED}:C{_ROW_CREDITED}")
        ws.cell(_ROW_CREDITED, 1, "Total Disbursed Amount:").font      = info_label_font
        ws.cell(_ROW_CREDITED, 1).alignment = left

        cv = ws.cell(_ROW_CREDITED, _COL_AMOUNT, total_credited)
        cv.font          = info_value_font
        cv.number_format = '#,##0.00'
        cv.alignment     = left

        # ── Row 3: Total Collected ───────────────────────────────────────
        ws.merge_cells(f"A{_ROW_DEBITED}:C{_ROW_DEBITED}")
        ws.cell(_ROW_DEBITED, 1, "Total Collected Amount:").font      = info_label_font
        ws.cell(_ROW_DEBITED, 1).alignment = left

        sum_range = f"${al}${_ROW_DATA_START}:${al}${last_row}"
        dv_cell = ws.cell(_ROW_DEBITED, _COL_AMOUNT)
        dv_cell.value         = f"=SUM({sum_range})"
        dv_cell.font          = info_value_font
        dv_cell.number_format = '#,##0.00'
        dv_cell.alignment     = left

        # ── Row 2: Net Balance (Disbursed − Collected) ───────────────────
        ws.merge_cells(f"A{_ROW_NET_BALANCE}:C{_ROW_NET_BALANCE}")
        ws.cell(_ROW_NET_BALANCE, 1, "Net Balance:").font      = info_label_font
        ws.cell(_ROW_NET_BALANCE, 1).alignment = left

        nb = ws.cell(_ROW_NET_BALANCE, _COL_AMOUNT)
        nb.value         = f"=${al}${_ROW_CREDITED}-${al}${_ROW_DEBITED}"
        nb.font          = net_value_font
        nb.number_format = '#,##0.00'
        nb.alignment     = left

        # ── Row 5: Table column headers ──────────────────────────────────
        for col_idx, title in enumerate(
            ["S/N", "Employee ID", "Date (YYYY-MM-DD)", "Amount"],
            start=1,
        ):
            cell = ws.cell(_ROW_HEADER, col_idx, title)
            cell.font      = table_hdr_font
            cell.alignment = left

        # ── Records ──────────────────────────────────────────────────────
        for i, rec in enumerate(existing_records):
            row_idx = _ROW_DATA_START + i
            ws.cell(row_idx, _COL_SN, i + 1).alignment = left
            emp = ws.cell(row_idx, _COL_EMP, rec['employee__employee_id'])
            emp.alignment = left
            dt = ws.cell(row_idx, _COL_DATE, rec['date'])
            dt.alignment     = left
            dt.number_format = 'YYYY-MM-DD'
            amt = ws.cell(row_idx, _COL_AMOUNT, float(rec['amount']))
            amt.alignment     = left
            amt.number_format = '#,##0.00'

        # ── Column widths ────────────────────────────────────────────────
        ws.column_dimensions[_col(_COL_SN)].width     = 6
        ws.column_dimensions[_col(_COL_EMP)].width    = 20
        ws.column_dimensions[_col(_COL_DATE)].width   = 20
        ws.column_dimensions[_col(_COL_AMOUNT)].width = 16
        ws.row_dimensions[_ROW_HEADER].height = 20

        ws.freeze_panes = f"A{_ROW_DATA_START}"
