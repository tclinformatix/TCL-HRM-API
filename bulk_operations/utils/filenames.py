"""
Template download filenames.

The convention is:

    {company_short_name}-{Feature-Name}-Bulk-Upload-Template-{download_datetime}
"""
import re

from django.utils.timezone import localtime, now

#: Readable and filesystem-safe on Windows and Linux alike (no colons).
TIMESTAMP_FORMAT = '%d-%m-%Y_%H%M%S'

_NON_TOKEN = re.compile(r'[^A-Za-z0-9]+')
_REPEATED_DASH = re.compile(r'-{2,}')


def sanitize_token(value, fallback=''):
    """Collapse anything that is not alphanumeric into single dashes."""
    token = _NON_TOKEN.sub('-', str(value or '').strip())
    token = _REPEATED_DASH.sub('-', token).strip('-')
    return token or fallback


def company_short_label(company, fallback='Company'):
    """
    The company's short name, falling back to its full name.

    `business_company.models.Company.short_name` is blank by default, so
    plenty of companies leave it unset.
    """
    if company is None:
        return fallback
    short = getattr(company, 'short_name', None)
    if short and str(short).strip():
        return sanitize_token(short, fallback)
    full = getattr(company, 'name', None)
    return sanitize_token(full, fallback)


def build_template_filename(company, feature_label, extension, when=None):
    """
    `{company_short_name}-{Feature-Name}-Bulk-Upload-Template-{timestamp}.{ext}`
    """
    stamp = localtime(when or now()).strftime(TIMESTAMP_FORMAT)
    company_part = company_short_label(company)
    feature_part = sanitize_token(feature_label, 'Records')
    ext = str(extension or '').lstrip('.')
    return f'{company_part}-{feature_part}-Bulk-Upload-Template-{stamp}.{ext}'


def build_error_report_filename(company, feature_label, extension, when=None):
    """Same shape, so a user can tell a report from a template at a glance."""
    stamp = localtime(when or now()).strftime(TIMESTAMP_FORMAT)
    company_part = company_short_label(company)
    feature_part = sanitize_token(feature_label, 'Records')
    ext = str(extension or '').lstrip('.')
    return f'{company_part}-{feature_part}-Bulk-Upload-Errors-{stamp}.{ext}'
