"""
Everything a loan or salary-advance report needs, from one import.

A report module writes::

    from ..base import (
        BaseLoanReport, cards_section, card, column, table_section, FMT_MONEY, ...)

rather than reaching into ``report_engine`` and the payroll base separately.
That is deliberate: the section constructors and the payroll context are two
halves of the same authoring surface, and keeping the import line short is what
makes a new report genuinely one small file.
"""

from report_engine.formatting import (  # noqa: F401
    MONEY_DECIMALS, QTY_DECIMALS, ZERO, fmt_date, fmt_int, fmt_number,
    fmt_percent, parse_date, to_decimal, truthy,
)
from report_engine.renderer import BaseSectionReport  # noqa: F401
from report_engine.sections import (  # noqa: F401
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, FMT_TEXT,
    NUMERIC_FORMATS, breakdown_section, card, cards_section, chart,
    chart_section, column, countif, find_detail_section, group_row,
    info_section, is_group_row, is_marker, is_subtotal_row, note_section,
    paginate_grouped_rows, subtotal_row, sumif, table_section,
)

from . import recovery  # noqa: F401
from .context import PayrollReportContext  # noqa: F401
from .domain import (  # noqa: F401
    COMPANY_LOOKUPS, company_lookup_warnings, company_lookups, company_q,
    scope_to_companies, scope_to_company, validate_company_lookups,
)
from . import payroll_records  # noqa: F401
from .views import (  # noqa: F401
    ADVANCE_REPORT_FEATURE, AdvanceReportViewSet, LOAN_REPORT_FEATURE,
    LoanReportViewSet, PAYROLL_REPORT_FEATURE, PayrollReportViewSet,
)


class BasePayrollReport(BaseSectionReport):
    """Binds the payroll context so individual reports never repeat it."""

    CONTEXT_CLASS = PayrollReportContext


class BaseLoanReport(BasePayrollReport):
    """Loan reports: landscape by default (they are wide, employee-per-row)."""

    IS_LANDSCAPE = True


class BaseAdvanceReport(BasePayrollReport):
    IS_LANDSCAPE = True


class BasePayrollRunReport(BasePayrollReport):
    """Payroll reports: landscape, because a payroll sheet is employee-per-row and wide."""

    IS_LANDSCAPE = True
