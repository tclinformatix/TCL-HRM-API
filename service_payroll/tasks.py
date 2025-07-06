from celery import shared_task
from datetime import date
from .models import PayrollSettings
from business_company.models import Company
import logging

logger = logging.getLogger(__name__)

@shared_task
def auto_update_fiscal_years(company_id=None):
    """
    Automatically update fiscal year dates if current date is past fiscal_end.
    Can run for all companies or one company.
    """
    today = date.today()
    settings = PayrollSettings.objects.all()

    if company_id:
        settings = settings.filter(company__id=company_id)

    updated = 0
    for setting in settings:
        if today > setting.fiscal_end:
            setting.fiscal_start = setting.fiscal_start.replace(year=setting.fiscal_start.year + 1)
            setting.fiscal_end = setting.fiscal_end.replace(year=setting.fiscal_end.year + 1)
            setting.save()
            updated += 1
            logger.info(f"Fiscal year updated for company {setting.company.name} to {setting.fiscal_start} - {setting.fiscal_end}")

    return {'updated_companies': updated}
