"""Shared plumbing for the reconciliation commands."""
from django.core.management.base import BaseCommand


class ReportingCommand(BaseCommand):
    """
    Prints the (style, line) pairs `reconcile.format_report` produces.

    Styles are looked up leniently: a report should never be lost because it
    named a style attribute this Django version does not define.
    """

    def _styled(self, style, line):
        if not style:
            return line
        painter = getattr(self.style, style, None)
        return painter(line) if callable(painter) else line

    def write_report(self, lines):
        for style, line in lines:
            self.stdout.write(self._styled(style, line))
