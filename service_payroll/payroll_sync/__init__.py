"""
Warns when a payroll input changes after the employee's payroll was calculated.

See ``registry.py`` for how inputs are described, ``sources.py`` for which ones are
watched, and ``tracking.py`` for how changes become ``PayrollSyncIssue`` rows and how
recalculating resolves them.
"""

from .tracking import (  # noqa: F401
    TRACKED_RUN_STATUSES, dismiss_issue, flag_objects, open_issues, pending_issue_ids, resolve_issues,
    suppress_tracking, suppressed, visible_issues,
)


def setup():
    """Called from ``ServicePayrollConfig.ready``."""
    from .sources import register_all
    from .tracking import connect_signals

    register_all()
    connect_signals()
