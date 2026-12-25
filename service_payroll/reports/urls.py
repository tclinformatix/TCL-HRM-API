"""
Report routes for both modules.

Every report gets the same three endpoints under its slug::

    <slug>/preview/   JSON sections for the on-screen hub
    <slug>/pdf/       inline PDF (opens in a new browser tab)
    <slug>/excel/     .xlsx download (live formulas + charts)

plus the two hub metadata endpoints. :func:`report_routes` builds the triple, so
adding a report is a registry entry, a report folder, and one line in
``LOAN_REPORT_VIEWSETS`` / ``ADVANCE_REPORT_VIEWSETS`` — never a hand-written
URL triple that can drift from its slug.
"""

from django.urls import path

from .advance_approval_pipeline.views import AdvanceApprovalPipelineReportViewSet
from .advance_arrears.views import AdvanceArrearsReportViewSet
from .advance_employee_history.views import AdvanceEmployeeHistoryReportViewSet
from .advance_exposure.views import AdvanceExposureReportViewSet
from .advance_pay_period.views import AdvancePayPeriodReportViewSet
from .advance_recovery_schedule.views import AdvanceRecoveryScheduleReportViewSet
from .advance_register.views import AdvanceRegisterReportViewSet
from .advance_statement.views import AdvanceStatementReportViewSet
from .emergency_payout_register.views import EmergencyPayoutRegisterReportViewSet
from .catalogue.views import (
    AdvanceReportCatalogueViewSet, LoanReportCatalogueViewSet,
    PayrollReportCatalogueHubViewSet,
)
from .loan_approval_pipeline.views import LoanApprovalPipelineReportViewSet
from .loan_arrears.views import LoanArrearsReportViewSet
from .loan_employee_history.views import LoanEmployeeHistoryReportViewSet
from .loan_exposure.views import LoanExposureReportViewSet
from .loan_pay_period.views import LoanPayPeriodReportViewSet
from .loan_recovery_schedule.views import LoanRecoveryScheduleReportViewSet
from .loan_statement.views import LoanStatementReportViewSet
from .loan_register.views import LoanRegisterReportViewSet
from .payroll_comparison.views import PayrollComparisonReportViewSet
from .payroll_deduction_summary.views import PayrollDeductionSummaryReportViewSet
from .bank_advice_register.views import BankAdviceRegisterReportViewSet
from .payroll_disbursement.views import PayrollDisbursementReportViewSet
from .payroll_employee_history.views import PayrollEmployeeHistoryReportViewSet
from .payroll_location_summary.views import PayrollLocationSummaryReportViewSet
from .payroll_pay_period.views import PayrollPayPeriodReportViewSet
from .payroll_register.views import PayrollRegisterReportViewSet
from .payroll_record_downloads.views import RECORD_REPORT_VIEWSETS
from .payroll_tax_summary.views import PayrollTaxSummaryReportViewSet

#: ``{slug: viewset}``. A slug here must match the registry's, or the hub will
#: render a card whose endpoints 404.
LOAN_REPORT_VIEWSETS = {
    'loan-register': LoanRegisterReportViewSet,
    'loan-exposure': LoanExposureReportViewSet,
    'loan-recovery-schedule': LoanRecoveryScheduleReportViewSet,
    'loan-arrears': LoanArrearsReportViewSet,
    'loan-pay-period': LoanPayPeriodReportViewSet,
    'loan-approval-pipeline': LoanApprovalPipelineReportViewSet,
    'loan-statement': LoanStatementReportViewSet,
    'loan-employee-history': LoanEmployeeHistoryReportViewSet,
}

ADVANCE_REPORT_VIEWSETS = {
    'advance-register': AdvanceRegisterReportViewSet,
    'advance-exposure': AdvanceExposureReportViewSet,
    'advance-pay-period': AdvancePayPeriodReportViewSet,
    'advance-recovery-schedule': AdvanceRecoveryScheduleReportViewSet,
    'advance-arrears': AdvanceArrearsReportViewSet,
    'advance-approval-pipeline': AdvanceApprovalPipelineReportViewSet,
    'advance-statement': AdvanceStatementReportViewSet,
    'advance-employee-history': AdvanceEmployeeHistoryReportViewSet,
    'emergency-payout-register': EmergencyPayoutRegisterReportViewSet,
}


#: The payroll module's reports. These replace the hand-rolled reportlab/openpyxl exports
#: on PayrollRunExportUtils, which sent every PDF as an attachment — report_engine serves
#: them inline, so a payroll report is previewed before it is downloaded.
PAYROLL_REPORT_VIEWSETS = {
    'payroll-register': PayrollRegisterReportViewSet,
    'payroll-location-summary': PayrollLocationSummaryReportViewSet,
    'payroll-pay-period': PayrollPayPeriodReportViewSet,
    'payroll-comparison': PayrollComparisonReportViewSet,
    'payroll-deduction-summary': PayrollDeductionSummaryReportViewSet,
    'payroll-tax-summary': PayrollTaxSummaryReportViewSet,
    'payroll-disbursement': PayrollDisbursementReportViewSet,
    'bank-advice-register': BankAdviceRegisterReportViewSet,
    'payroll-employee-history': PayrollEmployeeHistoryReportViewSet,
}


def report_routes(viewsets_by_slug):
    routes = []
    for slug, viewset in viewsets_by_slug.items():
        routes += [
            path(f'{slug}/preview/', viewset.as_view({'get': 'preview'}),
                 name=f'{slug}-preview'),
            path(f'{slug}/pdf/', viewset.as_view({'get': 'export_pdf'}),
                 name=f'{slug}-pdf'),
            path(f'{slug}/excel/', viewset.as_view({'get': 'export_excel'}),
                 name=f'{slug}-excel'),
        ]
    return routes


def catalogue_routes(viewset, prefix):
    return [
        path('catalogue/list/', viewset.as_view({'get': 'list_catalogue'}),
             name=f'{prefix}-catalogue-list'),
        path('catalogue/utils/', viewset.as_view({'get': 'utils'}),
             name=f'{prefix}-catalogue-utils'),
    ]


loan_report_routes = (catalogue_routes(LoanReportCatalogueViewSet, 'loan-reports')
                      + report_routes(LOAN_REPORT_VIEWSETS))

advance_report_routes = (catalogue_routes(AdvanceReportCatalogueViewSet, 'advance-reports')
                         + report_routes(ADVANCE_REPORT_VIEWSETS))

payroll_report_routes = (catalogue_routes(PayrollReportCatalogueHubViewSet, 'payroll-reports')
                         + report_routes(PAYROLL_REPORT_VIEWSETS))


#: The Payroll Records menu's downloads: the same reports, under that menu's own permission
#: and narrowed to the reader's locations. Mounted at ``payroll-records/reports/``.
payroll_record_report_routes = report_routes(RECORD_REPORT_VIEWSETS)


# ── dashboards ───────────────────────────────────────────────────────────────
# Mounted under each module's own prefix rather than under `reports/`: the
# dashboard sits on the management list page, not in the report hub, and carries
# that page's permission.
from .dashboard.views import (
    AdvanceDashboardViewSet, LoanDashboardViewSet, PayPeriodDashboardViewSet,
)

# The pay-period detail page. Registered here beside the other dashboards rather than in the
# pay-period routes, so all three stay one obvious group.
pay_period_dashboard_routes = [
    path('<int:pk>/dashboard/', PayPeriodDashboardViewSet.as_view({'get': 'dashboard'}),
         name='pay-period-dashboard'),
]

loan_dashboard_routes = [
    path('company-summary/', LoanDashboardViewSet.as_view({'get': 'company_summary'}),
         name='loan-dashboard-company-summary'),
]

advance_dashboard_routes = [
    path('company-summary/', AdvanceDashboardViewSet.as_view({'get': 'company_summary'}),
         name='advance-dashboard-company-summary'),
]
