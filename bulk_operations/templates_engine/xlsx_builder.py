"""
Excel template generation.

This is where most of the "make it easy to fill in correctly" value lives.
The whole point is that a user picks from dropdowns instead of typing codes,
so most rows are valid before they ever upload.

Four techniques matter:

1. **Guarded, not protected, data sheets.** Sheet protection would lock
   headers best, but LibreOffice then refuses column resizing outright
   (it ignores the "allow formatting columns" flag Excel honours). So data
   sheets stay unprotected and their read-only cells — title, instructions,
   headers, locked and computed columns — carry a validation that refuses
   any typed value (`_guard_read_only`). Reference sheets are still
   protected. Delete/paste can get past a validation, but the parser
   re-checks headers and ignores computed columns, so nothing wrong gets in.

2. **Reference sheets + defined names** driving `DataValidation(type='list')`,
   so a code column is a dropdown of that company's real values. The
   dropdown lists `code — name` labels, never bare codes. Reference sheets
   stay locked but keep their AutoFilter enabled, so even an Excel without
   dropdown search can filter the list by name and copy the value back.
   `ColumnSpec.coerce` strips the label to the code on the way in, so
   nothing downstream of the parser knows this happens.

3. **Searchable dropdowns.** A lookup dropdown's list formula refers to
   its own cell: empty or holding a completed pick, it lists everything;
   holding partial text, it lists only the labels whose code or name
   starts with that text, sliced out of a hidden, sorted search index.
   Works in any Excel, not just ones with
   built-in dropdown search. The catch is that the cell must accept a
   half-typed search, so these validations never reject — a conditional
   format paints anything that isn't a real pick red instead.

4. **Dependent dropdowns** — pick a parent and the child dropdown shows only
   that parent's children. Implemented with a sorted two-column map sheet
   and `OFFSET`/`MATCH`/`COUNTIF` rather than one defined name per parent,
   since a defined name would need the parent code mangled into a legal
   Excel name and the formula would have to reproduce that mangling exactly.

Dropdowns are a convenience, never a guarantee — Excel validation can be
pasted straight past. Every rule is re-checked server-side.
"""
import re
from io import BytesIO

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from ..spec import KIND_CHOICE, KIND_DATE, KIND_DECIMAL, KIND_INT, LOOKUP_LABEL_SEPARATOR
from ..utils.filenames import company_short_label

# ── Layout ───────────────────────────────────────────────────────────────────
TITLE_ROW = 1
SUBTITLE_ROW = 2
INSTRUCTION_ROW = 3
HEADER_ROW = 4
DATA_START_ROW = 5

#: How far down the grid gets per-cell borders and dropdowns. Kept modest on
#: purpose: styling N rows x M columns means N*M openpyxl cell objects.
#: Uploads are NOT limited to this — see `constants.MAX_ROWS`. Pasting past
#: this row still works because the *column* carries the unlocked default
#: (see `_prepare_data_area`); such rows simply have no borders or dropdown.
DATA_END_ROW = 1000

TEMPLATE_SHEET = 'Template'

#: Column A of every reference sheet — the label a dropdown offers. Named on
#: the sheet so it is obvious which of the three columns to copy.
REFERENCE_VALUE_HEADER = 'Value to paste'

#: Bounded range for reference/map lookups. Full-column refs work but make
#: Excel re-evaluate every dropdown far more than necessary.
REF_MAX_ROW = 20000

# ── Styling ──────────────────────────────────────────────────────────────────
FILL_REQUIRED = PatternFill('solid', start_color='C6E0B4', end_color='C6E0B4')
FILL_OPTIONAL = PatternFill('solid', start_color='D9D9D9', end_color='D9D9D9')
FILL_LOCKED = PatternFill('solid', start_color='BDD7EE', end_color='BDD7EE')
FILL_COMPUTED = PatternFill('solid', start_color='FFF2CC', end_color='FFF2CC')
FILL_TITLE = PatternFill('solid', start_color='F2F2F2', end_color='F2F2F2')
#: Conditional-format fill for a cell that breaks a `CellRule`. Needs both
#: colours set — Excel reads `bgColor` for conditional fills.
FILL_INVALID = PatternFill('solid', start_color='FFC7CE', end_color='FFC7CE', bgColor='FFC7CE')
INVALID_FONT = Font(color='9C0006', bold=True)

THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

BOLD = Font(bold=True)
TITLE_FONT = Font(bold=True, size=14)
MUTED = Font(size=9, color='7F7F7F')

NUMBER_FORMATS = {
    KIND_INT: '#,##0',
    KIND_DECIMAL: '#,##0.000',
    KIND_DATE: 'yyyy-mm-dd',
}

#: Excel refuses an inline list literal longer than this, so long choice sets
#: get promoted to a hidden reference sheet instead.
INLINE_LIST_LIMIT = 250

#: Joins a parent label to a child's search key on a dependency map. Any
#: text works for contiguity; this one just can't be confused with a label.
MAP_KEY_SEPARATOR = '‖'

#: Input prompt for every searchable dropdown.
SEARCH_HINT = (
    'To search, type the start of a code or name, press Enter, then open '
    'this cell\'s dropdown again — it lists only the matches.'
)


def _safe_sheet_title(raw, used):
    """Excel sheet titles: <=31 chars, no []:*?/\\, and unique in the workbook."""
    title = str(raw or 'Sheet')
    for bad in '[]:*?/\\':
        title = title.replace(bad, '-')
    title = title[:31].strip() or 'Sheet'
    candidate, suffix = title, 2
    while candidate in used:
        tail = f'~{suffix}'
        candidate = f'{title[:31 - len(tail)]}{tail}'
        suffix += 1
    used.add(candidate)
    return candidate


def _protect(sheet, allow_filter_sort=True):
    """
    Lock the sheet's content but not its layout.

    Protection is there so headers and reference data can't be edited, not
    to stop people reading their own data: resizing columns/rows and cell
    formatting (e.g. turning on wrap text) stay allowed. In openpyxl a
    `False` here means "not protected", i.e. the user may do it.
    """
    protection = sheet.protection
    protection.sheet = True
    protection.formatColumns = False
    protection.formatRows = False
    protection.formatCells = False
    if allow_filter_sort:
        protection.autoFilter = False
        protection.sort = False
    protection.enable()


def _guard_read_only(sheet, columns):
    """
    Refuse typing into a data sheet's read-only cells, without protecting it.

    See point 1 of the module docstring for why this replaces `_protect`.
    A cell takes one validation, and read-only columns never get another
    (`_apply_validations` skips them), so this cannot clash with a dropdown.
    """
    last_letter = get_column_letter(max(len(columns), 1))
    ranges = [f'A{TITLE_ROW}:{last_letter}{HEADER_ROW}']
    for index, column in enumerate(columns, start=1):
        if column.locked or column.computed:
            letter = get_column_letter(index)
            ranges.append(f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}')

    validation = DataValidation(
        type='custom', formula1='FALSE()', allow_blank=False,
        showErrorMessage=True, errorStyle='stop',
    )
    validation.errorTitle = 'Read-only cell'
    validation.error = (
        'This cell is part of the template and cannot be changed. '
        'You can still resize its column.'
    )
    sheet.add_data_validation(validation)
    for cell_range in ranges:
        validation.add(cell_range)


def _defined_name(spec_key, reference_key):
    """A legal, collision-resistant Excel defined name for a reference list."""
    token = ''.join(
        ch if ch.isalnum() else '_' for ch in f'{spec_key}_{reference_key}'
    ).upper()
    if token and token[0].isdigit():
        token = f'R_{token}'
    return f'REF_{token}'[:255]


def build_xlsx_template(spec, ctx):
    """Build the workbook and return its bytes."""
    workbook = Workbook()
    used_titles = set()

    if spec.is_sectioned:
        _build_sectioned_workbook(workbook, spec, ctx, used_titles)
    else:
        sheet = workbook.active
        sheet.title = _safe_sheet_title(TEMPLATE_SHEET, used_titles)

        columns = list(spec.columns)
        width = max(len(columns), 1)
        rules = tuple(spec.cell_rules(ctx) or ())

        _write_header_block(sheet, spec, ctx, width, has_rules=bool(rules))
        _write_column_headers(sheet, columns)
        _prepare_data_area(sheet, columns)

        reference_data = _write_reference_sheets(workbook, spec, ctx, used_titles)
        validated = _apply_validations(workbook, sheet, spec, columns, reference_data, used_titles)
        _apply_cell_rules(sheet, columns, rules, validated)

        _write_rows(sheet, columns, spec.prepopulate(ctx) or [], reference_data)
        _write_computed_formulas(sheet, columns)

        sheet.freeze_panes = f'A{DATA_START_ROW}'
        _guard_read_only(sheet, columns)

    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


# ── Sectioned (multi-sheet) workbooks ───────────────────────────────────────

def _build_sectioned_workbook(workbook, spec, ctx, used_titles):
    """
    One worksheet per `SectionSpec`, sharing one set of reference sheets.

    Sections are written in declaration order, and a column may only draw
    its `cross_sheet_source` from a section written *before* it.
    """
    workbook.remove(workbook.active)

    reference_data = _write_reference_sheets(workbook, spec, ctx, used_titles)

    prepopulated = spec.prepopulate(ctx) or {}
    if not isinstance(prepopulated, dict):
        prepopulated = {}

    section_letters = {}       # section_key -> {column_key: letter}
    section_sheet_titles = {}  # section_key -> actual (deduped) sheet title
    section_count = len(spec.sections)

    for section_index, section in enumerate(spec.sections, start=1):
        sheet = workbook.create_sheet(
            title=_safe_sheet_title(section.title, used_titles),
        )
        section_sheet_titles[section.key] = sheet.title

        columns = list(section.columns)
        width = max(len(columns), 1)

        _write_section_header_block(
            sheet, spec, section, ctx, width, section_index, section_count,
        )
        _write_column_headers(sheet, columns)
        _prepare_data_area(sheet, columns)

        section_letters[section.key] = {
            column.key: get_column_letter(i) for i, column in enumerate(columns, start=1)
        }

        _apply_section_validations(
            workbook, sheet, spec, section, columns, reference_data,
            section_letters, section_sheet_titles, used_titles,
        )

        _write_rows(
            sheet, columns, prepopulated.get(section.key) or [], reference_data,
        )
        _write_computed_formulas(sheet, columns)

        sheet.freeze_panes = f'A{DATA_START_ROW}'
        _guard_read_only(sheet, columns)


def _write_section_header_block(sheet, spec, section, ctx, width, section_index, section_count):
    from django.utils.timezone import localtime, now

    last_col = get_column_letter(width)

    sheet.merge_cells(f'A{TITLE_ROW}:{last_col}{TITLE_ROW}')
    title = sheet[f'A{TITLE_ROW}']
    title.value = getattr(ctx.company, 'name', None) or company_short_label(ctx.company)
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal='center', vertical='center')
    title.fill = FILL_TITLE
    sheet.row_dimensions[TITLE_ROW].height = 24

    sheet.merge_cells(f'A{SUBTITLE_ROW}:{last_col}{SUBTITLE_ROW}')
    stamp = localtime(now()).strftime('%d-%m-%Y %H:%M')
    subtitle = sheet[f'A{SUBTITLE_ROW}']
    subtitle.value = (
        f'{spec.label} — {section.title} (sheet {section_index} of {section_count})'
        f'  ·  generated {stamp}  ·  do not add, remove or reorder columns or sheets'
    )
    subtitle.font = BOLD
    subtitle.alignment = Alignment(horizontal='center', vertical='center')

    lines = list(section.instructions) or list(spec.instructions) or [
        'Fill one row per record, starting on row 5.',
    ]
    if any(column.cross_sheet_source for column in section.columns):
        lines.append(
            'Columns with a dropdown sourced from another sheet only offer '
            'values already typed on that sheet — fill earlier sheets first.'
        )
    if section.references or any(column.reference for column in section.columns):
        lines.append(
            'Dropdowns show "code — name": to search, type the start of either, '
            'press Enter and reopen the dropdown — it lists only the matches '
            '(a value that is not a pick turns red), or open a "Ref - …" sheet '
            'and use its filter arrows.'
        )
    lines.append(
        'Colour key — green: required · grey: optional · '
        'blue: pre-filled, do not edit · yellow: auto-filled reference'
    )
    sheet.merge_cells(f'A{INSTRUCTION_ROW}:{last_col}{INSTRUCTION_ROW}')
    instructions = sheet[f'A{INSTRUCTION_ROW}']
    instructions.value = '   •   '.join(lines)
    instructions.font = MUTED
    instructions.alignment = Alignment(horizontal='left', vertical='center')
    sheet.row_dimensions[INSTRUCTION_ROW].height = 18


def _apply_section_validations(workbook, sheet, spec, section, columns, reference_data,
                                section_letters, section_sheet_titles, used_titles):
    """Like `_apply_validations`, plus `cross_sheet_source` dynamic dropdowns."""
    letters = section_letters[section.key]

    for column in columns:
        if column.locked or column.computed:
            continue

        letter = letters[column.key]
        target = f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}'
        validation = None

        if column.cross_sheet_source:
            source_key, source_column_key = column.cross_sheet_source
            source_letters = section_letters.get(source_key)
            source_title = section_sheet_titles.get(source_key)
            source_letter = (source_letters or {}).get(source_column_key)
            if source_letters and source_title and source_letter:
                quoted = f"'{source_title}'"
                column_range = (
                    f'{quoted}!${source_letter}${DATA_START_ROW}:'
                    f'${source_letter}${DATA_END_ROW}'
                )
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=(
                        f'=OFFSET({quoted}!${source_letter}${DATA_START_ROW},0,0,'
                        f'COUNTA({column_range}),1)'
                    ),
                )
                validation.errorTitle = 'Not on the source sheet'
                source_section = spec.section(source_key)
                source_label = source_section.title if source_section else source_title
                validation.error = (
                    f'Pick a {column.header} that was already entered on the '
                    f'"{source_label}" sheet.'
                )

        elif column.depends_on and column.reference:
            validation = _dependent_validation(
                workbook, sheet, spec, column, section.column(column.depends_on),
                letter, letters.get(column.depends_on), reference_data, used_titles,
            )

        elif column.reference:
            validation = _reference_validation(
                workbook, sheet, spec, column, letter, reference_data, used_titles,
            )

        elif column.kind == KIND_CHOICE and column.choices:
            literal = ','.join(str(choice) for choice in column.choices)
            if len(literal) <= INLINE_LIST_LIMIT:
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=f'"{literal}"',
                )
                validation.errorTitle = 'Not an allowed value'
                validation.error = f'Allowed values: {literal}'
            else:
                validation = _choice_sheet_validation(
                    workbook, spec, column, used_titles,
                    namespace=f'{spec.key}_{section.key}',
                )

        if validation is None and column.help_text:
            validation = DataValidation(type=None, allow_blank=True)

        if validation is None:
            continue

        if not validation.promptTitle:
            validation.promptTitle = column.header
        if not validation.prompt and column.help_text:
            validation.prompt = column.help_text
        validation.showInputMessage = bool(validation.prompt)

        sheet.add_data_validation(validation)
        validation.add(target)


# ── Header block ─────────────────────────────────────────────────────────────

def _write_header_block(sheet, spec, ctx, width, has_rules=False):
    from django.utils.timezone import localtime, now

    last_col = get_column_letter(width)

    sheet.merge_cells(f'A{TITLE_ROW}:{last_col}{TITLE_ROW}')
    title = sheet[f'A{TITLE_ROW}']
    title.value = getattr(ctx.company, 'name', None) or company_short_label(ctx.company)
    title.font = TITLE_FONT
    title.alignment = Alignment(horizontal='center', vertical='center')
    title.fill = FILL_TITLE
    sheet.row_dimensions[TITLE_ROW].height = 24

    sheet.merge_cells(f'A{SUBTITLE_ROW}:{last_col}{SUBTITLE_ROW}')
    stamp = localtime(now()).strftime('%d-%m-%Y %H:%M')
    subtitle = sheet[f'A{SUBTITLE_ROW}']
    subtitle.value = (
        f'{spec.label} — Bulk Upload Template  ·  generated {stamp}  ·  '
        f'do not add, remove or reorder columns'
    )
    subtitle.font = BOLD
    subtitle.alignment = Alignment(horizontal='center', vertical='center')

    lines = list(spec.instructions) or [
        'Fill one row per record, starting on row 5.',
        'Columns with a dropdown must use a value from the list.',
    ]
    if spec.references:
        lines.append(
            'Dropdowns show "code — name": to search, type the start of either, '
            'press Enter and reopen the dropdown — it lists only the matches '
            '(a value that is not a pick turns red), or open a "Ref - …" sheet, '
            'use its filter arrows and copy the "Value to paste" column'
        )
    colour_key = (
        'Colour key — green: required · grey: optional · '
        'blue: pre-filled, do not edit · yellow: auto-filled reference'
    )
    if has_rules:
        colour_key += ' · red: this value will be rejected, fix it before uploading'
    lines.append(colour_key)
    sheet.merge_cells(f'A{INSTRUCTION_ROW}:{last_col}{INSTRUCTION_ROW}')
    instructions = sheet[f'A{INSTRUCTION_ROW}']
    instructions.value = '   •   '.join(lines)
    instructions.font = MUTED
    instructions.alignment = Alignment(horizontal='left', vertical='center', wrap_text=False)
    sheet.row_dimensions[INSTRUCTION_ROW].height = 18


def _write_column_headers(sheet, columns):
    for index, column in enumerate(columns, start=1):
        letter = get_column_letter(index)
        cell = sheet[f'{letter}{HEADER_ROW}']
        cell.value = f'{column.template_header} *' if column.required else column.template_header
        cell.font = BOLD
        cell.border = BORDER
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)

        if column.computed:
            cell.fill = FILL_COMPUTED
        elif column.locked:
            cell.fill = FILL_LOCKED
        elif column.required:
            cell.fill = FILL_REQUIRED
        else:
            cell.fill = FILL_OPTIONAL

        sheet.column_dimensions[letter].width = column.width
    sheet.row_dimensions[HEADER_ROW].height = 30


def _prepare_data_area(sheet, columns):
    """
    Unlock the input grid and apply number formats.

    Done at two levels deliberately. The **column** default carries the
    unlocked state and number format, which is what lets a user paste past
    `DATA_END_ROW` on a protected sheet — Excel applies a column's style to
    any cell in it that has no style of its own. The **per-cell** pass then
    adds borders so the fillable area is visually obvious, but only for the
    first `DATA_END_ROW` rows so generation stays fast.
    """
    for index, column in enumerate(columns, start=1):
        letter = get_column_letter(index)
        number_format = column.number_format or NUMBER_FORMATS.get(column.kind)
        editable = not (column.locked or column.computed)

        dimension = sheet.column_dimensions[letter]
        if editable:
            dimension.protection = Protection(locked=False)
        if number_format:
            dimension.number_format = number_format

        for row in range(DATA_START_ROW, DATA_END_ROW + 1):
            cell = sheet.cell(row=row, column=index)
            cell.border = BORDER
            if number_format:
                cell.number_format = number_format
            if editable:
                cell.protection = Protection(locked=False)


# ── Reference sheets ─────────────────────────────────────────────────────────

def _write_reference_sheets(workbook, spec, ctx, used_titles):
    """
    Write one locked, filterable sheet per reference list.

    Column A is the **label** (`code — name`) — the value the dropdown
    offers and the value the cell ends up holding. The reference's own
    declared columns follow from B, so a user who wants the bare code can
    still see it.

    Returns `{reference_key: {'sheet', 'name', 'rows', 'labels', 'count'}}`
    for the validation pass.
    """
    result = {}
    for reference in spec.all_references:
        try:
            rows = [dict(row) for row in (reference.loader(ctx) or [])]
        except Exception:
            rows = []

        title = _safe_sheet_title(reference.title, used_titles)
        sheet = workbook.create_sheet(title=title)

        headings = [REFERENCE_VALUE_HEADER] + [
            field_name.replace('_', ' ').title()
            for field_name in reference.columns
        ]
        for col_index, heading in enumerate(headings, start=1):
            cell = sheet.cell(row=1, column=col_index)
            cell.value = heading
            cell.font = BOLD
            cell.fill = FILL_OPTIONAL
            sheet.column_dimensions[get_column_letter(col_index)].width = (
                44 if col_index == 1 else (22 if col_index == 2 else 34)
            )

        for row_index, row in enumerate(rows, start=2):
            sheet.cell(row=row_index, column=1).value = reference.label_for(row)
            for offset, field_name in enumerate(reference.columns, start=2):
                value = row.get(field_name)
                sheet.cell(row=row_index, column=offset).value = (
                    '' if value is None else str(value)
                )

        last_column = get_column_letter(len(headings))
        sheet.auto_filter.ref = f'A1:{last_column}{max(len(rows) + 1, 2)}'
        sheet.freeze_panes = 'A2'
        _protect(sheet)

        name = _defined_name(spec.key, reference.key)
        if rows:
            workbook.defined_names.add(
                DefinedName(
                    name,
                    attr_text=f"'{title}'!$A$2:$A${len(rows) + 1}",
                )
            )

        result[reference.key] = {
            'sheet': title,
            'name': name,
            'rows': rows,
            'labels': reference.label_map(rows),
            'count': len(rows),
            'reference': reference,
        }
    return result


def _short_name(workbook, prefix):
    """
    A fresh, short defined name. Search formulas repeat their ranges several
    times and Excel caps a validation formula at 255 characters, so these
    can't afford `_defined_name`'s long, descriptive form.
    """
    index = 1
    while f'{prefix}_{index}' in workbook.defined_names:
        index += 1
    return f'{prefix}_{index}'


def _search_keys(reference, row):
    """
    The texts a typed search is matched against, as prefixes: the label
    itself (`code — name`, so a code prefix finds it) and `name — code` (so
    a name prefix does too). The label is always first.
    """
    label = reference.label_for(row)
    keys = [label] if label else []
    code = str(row.get(reference.value_field) or '').strip()
    name = str(row.get('name') or '').strip() if 'name' in reference.columns else ''
    if label and name and name != code:
        keys.append(f'{name}{LOOKUP_LABEL_SEPARATOR}{code}')
    return keys


def _write_search_index(workbook, reference_info, used_titles):
    """
    A hidden (search key, label) sheet backing searchable dropdowns, sorted
    by key. Written once per reference, however many columns use it.

    Sorting is load-bearing: everything that starts with what the user typed
    must be contiguous for OFFSET/MATCH/COUNTIF to slice it out. Excel
    compares case-insensitively, hence `casefold`.
    """
    if reference_info.get('search_name'):
        return reference_info['search_name']

    reference = reference_info['reference']
    entries = sorted(
        (
            (key, keys[0])
            for keys in (_search_keys(reference, row) for row in reference_info['rows'])
            for key in keys
        ),
        key=lambda entry: entry[0].casefold(),
    )

    title = _safe_sheet_title(f'Find {reference.key}', used_titles)
    sheet = workbook.create_sheet(title=title)
    sheet['A1'] = 'Search key'
    sheet['B1'] = 'Value'
    for index, (key, label) in enumerate(entries, start=2):
        sheet.cell(row=index, column=1).value = key
        sheet.cell(row=index, column=2).value = label
    sheet.protection.sheet = True
    sheet.protection.enable()
    sheet.sheet_state = 'hidden'

    name = _short_name(workbook, 'FIND')
    workbook.defined_names.add(
        DefinedName(name, attr_text=f"'{title}'!$A$2:$A${max(len(entries), 1) + 1}")
    )
    reference_info['search_name'] = name
    return name


def _write_dependency_map(workbook, spec, reference_info, parent_info, used_titles):
    """
    A hidden sheet backing a dependent dropdown, holding two sorted tables.

    A:B — (parent, child), sorted by parent: what the dropdown lists while
    the cell is empty. D:E — (parent‖search key, child), sorted by key:
    what it lists once the user has typed part of a child's code or name.

    Everything holds **labels**, not codes: the formula matches against
    whatever the parent cell contains, and that cell was filled from the
    parent's own dropdown — which offers labels.

    Sorting is load-bearing: the OFFSET/MATCH/COUNTIF formulas assume every
    parent's children, and every search prefix, are contiguous.

    Returns the defined names of column A (`parents`) and column D (`keys`).
    """
    reference = reference_info['reference']
    parent_field = reference.parent_field
    parent_labels = (parent_info or {}).get('labels') or {}

    pairs, entries = [], []
    for row in reference_info['rows']:
        parent = row.get(parent_field)
        keys = _search_keys(reference, row)
        if parent and keys:
            parent = str(parent).strip()
            parent = parent_labels.get(parent.lower(), parent)
            pairs.append((parent, keys[0]))
            entries.extend((f'{parent}{MAP_KEY_SEPARATOR}{key}', keys[0]) for key in keys)
    if not pairs:
        return None

    pairs.sort(key=lambda pair: (pair[0].casefold(), pair[1].casefold()))
    entries.sort(key=lambda entry: entry[0].casefold())

    title = _safe_sheet_title(f'Map {reference.key}', used_titles)
    sheet = workbook.create_sheet(title=title)
    for cell, heading in (('A1', 'Parent'), ('B1', 'Value'), ('D1', 'Search key'), ('E1', 'Value')):
        sheet[cell] = heading
        sheet[cell].font = BOLD
    for index, (parent, child) in enumerate(pairs, start=2):
        sheet.cell(row=index, column=1).value = parent
        sheet.cell(row=index, column=2).value = child
    for index, (key, child) in enumerate(entries, start=2):
        sheet.cell(row=index, column=4).value = key
        sheet.cell(row=index, column=5).value = child

    sheet.protection.sheet = True
    sheet.protection.enable()
    sheet.sheet_state = 'hidden'

    parents = _short_name(workbook, 'MAPP')
    workbook.defined_names.add(
        DefinedName(parents, attr_text=f"'{title}'!$A$2:$A${len(pairs) + 1}")
    )
    keys = _short_name(workbook, 'MAPK')
    workbook.defined_names.add(
        DefinedName(keys, attr_text=f"'{title}'!$D$2:$D${len(entries) + 1}")
    )
    return {'sheet': title, 'count': len(pairs), 'parents': parents, 'keys': keys}


def _search_prompt(column, hint):
    """Excel caps an input prompt at 255 characters."""
    text = f'{column.help_text} {hint}' if column.help_text else hint
    return text[:255]


def _highlight_unlisted(sheet, letter, invalid):
    """
    Paint a filled cell red when `invalid` holds. Searchable dropdowns have
    to accept a half-typed search, so this is what flags a value that never
    got replaced by a pick.
    """
    cell = f'{letter}{DATA_START_ROW}'
    sheet.conditional_formatting.add(
        f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}',
        FormulaRule(
            formula=[f'AND({cell}<>"",{invalid})'],
            fill=FILL_INVALID, font=INVALID_FONT, stopIfTrue=False,
        ),
    )


def _reference_validation(workbook, sheet, spec, column, letter, reference_data, used_titles):
    """
    A searchable dropdown over a reference list.

    Empty cell, or one holding a completed pick: the dropdown lists
    everything. Cell holding partial text: it lists only the labels whose
    code or name starts with that text. The formula
    refers to its own cell, which is what makes the list react to typing.
    """
    info = reference_data.get(column.reference)
    if not (info and info['count']):
        return None

    keys = _write_search_index(workbook, info, used_titles)
    cell = f'{letter}{DATA_START_ROW}'
    validation = DataValidation(
        type='list',
        allow_blank=not column.required,
        # Must stay off: the user has to be able to leave a partial search
        # in the cell. `_highlight_unlisted` flags whatever isn't a pick.
        showErrorMessage=False,
        formula1=(
            # A completed pick lists everything again, so the user can
            # change their mind without clearing the cell first.
            f'=IF(OR({cell}="",ISNUMBER(MATCH({cell},{info["name"]},0))),{info["name"]},'
            f'OFFSET({keys},MATCH({cell}&"*",{keys},0)-1,1,'
            f'COUNTIF({keys},{cell}&"*"),1))'
        ),
    )
    validation.promptTitle = column.header
    validation.prompt = _search_prompt(column, SEARCH_HINT)
    _highlight_unlisted(sheet, letter, f'ISNA(MATCH({cell},{info["name"]},0))')
    return validation


def _dependent_validation(workbook, sheet, spec, column, parent_column, letter,
                          parent_letter, reference_data, used_titles):
    """
    A searchable dropdown narrowed to the children of the parent picked on
    the same row. Search works as in `_reference_validation`, within those
    children only.
    """
    info = reference_data.get(column.reference)
    if not (info and parent_letter and info['reference'].parent_field):
        return None

    parent_info = reference_data.get(parent_column.reference if parent_column else None)
    mapping = _write_dependency_map(workbook, spec, info, parent_info, used_titles)
    if not mapping:
        return None

    parents, keys = mapping['parents'], mapping['keys']
    parent = f'${parent_letter}{DATA_START_ROW}'
    cell = f'{letter}{DATA_START_ROW}'
    needle = f'{parent}&"{MAP_KEY_SEPARATOR}"&{cell}'
    validation = DataValidation(
        type='list',
        allow_blank=True,
        showErrorMessage=False,  # see `_reference_validation`
        formula1=(
            # As in `_reference_validation`: a completed pick (an exact key
            # match — see below) lists all of the parent's children again.
            f'=IF(OR({cell}="",ISNUMBER(MATCH({needle},{keys},0))),'
            f'OFFSET({parents},MATCH({parent},{parents},0)-1,1,COUNTIF({parents},{parent}),1),'
            f'OFFSET({keys},MATCH({needle}&"*",{keys},0)-1,1,COUNTIF({keys},{needle}&"*"),1))'
        ),
    )
    parent_header = parent_column.header if parent_column else 'parent'
    validation.promptTitle = column.header
    validation.prompt = _search_prompt(
        column, f'Pick the {parent_header} first. {SEARCH_HINT}',
    )
    # A child's code-first key is exactly `parent‖label`, so an exact match
    # on the keys is "this label belongs to this row's parent".
    _highlight_unlisted(sheet, letter, f'ISNA(MATCH({needle},{keys},0))')
    return validation


# ── Data validation ──────────────────────────────────────────────────────────

def _apply_validations(workbook, sheet, spec, columns, reference_data, used_titles):
    """Returns the keys of the columns that got a data validation."""
    letters = {column.key: get_column_letter(i) for i, column in enumerate(columns, start=1)}
    validated = set()

    for column in columns:
        if column.locked or column.computed:
            continue

        letter = letters[column.key]
        target = f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}'
        validation = None

        if column.depends_on and column.reference:
            validation = _dependent_validation(
                workbook, sheet, spec, column, spec.column(column.depends_on),
                letter, letters.get(column.depends_on), reference_data, used_titles,
            )

        elif column.reference:
            validation = _reference_validation(
                workbook, sheet, spec, column, letter, reference_data, used_titles,
            )

        elif column.kind == KIND_CHOICE and column.choices:
            literal = ','.join(str(choice) for choice in column.choices)
            if len(literal) <= INLINE_LIST_LIMIT:
                validation = DataValidation(
                    type='list',
                    allow_blank=not column.required,
                    showErrorMessage=True,
                    formula1=f'"{literal}"',
                )
                validation.errorTitle = 'Not an allowed value'
                validation.error = f'Allowed values: {literal}'
            else:
                validation = _choice_sheet_validation(
                    workbook, spec, column, used_titles,
                )

        if validation is None and column.help_text:
            validation = DataValidation(type=None, allow_blank=True)

        if validation is None:
            continue

        if not validation.promptTitle:
            validation.promptTitle = column.header
        if not validation.prompt and column.help_text:
            validation.prompt = column.help_text
        validation.showInputMessage = bool(validation.prompt)

        sheet.add_data_validation(validation)
        validation.add(target)
        validated.add(column.key)

    return validated


# ── Cell rules (live red highlighting) ───────────────────────────────────────

_RULE_PLACEHOLDER = re.compile(r'\{(\w+)\}')


def _render_rule_formula(formula, letters):
    """
    `{column_key}` -> that column's cell on the first data row (relative, so
    Excel shifts it down the range); `{column_key_range}` -> the column's
    whole absolute data range.
    """
    def substitute(match):
        key = match.group(1)
        if key in letters:
            return f'{letters[key]}{DATA_START_ROW}'
        if key.endswith('_range') and key[:-len('_range')] in letters:
            letter = letters[key[:-len('_range')]]
            return f'${letter}${DATA_START_ROW}:${letter}${DATA_END_ROW}'
        raise ValueError(f'Cell rule refers to unknown column "{key}".')

    return _RULE_PLACEHOLDER.sub(substitute, formula)


def _apply_cell_rules(sheet, columns, rules, validated):
    """
    Paint cells that break a `CellRule` red, and, where the column has no
    dropdown of its own, refuse such a value as it is typed.

    Conditional formatting is what catches pasted values (data validation
    doesn't fire on paste); Excel allows one data validation per cell, so a
    column that already has a dropdown gets the red highlight only.
    """
    if not rules:
        return
    letters = {column.key: get_column_letter(i) for i, column in enumerate(columns, start=1)}
    headers = {column.key: column.header for column in columns}

    blocking = {}
    for rule in rules:
        if rule.column not in letters:
            raise ValueError(f'Cell rule targets unknown column "{rule.column}".')
        letter = letters[rule.column]
        target = f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}'
        invalid = _render_rule_formula(rule.invalid, letters)

        sheet.conditional_formatting.add(
            target,
            FormulaRule(formula=[invalid], fill=FILL_INVALID, font=INVALID_FONT, stopIfTrue=False),
        )
        if rule.block_entry and rule.column not in validated:
            blocking.setdefault(rule.column, []).append((invalid, rule))

    for key, entries in blocking.items():
        letter = letters[key]
        invalid_any = entries[0][0] if len(entries) == 1 else f'OR({",".join(f for f, _ in entries)})'
        validation = DataValidation(
            type='custom',
            formula1=f'NOT({invalid_any})',
            allow_blank=True,
            showErrorMessage=True,
            errorStyle='stop',
        )
        # Excel caps these: 32 chars for titles, 225 for the error, 255 for the prompt.
        message = ' '.join(rule.message for _, rule in entries)
        validation.errorTitle = entries[0][1].title[:32]
        validation.error = message[:225]
        validation.promptTitle = headers[key][:32]
        validation.prompt = message[:255]
        validation.showInputMessage = True
        sheet.add_data_validation(validation)
        validation.add(f'{letter}{DATA_START_ROW}:{letter}{DATA_END_ROW}')


def _choice_sheet_validation(workbook, spec, column, used_titles, namespace=None):
    """Long choice sets outgrow Excel's inline list literal; use a sheet."""
    title = _safe_sheet_title(f'Ref {column.header}', used_titles)
    sheet = workbook.create_sheet(title=title)
    sheet['A1'] = column.header
    sheet['A1'].font = BOLD
    for index, choice in enumerate(column.choices, start=2):
        sheet.cell(row=index, column=1).value = str(choice)
    sheet.column_dimensions['A'].width = 32
    sheet.protection.sheet = True
    sheet.protection.enable()
    sheet.sheet_state = 'hidden'

    name = _defined_name(namespace or spec.key, f'choice_{column.key}')
    workbook.defined_names.add(
        DefinedName(name, attr_text=f"'{title}'!$A$2:$A${len(column.choices) + 1}")
    )
    validation = DataValidation(
        type='list',
        allow_blank=not column.required,
        showErrorMessage=True,
        formula1=f'={name}',
    )
    validation.errorTitle = 'Not an allowed value'
    validation.error = f'Pick a {column.header} from the dropdown.'
    return validation


# ── Row data ─────────────────────────────────────────────────────────────────

def _as_label(column, value, reference_data):
    """A lookup column's code -> the label its dropdown offers. Anything else, as-is."""
    if not column.reference or value in (None, ''):
        return value
    info = (reference_data or {}).get(column.reference)
    if not info:
        return value
    return info['labels'].get(str(value).strip().lower(), value)


def _write_rows(sheet, columns, rows, reference_data=None):
    """
    Write pre-populated rows.

    A pre-filled lookup value arrives as a bare code, but the column's
    dropdown now offers labels — writing the code straight in would leave
    every pre-filled cell looking like it violates its own validation.
    """
    for offset, row in enumerate(rows):
        excel_row = DATA_START_ROW + offset
        if excel_row > DATA_END_ROW:
            break
        for index, column in enumerate(columns, start=1):
            if column.computed:
                continue
            if column.key not in row:
                continue
            value = _as_label(column, row.get(column.key), reference_data)
            cell = sheet.cell(row=excel_row, column=index)
            cell.value = value
            if column.locked:
                cell.fill = FILL_LOCKED
                cell.protection = Protection(locked=True)


def _write_computed_formulas(sheet, columns):
    """
    Fill display-only helper columns (e.g. the name beside a picked code),
    and the starting formulas of input columns that have one.

    Computed columns are never read back — the parser drops them by header.
    An input column's formula is just a default: the cell stays unlocked,
    and a pre-populated value wins over it.
    """
    for index, column in enumerate(columns, start=1):
        if not column.formula:
            continue
        for row in range(DATA_START_ROW, DATA_END_ROW + 1):
            cell = sheet.cell(row=row, column=index)
            if column.computed:
                cell.value = column.formula.format(row=row)
                cell.font = MUTED
            elif cell.value is None:
                cell.value = column.formula.format(row=row)
