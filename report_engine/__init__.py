"""
Domain-neutral section-spec report engine.

A report is one small file returning a declarative list of sections; this
package renders that same list three ways — JSON preview for the on-screen hub,
a ReportLab PDF, and a live-formula openpyxl workbook — so the three can never
disagree about a number.

A domain module supplies its own request-scoped context class (company
resolution, filter parsing) and its own permission feature name; this package
supplies everything else: the section constructors, chart builders, Bangla-safe
text handling, and the renderers.

Ported from the ERP project's ``report_engine``, which was itself extracted out
of ``inventory_management.reports.base`` once 27 reports had proved the shape.
The HRM-specific differences are deliberate and documented at each site:

* :mod:`.text_safety` is font-aware rather than cp1252-only, because HRM
  employee names are Bangla;
* :mod:`.formatting` prints two decimals, not three — every payroll figure is
  currency;
* the company logo is read off the local ``Company`` model rather than fetched
  over HTTP;
* page furniture comes from ``system_manager.utils.numbered_canvas``.
"""
