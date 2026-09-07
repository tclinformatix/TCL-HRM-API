"""
Shared helpers for the per-record "Download Application" endpoints.

The loan, salary-advance and payroll-payment-collection details pages all offer
the same button: pick a template (or accept the enforced default) and download
the application document as a PDF. These two functions are the whole of that
behaviour, so each module's viewset is a permission wrapper rather than a copy.
"""

from .context import (
    ApplicationContextBuilder, resolve_template, _enforce_default_for,
)
from .renderer import ApplicationPDFRenderer, ApplicationRenderer


def build_application_pdf_response(request, record, module, template_id=None):
    """Render ``record``'s application document as an inline PDF response."""
    company = record.employee.employee_company
    template = resolve_template(company, module, template_id)
    context = ApplicationContextBuilder(record, module, request).build()
    renderer = ApplicationRenderer(template, context, module)
    return ApplicationPDFRenderer(request, renderer).render_response()


def application_template_options(company, module):
    """The template picker payload for a details page.

    ``enforce_default`` / a single active template both mean "nothing to choose"
    — the frontend then skips the picker and opens the document directly.
    """
    from ...models import ApplicationTemplate

    enforced = _enforce_default_for(company, module)
    templates = ApplicationTemplate.objects.filter(
        company=company, module=module, is_active=True
    ).order_by('-is_default', 'name')
    chosen = resolve_template(company, module, None, enforced)
    return {
        'enforce_default': enforced,
        'selected_id': chosen.pk if chosen else None,
        'templates': [{'id': t.pk, 'name': t.name, 'is_default': t.is_default}
                      for t in templates],
    }
