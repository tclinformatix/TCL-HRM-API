"""
The minimal workbook scaffolding :mod:`.excel_export_utils` builds on.

ERP's section-spec Excel renderer inherits this from
``requisition_management.reports.requisition.excel_export_utils``. HRM has no
requisition module, so the handful of primitives the renderer actually uses —
a workbook, a row cursor, cell/merge writers and the three alignments — are
declared here instead. Everything visual (fonts, fills, borders) is overridden
by the renderer, so this stays deliberately small.
"""

from openpyxl import Workbook
from openpyxl.styles import Alignment


class BaseExcelExportUtil:
    """A single-sheet workbook with a running row cursor."""

    CENTER = Alignment(horizontal='center', vertical='center', wrap_text=True)
    LEFT = Alignment(horizontal='left', vertical='center', wrap_text=True)
    RIGHT = Alignment(horizontal='right', vertical='center', wrap_text=True)

    def __init__(self, title, sub_header):
        self.title = title
        self.sub_header = sub_header
        self.wb = Workbook()
        self.ws = self.wb.active
        self._current_row = 1

    def _write_cell(self, row, col, value, font=None, alignment=None):
        cell = self.ws.cell(row=row, column=col, value=value)
        if font:
            cell.font = font
        if alignment:
            cell.alignment = alignment
        return cell

    def _merge_write(self, row, col_start, col_end, value, font=None, alignment=None):
        if col_end > col_start:
            self.ws.merge_cells(start_row=row, start_column=col_start,
                                end_row=row, end_column=col_end)
        cell = self.ws.cell(row=row, column=col_start, value=value)
        if font:
            cell.font = font
        if alignment:
            cell.alignment = alignment
        return cell
