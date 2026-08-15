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
