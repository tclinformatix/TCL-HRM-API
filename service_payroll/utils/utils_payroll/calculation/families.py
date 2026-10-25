"""
Which deduction family a carried-forward arrear belongs to.

The v2 waterfall (``waterfall.STAGE_PLANS[2]``) collects an arrear in its own family's slot,
just before that family's current amount:

    attendance → TDS → Mess Fooding → other regular deductions → loan → advance

so every arrear has to be filed under a family. The engine records the family on the
arrears row when it raises one (``OutstandingDeductions.outstanding_families``); rows raised
before that field existed are classified here from what they do carry — the advance or
loan they are attributed to, and their description.

The same classification splits a record's collected arrears ("Paid Outstanding …") into
the Carried columns of the sheet and the carried lines of the accrual voucher, so the
column an amount appears in and the ledger it is credited to can never disagree.
"""

from decimal import Decimal

from . import waterfall

ATTENDANCE = 'ATTENDANCE'
TAX = 'TAX'
MESS = 'MESS'
OTHER_REGULAR = 'OTHER_REGULAR'
LOAN = 'LOAN'
ADVANCE = 'ADVANCE'
#: A legacy arrear nothing can place. Collected last, which is where every arrear was
#: collected before v2, so an unknown key is never collected *earlier* than it used to be.
UNCLASSIFIED = 'UNCLASSIFIED'

FAMILIES = (ATTENDANCE, TAX, MESS, OTHER_REGULAR, LOAN, ADVANCE, UNCLASSIFIED)

#: The description the engine gives a monthly tax line item (``_calculate_tax`` and the
#: fixed-tax branch both use it), so ``Outstanding Monthly Tax Deduction From Salary``.
TAX_DESCRIPTIONS = frozenset({'Monthly Tax Deduction From Salary', 'Monthly Tax'})
ADVANCE_DESCRIPTION = 'Advance Recovery'

PAID_PREFIX = 'Paid '

ZERO = Decimal('0.00')


def description_of(key):
    """``'Outstanding Mess Fooding'`` → ``'Mess Fooding'``; also strips ``'Paid '``."""
    key = str(key or '')
    if key.startswith(PAID_PREFIX):
        key = key[len(PAID_PREFIX):]
    if key.startswith(waterfall.CARRIED_FORWARD_PREFIX):
        key = key[len(waterfall.CARRIED_FORWARD_PREFIX):]
    return key


class Classifier:
    """Classifies arrears keys for one company.

    Loan type and deduction names are read once, lazily, so classifying a whole sheet costs
    two queries rather than two per key.
    """

    def __init__(self, company=None, loan_names=None, deduction_names=None):
        self.company = company
        self._loan_names = set(loan_names) if loan_names is not None else None
        self._deduction_names = set(deduction_names) if deduction_names is not None else None

    @property
    def loan_names(self):
        if self._loan_names is None:
            from service_payroll.models import LoanType
            queryset = LoanType.objects.all()
            if self.company is not None:
                queryset = queryset.filter(company=self.company)
            self._loan_names = set(queryset.values_list('loan_name', flat=True))
        return self._loan_names

    @property
    def deduction_names(self):
        if self._deduction_names is None:
            from service_payroll.models import DeductionType
            queryset = DeductionType.objects.all()
            if self.company is not None and hasattr(DeductionType, 'company'):
                queryset = queryset.filter(company=self.company)
            self._deduction_names = set(queryset.values_list('deduction_name', flat=True))
        return self._deduction_names

    def by_description(self, description):
        from service_payroll.utils.utils_payroll import attendance_rules
        from service_payroll.utils.utils_payroll.deductions import mess_fooding

        if description in TAX_DESCRIPTIONS:
            return TAX
        if description == ADVANCE_DESCRIPTION:
            return ADVANCE
        if mess_fooding.is_mess_fooding_deduction(description):
            return MESS
        if (description in attendance_rules.ALL_ATTENDANCE_DESCRIPTIONS
                or description == 'Attendance Deduction'):
            return ATTENDANCE
        # A loan installment is described by its type name; one adjusted for a salary
        # advance carries a suffix (``_calculate_loan_deductions``).
        loan_name = description.split(' (adjusted for salary advance #')[0]
        if loan_name in self.loan_names:
            return LOAN
        if description in self.deduction_names:
            return OTHER_REGULAR
        return UNCLASSIFIED

    def for_arrears_key(self, key, families=None, sources=None):
        """The family of an arrears key on one ``OutstandingDeductions`` row.

        In order: the family the engine recorded, the balance the arrear is attributed to,
        the description.
        """
        recorded = (families or {}).get(key)
        if recorded in FAMILIES:
            return recorded

        for allocation in (sources or {}).get(key) or []:
            source_type = allocation.get('source_type')
            if source_type == waterfall.SOURCE_ADVANCE:
                return ADVANCE
            if source_type == waterfall.SOURCE_LOAN:
                return LOAN

        return self.by_description(description_of(key))


def carried_by_family(record, line_items=None, classifier=None):
    """``{family: {key: float}}`` — what ``record`` collected from earlier periods' arrears.

    Keys are the record's ``outstanding_deductions`` keys (``Paid Outstanding …``). An
    arrears line item that carries an advance or loan FK is filed by the FK, so an
    attributed recovery always lands under Advance/Loan whatever its description says.
    ``line_items`` is the record's live line items, passed in when the caller already has
    them (a sheet of 300 records should not query 300 times).
    """
    from service_payroll.utils.utils_payroll.deductions.ordering import family_for_line_item_type, OUTSTANDING_FAMILY

    classifier = classifier or Classifier(company=getattr(record.payroll_run, 'company', None))
    paid = getattr(record, 'outstanding_deductions', None) or {}
    result = {}

    if line_items is None and getattr(record, 'pk', None) is not None:
        line_items = list(record.line_items.all())

    # Attributed amounts per key, from the arrears line items' FKs.
    by_fk = {}
    for item in line_items or []:
        if family_for_line_item_type(getattr(item, 'line_item_type', None)) != OUTSTANDING_FAMILY:
            continue
        family = None
        if getattr(item, 'advance_id', None):
            family = ADVANCE
        elif getattr(item, 'loan_id', None):
            family = LOAN
        if family is None:
            continue
        key = f'{PAID_PREFIX}{item.description}'
        by_fk.setdefault(key, {}).setdefault(family, ZERO)
        by_fk[key][family] += Decimal(str(item.amount or 0))

    for key, amount in paid.items():
        amount = Decimal(str(amount or 0))
        if amount <= ZERO:
            continue
        remaining = amount
        for family, attributed in by_fk.get(key, {}).items():
            take = min(attributed, remaining)
            if take > ZERO:
                result.setdefault(family, {})
                result[family][key] = float(Decimal(str(result[family].get(key, 0))) + take)
                remaining -= take
        if remaining > ZERO:
            family = classifier.by_description(description_of(key))
            result.setdefault(family, {})
            result[family][key] = float(Decimal(str(result[family].get(key, 0))) + remaining)

    return result


def carried_totals(record, line_items=None, classifier=None):
    """``{family: Decimal}`` — :func:`carried_by_family` summed per family."""
    return {
        family: sum((Decimal(str(v)) for v in keys.values()), ZERO)
        for family, keys in carried_by_family(record, line_items, classifier).items()
    }
