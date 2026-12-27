"""
My Payroll: an employee's own payroll, period by period.

The employee is always the one logged in. An ``employee_id`` in the request is ignored, and a
record that is not theirs, or not approved yet, answers as if it did not exist.
"""

from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated

from manage_permissions.manage_permission_decorators import require_permission
from report_engine.views import SectionReportViewSetMixin

from ...reports.base import payroll_records as pr
from ...reports.payroll_employee_history.utils import PayrollEmployeeHistoryReport
from ...utils.utils_payroll import record_browser as browser
from ...utils.utils_payroll.utils_payroll_search import PayrollSearch
from .payroll_record_browser import BrowserResponses, NotFound, payslip_of, record_rows

FEATURE = 'my-payroll'
FILTERS = ('date_from', 'date_to', 'payment_status')
NO_EMPLOYEE = 'Your login is not linked to an employee, so it has no payroll.'


def own_records(request):
    employee = getattr(request.user, 'employee_profile', None)
    if employee is None:
        raise NotFound(NO_EMPLOYEE)
    return browser.employee_records(employee)


def own_filters(params):
    return {key: params[key] for key in FILTERS if params.get(key)}


class MyPayrollViewSet(BrowserResponses, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @require_permission([FEATURE], ['view'])
    def list(self, request):
        return self._respond('your payroll', lambda: self._list(request))

    def _list(self, request):
        params = own_filters(request.query_params)
        order = ('-payroll_run__pay_period__start_date', '-pk')
        records = (browser.filter_records(own_records(request), params, request)
            .select_related(*pr.SELECT_RELATED).prefetch_related('line_items').order_by(*order))
        page, paginator = PayrollSearch.paginate(
            request, records, PayrollSearch.record(), '', tiebreak=order)
        return {**paginator.get_paginated_response(record_rows(page)),
                'totals': browser.totals_of(paginator.matched)}

    @require_permission([FEATURE], ['view'])
    def retrieve(self, request, pk=None):
        return self._respond('your payslip', lambda: self._retrieve(request, pk))

    def _retrieve(self, request, pk):
        record = (own_records(request)
                  .select_related(*pr.SELECT_RELATED).prefetch_related('line_items')
                  .filter(pk=pk).first())
        if record is None:
            raise NotFound('Payslip not found.')
        payslip = payslip_of(record)
        # Who held the salary and why, and the remarks, were written for HR.
        payslip['hold'] = {'on_hold': True} if payslip['hold'] else None
        del payslip['remarks']
        return payslip


class MyPayrollHistoryReport(PayrollEmployeeHistoryReport):
    """The Employee Payroll History report, for the employee it is about."""

    def __init__(self, request):
        super().__init__(request)
        self.ctx.restrict_records = True

    def build(self, params):
        return super().build(own_filters(params))

    def _resolve(self, params, company):
        employee = getattr(self.ctx.request.user, 'employee_profile', None)
        if employee is None:
            raise ValidationError(NO_EMPLOYEE)
        return employee, browser.employee_records(employee)

    @staticmethod
    def _notes(open_rows):
        return ('Total Monthly Salary less Total Deductions is Net Payable. Location and '
                'designation are what they were when each payroll was calculated. Payroll '
                'appears here once it is approved. Dates select on the first day of the pay '
                'period.')


class MyPayrollHistoryViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]
    report_class = MyPayrollHistoryReport

    @require_permission([FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)
