"""
The order deductions are applied in, and how to recover it after a database round trip.

**Why this module has to exist.** Every deduction breakdown on a payroll record is a
``JSONField``, which on PostgreSQL is ``jsonb`` — and ``jsonb`` does not preserve key
insertion order. It stores keys sorted by length and then by bytes. The engine builds
``regular_deductions``, ``loan_deductions`` and the rest in the exact order it deducted
them, and Postgres hands them back in an order that means nothing to anybody. So the record
sheet, the summary and the reports each showed a different arbitrary sequence, and the PDF
exports made it worse by sorting alphabetically.

The order cannot be recovered from the JSON, so it is recovered from the line items instead.
``PayrollLineItem`` rows are written once per record by ``bulk_create`` in the order the
engine emitted them, and their auto-increment ``id`` preserves that order permanently. One
grouped query per payroll run turns them back into the sequence the code actually executed.

**The family order below is the business rule.** When a salary cannot cover everything, the
family that runs last is the one that goes short and gets carried forward. Changing this
list changes who gets paid. It is the same order documented on
``PayrollUtils._apply_monthly_tax_deduction`` and executed by the waterfall.
"""

ATTENDANCE_FAMILY = 'attendance_deductions'
REGULAR_FAMILY = 'regular_deductions'
TAX_FAMILY = 'tax_deductions'
LOAN_FAMILY = 'loan_deductions'
ADVANCE_FAMILY = 'advance_deductions'
OUTSTANDING_FAMILY = 'outstanding_deductions'

#: Serial order of the deduction families on the sheet and in reports - the client's serial,
#: which is also the order deduction policy v2 spends the salary in
#: (``calculation.waterfall.STAGE_PLANS``): attendance, TDS, Mess Fooding and the other
#: regular deductions, loan, advance. Advance recovery is the most flexible and so is the one
#: short-paid. Arrears from earlier periods are collected inside each family's slot under v2;
#: as a JSON field they are still their own family, listed last.
DEDUCTION_FAMILY_ORDER = (
    ATTENDANCE_FAMILY,
    TAX_FAMILY,
    REGULAR_FAMILY,
    LOAN_FAMILY,
    ADVANCE_FAMILY,
    OUTSTANDING_FAMILY,
)

#: ``line_item_type`` prefixes each family writes. The engine stamps the period into the
#: type (``MONTHLY-DEDUCTION-January-2025``), so families are identified by prefix rather
#: than by the ``LINE_ITEM_TYPE_CHOICES`` the field nominally declares.
_FAMILY_PREFIXES = (
    # Deliberately the bare `MONTHLY-ATTENDANCE-` rather than
    # `MONTHLY-ATTENDANCE-DEDUCTION-`: the engine stamps the *status* into the type, so
    # the real values are MONTHLY-ATTENDANCE-ABSENT-DEDUCTION-January-2025,
    # -LATE-DEDUCTION-, -UNPAID-DAYS-, -HALF-DAY-DEDUCTION- and the -USER-OVERRIDE- an
    # edited record writes. The narrower prefix matched none of them, so every
    # attendance line item was classified as "not a deduction at all" and its column
    # fell back to alphabetical position instead of the order the engine deducted in.
    (ATTENDANCE_FAMILY, ('MONTHLY-ATTENDANCE-', 'YEARLY-ATTENDANCE-')),
    (OUTSTANDING_FAMILY, ('MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-',)),
    (ADVANCE_FAMILY, ('MONTHLY-ADVANCE-', 'YEARLY-ADVANCE-')),
    (REGULAR_FAMILY, ('MONTHLY-DEDUCTION-', 'YEARLY-DEDUCTION-')),
    (TAX_FAMILY, ('MONTHLY-TAX-', 'YEARLY-TAX-')),
    (LOAN_FAMILY, ('MONTHLY-LOAN-', 'YEARLY-LOAN-')),
)

#: How a line item's ``description`` becomes the key used in the record's JSON blob. The
#: outstanding family is the only one that renames: money paid *against* a previous month's
#: shortfall is stored as ``"Paid <description>"``.
_KEY_PREFIX = {OUTSTANDING_FAMILY: 'Paid '}

#: Prefix on the keys of ``outstanding_deductions_for_current_month`` — this month's
#: shortfall, carried into next month. Not a family of its own: it mirrors whichever family
#: ran out of salary, so it inherits that family's position.
CARRIED_FORWARD_PREFIX = 'Outstanding '


def family_for_line_item_type(line_item_type):
    """Which deduction family a ``line_item_type`` belongs to, or ``None`` if it is not a
    deduction at all (allowances, overtime and bonuses land here too)."""
    value = str(line_item_type or '')
    for family, prefixes in _FAMILY_PREFIXES:
        if value.startswith(prefixes):
            return family
    return None


def _key_for(family, description):
    return f"{_KEY_PREFIX.get(family, '')}{description}"


def deduction_column_order(payroll_run, system_generated=False):
    """
    ``{family: [key, ...]}`` for one payroll run, in the order the engine deducted them.

    One grouped query over the run's line items. A description is ranked by the *lowest*
    line-item id it ever received across the run, so a deduction that only some employees
    carry still lands in the position the engine gave it rather than at the end.

    ``system_generated=True`` orders the untouched "as calculated" mirror instead.
    """
    from django.db.models import Min

    from service_payroll.models import PayrollLineItem, PayrollLineItemSystemGenerated

    line_item_model = (PayrollLineItemSystemGenerated if system_generated
                       else PayrollLineItem)

    rows = (line_item_model.objects
            .filter(payroll_record__payroll_run=payroll_run)
            .values('line_item_type', 'description')
            .annotate(rank=Min('id'))
            .order_by('rank'))

    ordered = {family: [] for family in DEDUCTION_FAMILY_ORDER}
    seen = {family: set() for family in DEDUCTION_FAMILY_ORDER}
    for row in rows:
        family = family_for_line_item_type(row['line_item_type'])
        if family is None:
            continue
        key = _key_for(family, row['description'])
        if key in seen[family]:
            continue
        seen[family].add(key)
        ordered[family].append(key)
    return ordered


def record_deduction_order(payroll_record):
    """
    ``{family: [key, ...]}`` for a single record, from its own line items.

    Used by the record serializer. Prefer :func:`deduction_column_order` when ordering a
    whole sheet — this one is a query per record.
    """
    ordered = {family: [] for family in DEDUCTION_FAMILY_ORDER}
    seen = {family: set() for family in DEDUCTION_FAMILY_ORDER}
    for item in payroll_record.line_items.all().order_by('id'):
        family = family_for_line_item_type(item.line_item_type)
        if family is None:
            continue
        key = _key_for(family, item.description)
        if key in seen[family]:
            continue
        seen[family].add(key)
        ordered[family].append(key)
    return ordered


def order_within_family(keys, ordered_keys):
    """
    Sort ``keys`` by their position in ``ordered_keys``.

    Anything ``ordered_keys`` does not know about — a key edited in by hand, or a record
    whose line items predate this ordering — keeps a stable alphabetical position at the
    end, so an unknown key is never silently dropped and never reshuffles between requests.
    """
    position = {key: index for index, key in enumerate(ordered_keys)}
    return sorted(keys, key=lambda key: (position.get(key, len(position)), str(key)))


def flatten(ordered_by_family):
    """The families concatenated in :data:`DEDUCTION_FAMILY_ORDER` — one flat column list."""
    return [key
            for family in DEDUCTION_FAMILY_ORDER
            for key in ordered_by_family.get(family, [])]
