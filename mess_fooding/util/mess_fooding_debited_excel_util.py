import io
from django.db.models import Sum
import openpyxl
from openpyxl.styles import Font, Alignment
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from rest_framework.exceptions import ValidationError
from ..models import MessFoodingHeader, MessFoodingCredited, MessFoodingDebited
from system_manager.utils.private_user_data import PrivateUserData

_TEMPLATE_ROWS = 100

_ROW_CREDITED   = 1
_ROW_DEBITED    = 2
_ROW_HEADER     = 4
_ROW_DATA_START = 5
_ROW_DATA_END   = _ROW_DATA_START + _TEMPLATE_ROWS - 1   # 104
_ROW_REMAINING  = _ROW_DATA_END + 2                       # 106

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

    def generate_template(self):
        company_id             = self.request.query_params.get('company_id')
        pay_period_id          = self.request.query_params.get('pay_period_id')
        mess_fooding_header_id = self.request.query_params.get('mess_fooding_header_id')

        if not company_id:
            raise ValidationError("Company ID is required")
        if not pay_period_id:
            raise ValidationError("Pay Period ID is required")
        if not mess_fooding_header_id:
            raise ValidationError("Mess Fooding Header ID is required")

        qs = MessFoodingHeader.objects.filter(
            mess_fooding__company__in=self.companies,
            mess_fooding__location__in=self.locations,
            mess_fooding__company__id=company_id,
            pay_period__id=pay_period_id,
            pk=mess_fooding_header_id,
        )

        header = qs.select_related(
            'mess_fooding__company', 'mess_fooding__location', 'pay_period'
        ).first()

        total_credited = MessFoodingCredited.objects.filter(
            mess_fooding_header=header
        ).aggregate(total=Sum('amount'))['total'] or 0 if header else 0

        total_debited = MessFoodingDebited.objects.filter(
            mess_fooding_header=header
        ).aggregate(total=Sum('amount'))['total'] or 0 if header else 0

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Mess Fooding Debited"

        self._build_sheet(ws, float(total_credited), float(total_debited))

        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)
        return buffer

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_sheet(self, ws, total_credited, total_debited):
        _col = get_column_letter

        # ── Styles ──────────────────────────────────────────────────────
        info_label_font = Font(bold=True, size=11)
        info_value_font = Font(bold=True, size=11, color="1F4E79")
        table_hdr_font  = Font(bold=True, size=11)
        remaining_font  = Font(bold=True, size=11, color="C00000")
        left            = Alignment(horizontal="left", vertical="center")

        # ── Row 1: Total Credited ────────────────────────────────────────
        ws.merge_cells(f"A{_ROW_CREDITED}:C{_ROW_CREDITED}")
        lbl = ws.cell(_ROW_CREDITED, 1, "Total Credited Amount:")
        lbl.font      = info_label_font
        lbl.alignment = left

        cv = ws.cell(_ROW_CREDITED, _COL_AMOUNT, total_credited)
        cv.font          = info_value_font
        cv.number_format = '#,##0.00'
        cv.alignment     = left

        # ── Row 2: Already Debited (live — updates as user enters amounts) ─
        ws.merge_cells(f"A{_ROW_DEBITED}:C{_ROW_DEBITED}")
        lbl2 = ws.cell(_ROW_DEBITED, 1, "Already Debited Amount:")
        lbl2.font      = info_label_font
        lbl2.alignment = left

        sum_range = (
            f"${_AMOUNT_COL_LETTER}${_ROW_DATA_START}"
            f":${_AMOUNT_COL_LETTER}${_ROW_DATA_END}"
        )
        dv_cell = ws.cell(_ROW_DEBITED, _COL_AMOUNT)
        dv_cell.value         = f"={total_debited}+SUM({sum_range})"
        dv_cell.font          = info_value_font
        dv_cell.number_format = '#,##0.00'
        dv_cell.alignment     = left

        # ── Row 4: Table column headers ──────────────────────────────────
        for col_idx, title in enumerate(
            ["S/N", "Employee ID", "Date (YYYY-MM-DD)", "Amount"],
            start=1,
        ):
            cell = ws.cell(_ROW_HEADER, col_idx, title)
            cell.font      = table_hdr_font
            cell.alignment = left

        # ── 2 empty data rows ────────────────────────────────────────────
        for row_idx in range(_ROW_DATA_START, _ROW_DATA_START + 2):
            for col_idx in range(1, 5):
                cell = ws.cell(row_idx, col_idx, "")
                cell.alignment = left

        # ── Data validation: prevent exceeding remaining balance ──────────
        remaining_abs = f"${_AMOUNT_COL_LETTER}${_ROW_REMAINING}"
        amount_first  = f"{_AMOUNT_COL_LETTER}{_ROW_DATA_START}"

        dv = DataValidation(
            type="custom",
            formula1=f"=AND({amount_first}>=0,{remaining_abs}>=0)",
            allow_blank=True,
            showErrorMessage=True,
            errorTitle="Budget Exceeded",
            error=(
                "The amount entered exceeds the remaining mess fooding budget. "
                "Check the Remaining Balance cell before adding more entries."
            ),
        )
        dv.add(f"{_AMOUNT_COL_LETTER}{_ROW_DATA_START}:{_AMOUNT_COL_LETTER}{_ROW_DATA_END}")
        ws.add_data_validation(dv)

        # ── Column widths & row heights ──────────────────────────────────
        ws.column_dimensions[_col(_COL_SN)].width    = 6
        ws.column_dimensions[_col(_COL_EMP)].width   = 20
        ws.column_dimensions[_col(_COL_DATE)].width  = 20
        ws.column_dimensions[_col(_COL_AMOUNT)].width = 16
        ws.row_dimensions[_ROW_HEADER].height = 20

        ws.freeze_panes = f"A{_ROW_DATA_START}"
