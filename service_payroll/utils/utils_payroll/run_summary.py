"""
The payroll run's "Summary of Salary" page, defined once for every surface that shows it.

The run export (``PayrollRunViewSet.export_payroll_run``) prints it as page one of the PDF and
as the Excel ``Summary`` sheet; the records page shows it as JSON (``get_run_summary``). Each
surface used to work out the location columns and the payment tables itself, so they are here:

* :func:`summary_columns` - the location columns, in order, with their headers.
* :func:`payment_key` and :class:`PaymentAccumulator` - the Salary Payment, Salary Already
  Paid and Due Salary tables.
* :func:`build_run_summary` - the whole page for one run, as plain data.

The Particulars table is :class:`sheet_layout.SummaryAccumulator`.
"""

from collections import defaultdict
from decimal import Decimal

from service_payroll.utils.utils_payroll import sheet_layout
from service_payroll.utils.utils_payroll.calculation import families
from service_payroll.utils.utils_payroll.payroll_location import (
    RECORD_SNAPSHOT_SELECT, record_location,
)

ZERO = Decimal('0.00')
UNKNOWN_LOCATION = 'Unknown'
CASH_PAYMENT = 'Cash Payment'
PAYMENT_TABLES = (
    # (table title, total row label, which records)
    ('Salary Payment', 'Grand Total', None),
    ('Salary Already Paid', 'Total Payment', True),
    ('Due Salary', 'Total Payment', False),
)


def payroll_statement_payment_details(employee):
    """Return the bank details used by the payroll disbursement report.

    The payroll statement's payment breakdown must classify employees from the
    same bank information as ``export_main_report``. PaymentMethod can be stale
    or configured differently, and using it here moved otherwise banked salary
    into the cash row.
    """
    try:
        bank_info = employee.employeebankinformation
        bank_name = (bank_info.bank_name or '').strip()
        account_number = bank_info.account_number or 'Not Available'
    except Exception:
        bank_name = ''
        account_number = 'Not Available'

    if bank_name.lower() in {'', 'not available', 'n/a', 'cash', '-'}:
        return 'CASH', 'Cash', '-'
    return 'BANK', bank_name, account_number


CASH_DETAILS = ('CASH', 'Cash', '-')


def record_payment_details(record):
    """``(type, bank name, account number)`` a record's salary is reported under.

    Once the run is approved this is the snapshot taken at approval
    (:func:`snapshot_payment_details`), so an approved statement keeps saying what the
    Managing Director signed even after the employee's bank details change - a new joiner
    paid in cash in July who gets an account in August stays a July cash payment. Before
    approval, and for a record approved before the snapshot existed and never backfilled,
    it is the employee's current bank information.
    """
    if record.approved_payment_type == 'CASH':
        return CASH_DETAILS
    if record.approved_payment_type == 'BANK':
        return ('BANK', record.approved_bank_name,
                record.approved_account_number or 'Not Available')
    return payroll_statement_payment_details(record.employee)


def snapshot_payment_details(payroll_run, *, overrides=None):
    """Freeze every record's payment classification as the run is approved.

    ``overrides`` maps a record pk to the ``(type, bank, account)`` to store instead of the
    employee's current details - the backfill uses it for records it knows were paid in
    cash. Returns the number of records written.
    """
    from service_payroll.models import PayrollRecord

    overrides = overrides or {}
    records = list(
        PayrollRecord.objects
        .filter(payroll_run=payroll_run)
        .select_related('employee', 'employee__employeebankinformation')
    )
    for record in records:
        kind, bank_name, account = overrides.get(record.pk) or \
            payroll_statement_payment_details(record.employee)
        record.approved_payment_type = kind
        record.approved_bank_name = '' if kind == 'CASH' else (bank_name or '')[:255]
        record.approved_account_number = '' if kind == 'CASH' else (account or '')[:100]
    PayrollRecord.objects.bulk_update(
        records,
        ['approved_payment_type', 'approved_bank_name', 'approved_account_number'],
        batch_size=500,
    )
    return len(records)


def clear_payment_snapshot(payroll_run):
    """Undo :func:`snapshot_payment_details` - the run is no longer approved."""
    from service_payroll.models import PayrollRecord

    return PayrollRecord.objects.filter(payroll_run=payroll_run).update(
        approved_payment_type='', approved_bank_name='', approved_account_number='')


def shorten_location_name(name, max_length=10):
    """Best-effort short code for a location that has no ``short_name``."""
    from service_payroll.utils.utils_payroll.utils_payroll import PayrollRunExportUtils
    return PayrollRunExportUtils._shorten_location_name(name, max_length)


def summary_columns(data_locations, payroll_locations, stored_short_names):
    """``(location_names, short_name_map)`` for the summary's location columns.

    The run's own locations lead, in the order given (by name) and only those with records;
    any other location the records fall under follows alphabetically. A header is the
    location's short name, or a generated abbreviation, made unique with a counter.
    """
    data_locations = sorted(set(data_locations))
    if payroll_locations:
        location_names = [loc for loc in payroll_locations if loc in data_locations]
        location_names += [loc for loc in data_locations if loc not in location_names]
    else:
        location_names = data_locations

    used_short_names = {}
    short_name_map = {}
    for loc in location_names:
        short = stored_short_names.get(loc) or shorten_location_name(loc)
        if short in used_short_names:
            used_short_names[short] += 1
            short = f"{short}{used_short_names[short]}"
        else:
            used_short_names[short] = 1
        short_name_map[loc] = short
    return location_names, short_name_map


def payment_key(payment_method, bank_name):
    """The payment-table row a record's salary goes under: its bank, or Cash Payment."""
    if payment_method == 'BANK':
        bank_name = str(bank_name or '').strip()
        if bank_name and bank_name not in ('Not Available', '-', 'Cash'):
            return bank_name
    return CASH_PAYMENT


class PaymentAccumulator:
    """Per-location net payable by payment row, for the three payment tables."""

    def __init__(self):
        self.net = defaultdict(lambda: ZERO)
        self.breakdowns = {
            None: defaultdict(lambda: defaultdict(lambda: ZERO)),
            True: defaultdict(lambda: defaultdict(lambda: ZERO)),
            False: defaultdict(lambda: defaultdict(lambda: ZERO)),
        }

    def add(self, location, net_payable, key, is_paid):
        self.net[location] += net_payable
        self.breakdowns[None][location][key] += net_payable
        self.breakdowns[bool(is_paid)][location][key] += net_payable

    def tables(self, location_names):
        """``[(title, rows, keys)]``; rows are ``(label, {location: Decimal}, is_total, False)``
        - bank rows A-Z, Cash Payment last, then the total row - and ``keys`` the labels of
        the rows the total sums."""
        tables = []
        for title, total_label, which in PAYMENT_TABLES:
            breakdown = self.breakdowns[which]
            found = {key for loc_map in breakdown.values() for key in loc_map}
            keys = sorted(k for k in found if k != CASH_PAYMENT)
            if CASH_PAYMENT in found:
                keys.append(CASH_PAYMENT)
            rows = [
                (key, {loc: breakdown.get(loc, {}).get(key, ZERO) for loc in location_names}, False, False)
                for key in keys
            ]
            if which is None:
                totals = {loc: self.net.get(loc, ZERO) for loc in location_names}
            else:
                totals = {loc: sum(breakdown.get(loc, {}).values(), ZERO) for loc in location_names}
            rows.append((total_label, totals, True, False))
            tables.append((title, rows, keys))
        return tables


def _amount(value):
    return str(Decimal(value or 0).quantize(ZERO))


def _table_json(title, rows, location_names):
    out = []
    for label, values, is_total, is_text in rows:
        if is_text:
            out.append({'label': label, 'is_text': True, 'text': values.get('__total__', '')})
            continue
        cells = {loc: values.get(loc, ZERO) for loc in location_names}
        out.append({
            'label': label,
            'is_total': is_total,
            'values': {loc: _amount(v) for loc, v in cells.items()},
            'total': _amount(sum(cells.values(), ZERO)),
        })
    return {'title': title, 'rows': out}


def build_run_summary(payroll_run):
    """The run's Summary of Salary page as plain data, over its saved records at every location.

    The same figures as page one of the run export with no location filter: see the module
    docstring for the shape's parts, and the records page's Summary tab for its reader.
    """
    from service_payroll.models import PayrollRecord

    company = payroll_run.company
    pay_period = payroll_run.pay_period
    payroll_name = f'{pay_period.start_date.strftime("%B")} - {pay_period.end_date.year}'
    month_label = pay_period.start_date.strftime("%b'%y")

    records = (
        PayrollRecord.objects
        .filter(payroll_run=payroll_run, employee__employee_company=company)
        .select_related('employee', 'employee__employeebankinformation', *RECORD_SNAPSHOT_SELECT)
        .prefetch_related('line_items')
        .order_by('employee__employee_id')
    )

    run_locations = list(payroll_run.location.all().order_by('name'))
    stored_short_names = {loc.name: loc.short_name for loc in run_locations if loc.short_name}

    classifier = families.Classifier(company=company)
    sheet_summary = sheet_layout.SummaryAccumulator(tax_carried_in_tds=True)
    payments = PaymentAccumulator()
    data_locations = set()
    for record in records:
        location = record_location(record)
        if location and location.short_name:
            stored_short_names[location.name] = location.short_name
        location_name = location.name if location else UNKNOWN_LOCATION
        data_locations.add(location_name)

        sheet = sheet_layout.sheet_values(record, list(record.line_items.all()), classifier)
        sheet_summary.add(location_name, sheet)
        payment_method, bank_name, _account = record_payment_details(record)
        payments.add(location_name, Decimal(str(sheet['net_payable'] or 0)),
                     payment_key(payment_method, bank_name), record.is_paid)

    location_names, short_name_map = summary_columns(
        data_locations, [loc.name for loc in run_locations], stored_short_names)

    # The run's locations, not just those with records - as the PDF names them.
    label_locations = [loc.name for loc in run_locations] or location_names
    locations_label = ', '.join(
        short_name_map.get(loc) or stored_short_names.get(loc) or shorten_location_name(loc)
        for loc in label_locations
    ) or 'All Locations'

    summary = {
        'title': 'Summary of Salary',
        'subtitle': f'{locations_label} for {payroll_name}',
        'company_name': company.name,
        'payroll_name': payroll_name,
        'month_label': month_label,
        'columns': [{'key': loc, 'header': short_name_map[loc]} for loc in location_names],
        'tables': [],
    }
    if not location_names:
        return summary

    sheet_rows, _formulas = sheet_summary.rows(location_names)
    particulars = [('Month', {'__total__': month_label}, False, True)]
    particulars += [(label, values, is_total, False) for label, values, is_total in sheet_rows]
    summary['tables'].append(_table_json('Particulars', particulars, location_names))
    for title, rows, _keys in payments.tables(location_names):
        summary['tables'].append(_table_json(title, rows, location_names))
    return summary
