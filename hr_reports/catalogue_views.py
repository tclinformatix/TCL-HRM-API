"""
The two hub metadata endpoints, shared by the four workforce modules.

    GET reports/catalogue/list/    the catalogue (groups -> reports -> filters)
    GET reports/catalogue/utils/   filter option sources for a company

A module subclasses ``WorkforceCatalogueViewSet``, binds its registry and its
feature name, and adds its own option sources by overriding
``module_options``. The hub renders itself from these two, so a report added to
a registry appears in the UI without a frontend change.

``@require_permission`` names its feature at class-body evaluation time, so the
two actions cannot be inherited generically -- each module declares them,
exactly as the payroll hubs do.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from business_company.models import CompanyDepartment, CompanyLocation, Designation
from dashboard.core.errors import AnalyticsError
from employee.models import EmployeeBasicInformation
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from .context import EMPLOYMENT_STATUSES

logger = logging.getLogger(__name__)

#: How many years back the year selector offers. Leave balances are kept per
#: year and carried forward, so anything older is a historical curiosity rather
#: than something HR reports on.
YEAR_SPAN = 5


class WorkforceCatalogueViewSet(viewsets.ViewSet):
    """Shared implementation; a module subclasses to bind its feature name."""

    #: ``(reports, filter_definitions)`` from the module's registry.
    catalogue_builder = None

    def _catalogue(self, request):
        try:
            groups = self.catalogue_builder()
            return Response({
                'groups': groups,
                'report_count': sum(len(group['reports']) for group in groups),
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Failed to build report catalogue: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _utils(self, request):
        try:
            companies, _ = PrivateUserData._get_user_company_and_location(request)
            payload = {
                'companies': [{'id': c.id, 'name': c.name} for c in companies],
                'employee_statuses': [{'id': value, 'name': value}
                                      for value in EMPLOYMENT_STATUSES],
                'departments': [], 'designations': [], 'locations': [],
                'employees': [], 'years': [],
            }

            company_id = request.query_params.get('company_id')
            if company_id:
                # The hub sends the company as a plain query parameter, so it is
                # checked here before a single option list is built. Without this
                # the dropdowns alone would enumerate another company's
                # departments, designations and staff list.
                PrivateUserData.can_action(
                    request, company_id,
                    message='You do not have permission to report on this company.')
                payload.update(self._company_options(request, company_id))
            return Response(payload, status=STATUS.HTTP_200_OK)
        except AnalyticsError as e:
            return Response(e.as_payload(), status=e.status_code)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Failed to build report filter options: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------

    def _company_options(self, request, company_id):
        from django.utils import timezone

        this_year = timezone.now().year
        employees = (EmployeeBasicInformation.objects
                     .filter(employee_company_id=company_id)
                     .order_by('employee_id'))
        options = {
            # ``employee_department`` points at CompanyDepartment, so the filter
            # options must be those -- DepartmentType is a classification the
            # department carries, not the thing an employee is assigned to.
            'departments': [{'id': d.id, 'name': d.name}
                            for d in CompanyDepartment.objects
                            .filter(company_id=company_id).order_by('name')],
            'designations': [{'id': d.id, 'name': d.title}
                             for d in Designation.objects
                             .filter(company_id=company_id).order_by('title')],
            'locations': [{'id': location.id, 'name': location.name}
                          for location in CompanyLocation.objects
                          .filter(company_id=company_id).order_by('name')],
            # EmployeeBasicInformation's primary key *is* ``employee_id`` (a
            # CharField), so there is no separate numeric id to send.
            'employees': [{'id': e.pk, 'code': e.employee_id,
                           'name': f'{e.employee_full_name()} ({e.employee_id})'}
                          for e in employees],
            'years': [{'id': str(year), 'name': str(year)}
                      for year in range(this_year, this_year - YEAR_SPAN, -1)],
        }
        options.update(self.module_options(request, company_id) or {})
        return options

    def module_options(self, request, company_id):
        """Option sources only this module needs. Overridden where there are any."""
        return {}
