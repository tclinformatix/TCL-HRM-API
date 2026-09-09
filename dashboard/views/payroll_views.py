"""
Payroll analytics endpoints.

Five actions, five providers, no logic -- the scoping, the arithmetic and the
error shaping all live behind `AnalyticsViewSetMixin.serve`.

The decorator lists BOTH features because `require_permission` OR's the ones it
is given, and the tab genuinely has two audiences: the analyst who reads payroll
(`payroll-reports`) and the operator who produces it (`payroll-run-management`).
That has to be spelled out here as well as on the provider, because the decorator
is the outer gate and the provider's `requires` is the inner one; if they
disagreed the endpoint would either refuse a widget the manifest offered or serve
one it hid. `catalog.validate()` asserts the provider half matches the catalogue;
these two literals are what tie the decorator to the same pair.

The literals must stay literal: `manage_permissions/registry.py` reads these
arguments at import time to discover what the code requires, and a name built
from a variable is invisible to `sync_permissions`.
"""
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from manage_permissions.manage_permission_decorators import require_permission

from dashboard.core import features as F
from dashboard.views.analytics_views import AnalyticsViewSetMixin


class PayrollAnalyticsViewSet(AnalyticsViewSetMixin, viewsets.ViewSet):
    """`/api/dashboard/payroll/*`"""

    permission_classes = [IsAuthenticated]

    @require_permission(['payroll-reports', 'payroll-run-management'], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """One pay period: what it cost, who has been paid, who is missing."""
        return self.serve('payroll.summary')

    @require_permission(['payroll-reports', 'payroll-run-management'], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='periods')
    def periods(self, request):
        """The last twelve periods, feeding both the trend and the table."""
        return self.serve('payroll.periods')

    @require_permission(['payroll-reports', 'payroll-run-management'], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='deductions')
    def deductions(self, request):
        """Deduction families in the order the engine applies them."""
        return self.serve('payroll.deductions')

    @require_permission(['payroll-reports', 'payroll-run-management'], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='exceptions')
    def exceptions(self, request):
        """Failed postings, stuck runs, unpaid salaries and uncovered employees."""
        return self.serve('payroll.exceptions')

    @require_permission(['payroll-reports', 'payroll-run-management'], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='forecast')
    def forecast(self, request):
        """Next period's estimated cost, with everything it does not model named."""
        return self.serve('payroll.forecast')

    @require_permission(['payroll-reports', 'payroll-run-management'], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='comparison')
    def comparison(self, request):
        """Two pay periods, and the joiners, leavers and pay changes between them."""
        return self.serve('payroll.comparison')

    # The one action on this viewset that is NOT gated on the pair above.
    # `mark-as-pay` is what `PayrollRunViewSet.mark_as_paid` enforces, so this
    # answers "who has not been paid" only for people who can pay them. An analyst
    # holding `payroll-reports:view` reads the disbursement RATE on the period
    # summary; the queue of runs with money still to move is an operator's screen.
    @require_permission(['payroll-run-management'], ['mark-as-pay'])
    @action(detail=False, methods=['GET'], url_path='disbursement')
    def disbursement(self, request):
        """Run-by-run disbursement state, and the salaries still to move."""
        return self.serve('payroll.disbursement')
