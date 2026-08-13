"""
Salary Advance Arrears and Defaulters — the loan report's mirror.

The body lives in :mod:`service_payroll.reports.base.mirrored`; only the
differences between a loan and an advance are declared, in
:mod:`service_payroll.reports.base.flavour`. See that module for why this is a
two-line file rather than a copy of the loan version.
"""

from ..base.flavour import ADVANCE
from ..base.mirrored import MirroredArrearsReport


class AdvanceArrearsReport(MirroredArrearsReport):
    FLAVOUR = ADVANCE
    REPORT_NAME = 'Salary Advance Arrears and Defaulters'
    SHEET_TITLE = 'Advance Arrears'
