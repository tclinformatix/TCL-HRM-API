"""
Everything a workforce report needs, from one import.

A report module writes::

    from hr_reports import (
        BaseWorkforceReport, cards_section, card, column, table_section, FMT_INT, ...)

rather than reaching into ``report_engine`` and this package separately. That is
deliberate, and it is the same choice ``service_payroll.reports.base`` made: the
section constructors and the workforce context are two halves of one authoring
surface, and keeping the import line short is what makes a new report genuinely
one small file.

This package is a plain Python package, not a Django app -- it owns no models
and no migrations, exactly like ``report_engine`` beside it.
"""

from report_engine.formatting import (  # noqa: F401
    MONEY_DECIMALS, QTY_DECIMALS, ZERO, company_display_name, fmt_date, fmt_int,
    fmt_money, fmt_number, fmt_percent, parse_date, to_decimal, truthy,
)
from report_engine.renderer import BaseSectionReport  # noqa: F401
from report_engine.sections import (  # noqa: F401
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, FMT_TEXT,
    NUMERIC_FORMATS, breakdown_section, card, cards_section, chart,
    chart_section, column, countif, find_detail_section, group_row,
    info_section, is_group_row, is_marker, is_subtotal_row, note_section,
    paginate_grouped_rows, subtotal_row, sumif, table_section,
)

from .catalogue import (  # noqa: F401
    COMMON_FILTERS, GROUPS, PERIOD, WORKFORCE, build_catalogue, merge_filters, slugs,
)
from .catalogue_views import WorkforceCatalogueViewSet  # noqa: F401
from .context import (  # noqa: F401
    EMPLOYED_STATUSES, EMPLOYMENT_STATUSES, WorkforceReportContext,
)
from .views import WorkforceReportViewSetMixin  # noqa: F401


class BaseWorkforceReport(BaseSectionReport):
    """
    Binds the workforce context so individual reports never repeat it.

    Landscape by default: a workforce report is employee-per-row and wide.
    """

    CONTEXT_CLASS = WorkforceReportContext
    IS_LANDSCAPE = True
