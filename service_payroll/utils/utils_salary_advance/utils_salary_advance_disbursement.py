"""
Disbursing an approved salary advance.

See ``_utils_erp_accounting/utils_disbursement.py`` for the flow; this module is where
advance code expects to find it. Replaces the old ``mark_paid``, which was a bare status
flip with no amount, date or account — nothing an accounting entry could be built from.
"""

from service_payroll.models import AdvanceDisbursement, SalaryAdvance
from service_payroll.utils._utils_erp_accounting.utils_disbursement import (
    AdvanceDisbursementUtilsBase,
)


class AdvanceDisbursementUtils(AdvanceDisbursementUtilsBase):
    model = AdvanceDisbursement
    parent_model = SalaryAdvance
