"""
Domain-neutral number/date formatting and filename conventions shared by every
report, regardless of which module's data it renders.
"""

import re
from datetime import datetime, date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.timezone import localtime, now

ZERO = Decimal('0')

# HRM is a payroll domain: every figure is currency, and payroll everywhere else
# in this codebase prints two decimal places. (ERP's copy of this module uses
# three because inventory quantities are measured to 3dp.)
QTY_DECIMALS = 2
MONEY_DECIMALS = 2

_SLUG_RE = re.compile(r'[^A-Za-z0-9]+')


def slug_part(value, fallback=''):
    """Filename-safe token: 'Tanvir Constructions Ltd.' -> 'Tanvir-Constructions-Ltd'."""
    text = _SLUG_RE.sub('-', str(value or '')).strip('-')
    return text or fallback


def company_display_name(company):
    """
    HRM's ``business_company.Company`` names the field ``name``; the ERP-side
    snapshot calls it ``company_name``. Accept either so a report can be handed
    either object without caring which service owns it.
    """
    if company is None:
        return ''
    return getattr(company, 'name', '') or getattr(company, 'company_name', '') or ''


def build_report_filename(company, report_name):
    """
    House download-name convention:
    ``{company}-{report_name}-{YYYYMMDD-HHMMSS}``

    The stamp is server-local time, i.e. the moment the user downloaded the
    report, so two exports of the same report never overwrite each other.
    """
    stamp = localtime(now()).strftime('%Y%m%d-%H%M%S')
    return (f"{slug_part(company_display_name(company), 'NEXORA')}"
            f"-{slug_part(report_name, 'Report')}-{stamp}")


# ── number / date formatting shared by both renderers ────────────────────────

def to_decimal(value, default=ZERO):
    if value is None or value == '':
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return default


def fmt_number(value, decimals=QTY_DECIMALS):
    """Accounting-style thousands separators, e.g. 1,342.000. '' for blanks."""
    if value is None or value == '':
        return ''
    try:
        return f"{Decimal(str(value)):,.{decimals}f}"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def fmt_int(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value if value is not None else '')


# ── South Asian (lakh / crore) presentation ──────────────────────────────────
#
# A bank advice is read by a bank clerk in Dhaka, and Tk 20,83,301 is the shape
# they check against. `fmt_number` groups in thousands, which is right for every
# internal report and wrong on a letter that leaves the building — so the choice
# is made per document rather than globally.

FORMAT_INTERNATIONAL = 'INTERNATIONAL'
FORMAT_SOUTH_ASIAN = 'SOUTH_ASIAN'
NUMBER_FORMATS = (FORMAT_SOUTH_ASIAN, FORMAT_INTERNATIONAL)


def fmt_lakh(value, decimals=MONEY_DECIMALS):
    """Lakh/crore grouping: ``2083301`` -> ``'20,83,301.00'``.

    The last three digits group as one, everything above them in twos — which is
    why this cannot be done with a format spec.
    """
    if value is None or value == '':
        return ''
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)

    sign = '-' if amount < 0 else ''
    plain = f"{abs(amount):.{decimals}f}"
    whole, _, fraction = plain.partition('.')

    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            head, chunk = head[:-2], head[-2:]
            parts.insert(0, chunk)
        if head:
            parts.insert(0, head)
        whole = ','.join(parts + [tail])

    return f"{sign}{whole}" + (f'.{fraction}' if fraction else '')


def fmt_money(value, number_format=FORMAT_INTERNATIONAL, decimals=MONEY_DECIMALS):
    """`fmt_number` or `fmt_lakh`, whichever the document asked for."""
    if number_format == FORMAT_SOUTH_ASIAN:
        return fmt_lakh(value, decimals)
    return fmt_number(value, decimals)


_ONES = ('', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
         'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
         'Seventeen', 'Eighteen', 'Nineteen')
_TENS = ('', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy',
         'Eighty', 'Ninety')

#: ``(divisor, name)`` largest first. The two systems differ only here.
_SOUTH_ASIAN_SCALES = ((10 ** 7, 'Crore'), (10 ** 5, 'Lakh'),
                       (1000, 'Thousand'), (100, 'Hundred'))
_INTERNATIONAL_SCALES = ((10 ** 12, 'Trillion'), (10 ** 9, 'Billion'),
                         (10 ** 6, 'Million'), (1000, 'Thousand'), (100, 'Hundred'))


def _words_below_hundred(number):
    if number < 20:
        return _ONES[number]
    tens, ones = divmod(number, 10)
    return _TENS[tens] + (f' {_ONES[ones]}' if ones else '')


def _words(number, scales):
    if number < 100:
        return _words_below_hundred(number)
    for divisor, name in scales:
        if number >= divisor:
            head, tail = divmod(number, divisor)
            spoken = f'{_words(head, scales)} {name}'
            return f'{spoken} {_words(tail, scales)}' if tail else spoken
    return _words_below_hundred(number)


def amount_in_words(value, *, currency='Taka', fraction_unit='Paisa',
                    number_format=FORMAT_SOUTH_ASIAN):
    """
    ``2083301`` -> ``'Taka Twenty Lakh Eighty Three Thousand Three Hundred One Only'``.

    On a bank advice the figure in words is what the bank pays against when the
    digits are smudged or disputed, so it is stored on the advice rather than
    recomputed at print time — see ``BankAdvice.amount_in_words``.

    Paisa are spoken only when there are any: "and Fifty Paisa Only" on a round
    figure reads as an error to the person checking it.
    """
    amount = to_decimal(value)
    if amount < 0:
        return f'Minus {amount_in_words(-amount, currency=currency, fraction_unit=fraction_unit, number_format=number_format)}'

    scales = (_SOUTH_ASIAN_SCALES if number_format == FORMAT_SOUTH_ASIAN
              else _INTERNATIONAL_SCALES)
    quantised = amount.quantize(Decimal('0.01'))
    whole = int(quantised)
    paisa = int((quantised - whole) * 100)

    spoken = _words(whole, scales) or 'Zero'
    parts = [currency, spoken] if currency else [spoken]
    if paisa:
        parts += ['and', _words(paisa, scales), fraction_unit]
    parts.append('Only')
    return ' '.join(part for part in parts if part)


def fmt_percent(value, decimals=1):
    if value is None or value == '':
        return ''
    try:
        return f"{Decimal(str(value)):,.{decimals}f}%"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


def fmt_date(value, pattern='%d %b %Y'):
    if not value:
        return ''
    if isinstance(value, datetime):
        value = localtime(value)
    try:
        return value.strftime(pattern)
    except AttributeError:
        return str(value)


def parse_date(value, field='date'):
    """Accept 'YYYY-MM-DD' (the shape every frontend filter sends). None passes through."""
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    for pattern in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value).strip(), pattern).date()
        except ValueError:
            continue
    raise ValidationError(f"'{field}' must be a valid date (YYYY-MM-DD).")


def truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')
