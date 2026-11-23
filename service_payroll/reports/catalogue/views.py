"""
Hub metadata endpoints.

    GET reports/catalogue/list/    the report catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   filter option sources for a company

The hub renders itself from these two, so a report added to the registry appears
in the UI without a frontend change.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from business_company.models import CompanyDepartment, Designation
from employee.models import EmployeeBasicInformation
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from ...models import (
    BankAdvice, EmergencyAdvancePayout, EmployeeLoan, LoanType, PayPeriod, PayrollRun,
    SalaryAdvance,
)
from ..base.recovery import AGEING_BUCKETS, AGEING_OVERFLOW
from ..base.views import (
    ADVANCE_REPORT_FEATURE, LOAN_REPORT_FEATURE, PAYROLL_REPORT_FEATURE,
)
from .registry import catalogue

logger = logging.getLogger(__name__)

#: How far ahead the forward-recovery schedule may look. Beyond a year the
#: projection says more about the pay-period calendar than about the loan book.
PERIODS_AHEAD_CHOICES = (3, 6, 12)


def _choices(source):
    return [{'id': value, 'name': label} for value, label in source]


class PayrollReportCatalogueViewSet(viewsets.ViewSet):
    """Shared implementation; the two modules subclass to bind their feature name."""

    module = 'loan'

    def _catalogue(self, request):
        try:
            groups = catalogue(self.module)
            return Response({
                'groups': groups,
                'report_count': sum(len(group['reports']) for group in groups),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build %s report catalogue: %s', self.module, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _utils(self, request):
        try:
            companies, _ = PrivateUserData._get_user_company_and_location(request)
            payload = {
                'companies': [{'id': c.id, 'name': c.name} for c in companies],
                'loan_statuses': _choices(EmployeeLoan.STATUS_CHOICES),
                'advance_statuses': _choices(SalaryAdvance.STATUS_CHOICES),
                'ageing_buckets': [{'id': label, 'name': label}
                                   for _, label in AGEING_BUCKETS]
                                  + [{'id': AGEING_OVERFLOW, 'name': AGEING_OVERFLOW}],
                'periods_ahead': [{'id': str(n), 'name': f'Next {n} periods'}
                                  for n in PERIODS_AHEAD_CHOICES],
                'purposes': _choices(getattr(EmployeeLoan, 'PURPOSE_CHOICES', [])),
                'payment_statuses': [{'id': 'PAID', 'name': 'Paid'},
                                     {'id': 'UNPAID', 'name': 'Unpaid'}],
                'advice_statuses': _choices(BankAdvice.STATUS_CHOICES),
                'emergency_statuses': _choices(EmergencyAdvancePayout.STATUS_CHOICES),
                'emergency_routes': _choices(EmergencyAdvancePayout.ROUTE_CHOICES),
                'emergency_date_bases': [{'id': 'created', 'name': 'When recorded'},
                                         {'id': 'resolved', 'name': 'When resolved'},
                                         {'id': 'route_started', 'name': 'When payment started'}],
                'departments': [], 'designations': [], 'loan_types': [],
                'pay_periods': [], 'employees': [], 'loans': [], 'advances': [],
                'payroll_runs': [],
            }

            company_id = request.query_params.get('company_id')
            if company_id:
                PrivateUserData.can_action(
                    request, company_id,
                    message='You do not have permission to report on this company.')
                payload.update(self._company_options(company_id))
            return Response(payload, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _company_options(self, company_id):
        """Per-company dropdown sources. The hub's selects are searchable, so
        whole active lists are fine to send."""
        employees = (EmployeeBasicInformation.objects
                     .filter(employee_company_id=company_id)
                     .order_by('employee_id'))
        options = {
            # ``employee_department`` points at CompanyDepartment, so the filter
            # options must be those — DepartmentType is a classification the
            # department carries, not the thing an employee is assigned to.
            'departments': [{'id': d.id, 'name': d.name}
                            for d in CompanyDepartment.objects
                            .filter(company_id=company_id).order_by('name')],
            'designations': [{'id': d.id, 'name': d.title}
                             for d in Designation.objects
                             .filter(company_id=company_id).order_by('title')],
            'loan_types': [{'id': t.id, 'name': f'{t.loan_name} ({t.loan_code})'}
                           for t in LoanType.objects
                           .filter(company_id=company_id, is_active=True)
                           .order_by('loan_name')],
            'pay_periods': [{'id': p.id, 'name': p.period_name}
                            for p in PayPeriod.objects
                            .filter(company_id=company_id).order_by('-start_date')],
            # EmployeeBasicInformation's primary key *is* ``employee_id`` (a
            # CharField), so there is no separate numeric id to send.
            'employees': [{'id': e.pk,
                           'code': e.employee_id,
                           'name': f'{e.employee_full_name()} ({e.employee_id})'}
                          for e in employees],
        }
        if self.module == 'payroll':
            # Newest first, and labelled with the period, because the same run name is
            # reused month after month — "Regular Payroll" alone identifies nothing.
            options['payroll_runs'] = [
                {'id': run.id,
                 'name': (f'{run.run_name} — {run.pay_period.period_name} '
                          f'({run.status})')}
                for run in PayrollRun.objects
                .filter(company_id=company_id)
                .select_related('pay_period').order_by('-created_at')[:500]
            ]
        elif self.module == 'loan':
            options['loans'] = [
                {'id': loan.id,
                 'name': (f'{loan.employee.employee_full_name()} '
                          f'({loan.employee.employee_id}) — {loan.loan_type.loan_name} '
                          f'— {loan.loan_amount}')}
                for loan in EmployeeLoan.objects
                .filter(employee__employee_company_id=company_id)
                .select_related('employee', 'loan_type').order_by('-loan_date')[:500]
            ]
        else:
            options['advances'] = [
                {'id': advance.id,
                 'name': (f'{advance.employee.employee_full_name()} '
                          f'({advance.employee.employee_id}) — {advance.advance_amount} '
                          f'— {advance.advance_date}')}
                for advance in SalaryAdvance.objects
                .filter(employee__employee_company_id=company_id)
                .select_related('employee').order_by('-advance_date')[:500]
            ]
        return options


class LoanReportCatalogueViewSet(PayrollReportCatalogueViewSet):
    module = 'loan'

    @require_permission([LOAN_REPORT_FEATURE], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([LOAN_REPORT_FEATURE], ['view'])
    def utils(self, request):
        return self._utils(request)


class AdvanceReportCatalogueViewSet(PayrollReportCatalogueViewSet):
    module = 'advance'

    # The Emergency Payouts page shows one report from this catalogue (the emergency register)
    # behind its own permission; the catalogue is only metadata and filter options, and each
    # report still checks its own grant.
    @require_permission([ADVANCE_REPORT_FEATURE, 'emergency-advance-payout'], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([ADVANCE_REPORT_FEATURE, 'emergency-advance-payout'], ['view'])
    def utils(self, request):
        return self._utils(request)


class PayrollReportCatalogueHubViewSet(PayrollReportCatalogueViewSet):
    """The payroll hub's own catalogue and filter options.

    Named ...HubViewSet because the shared base above already carries the name
    ``PayrollReportCatalogueViewSet`` — it is "payroll" in the sense of the whole
    service_payroll app, not of the payroll module specifically.
    """

    module = 'payroll'

    @require_permission([PAYROLL_REPORT_FEATURE], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([PAYROLL_REPORT_FEATURE], ['view'])
    def utils(self, request):
        return self._utils(request)
