"""
Salary Advance Forward Recovery Schedule — the loan report's mirror.

The body lives in :mod:`service_payroll.reports.base.mirrored`; only the
differences between a loan and an advance are declared, in
:mod:`service_payroll.reports.base.flavour`. See that module for why this is a
two-line file rather than a copy of the loan version.
"""

from ..base.flavour import ADVANCE
from ..base.mirrored import MirroredRecoveryScheduleReport


class AdvanceRecoveryScheduleReport(MirroredRecoveryScheduleReport):
    FLAVOUR = ADVANCE
    REPORT_NAME = 'Salary Advance Forward Recovery Schedule'
    SHEET_TITLE = 'Recovery Schedule'
