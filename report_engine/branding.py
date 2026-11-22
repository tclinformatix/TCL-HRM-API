"""
Logo resolution shared by the PDF and Excel renderers, so both document headers
show the same pair of marks.

HRM owns ``business_company.Company``, so the company logo is read off the
model's ``FileField`` through its storage -- local disk, or the private R2
bucket in production, where there is no filesystem path. (ERP has to fetch the same image over HTTP from
this service and cache it, which is why its copy of the renderer is far more
involved here.) Either logo missing is a cosmetic problem only — every helper
degrades to ``None`` rather than raising, because a company that never uploaded
a logo must still be able to export a report.
"""

import os

from django.conf import settings

from utils.storage_helpers import field_file_exists, read_field_file

#: First non-empty of these is used, so a company that only uploaded one of the
#: variants still gets a mark on its reports.
LOGO_FIELDS = ('logo', 'big_logo', 'small_logo')


def _static_root():
    base = getattr(settings, 'STATIC_ROOT', None)
    if base:
        return base
    dirs = getattr(settings, 'STATICFILES_DIRS', None) or []
    return dirs[0] if dirs else None


def nexora_logo_path():
    """Absolute path to the NEXORA mark, or None when static files aren't collected."""
    base = _static_root()
    if not base:
        return None
    path = os.path.join(base, 'images', 'nexora.png')
    return path if os.path.exists(path) else None


def company_logo_file(company):
    """The first logo field whose file is actually stored, or None."""
    if company is None:
        return None
    for field in LOGO_FIELDS:
        file_field = getattr(company, field, None)
        if field_file_exists(file_field):
            return file_field
    return None


def company_logo_path(company):
    """Local path to the company's logo, or None.

    Only meaningful on filesystem storage; on R2 this is always None. Prefer
    ``company_logo_stream`` -- ReportLab and openpyxl both accept a stream.
    """
    file_field = company_logo_file(company)
    if file_field is None:
        return None
    try:
        return file_field.path
    except (ValueError, NotImplementedError):
        return None


def company_logo_stream(company):
    """The company's logo as a fresh ``BytesIO``, or None.

    openpyxl keeps the stream it is handed alive until the workbook is saved, so
    each caller gets its own buffer rather than a shared file handle.
    """
    file_field = company_logo_file(company)
    if file_field is None:
        return None
    return read_field_file(file_field)
