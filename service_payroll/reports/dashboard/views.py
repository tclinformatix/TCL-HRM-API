"""
The single dashboard endpoint per module.

    GET loan/dashboard/company-summary/?company_id=
    GET salary-advances/dashboard/company-summary/?company_id=

Gated on the module's own management feature: the dashboard sits on the
management list page and shows a summary of records the user can already open,
so a separate permission could only ever blank the page for somebody looking
straight at the data it summarises.
"""

import logging

from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from business_company.models import Company
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from ...models import PayPeriod
from ..base.flavour import ADVANCE, LOAN
from .pay_period import PayPeriodDashboard
from .utils import ModuleDashboard

logger = logging.getLogger(__name__)


class BaseDashboardViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    flavour = None

    def _summary(self, request):
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("'company_id' is required.")
            PrivateUserData.can_action(request, company_id)
            company = Company.objects.filter(pk=company_id).first()
            if company is None:
                raise ValidationError(f"Company '{company_id}' does not exist.")
            return Response(ModuleDashboard(self.flavour, company).build(),
                            status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error building %s dashboard: %s',
                         self.flavour.key, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class LoanDashboardViewSet(BaseDashboardViewSet):
    flavour = LOAN

    @require_permission(['loan-management'], ['view'])
    def company_summary(self, request):
        return self._summary(request)


class AdvanceDashboardViewSet(BaseDashboardViewSet):
    flavour = ADVANCE

    @require_permission(['salary-advance-management'], ['view'])
    def company_summary(self, request):
        return self._summary(request)


class PayPeriodDashboardViewSet(viewsets.ViewSet):
    """
    GET pay-periods/<pk>/dashboard/

    Everything the pay-period detail page needs, in one call. Gated on pay-period viewing,
    for the same reason the module dashboards are gated on their own module: the page shows
    a summary of runs the user can already open.
    """

    permission_classes = [IsAuthenticated]

    # 'pay-period', matching every action on PayPeriodViewSet. The registered feature name
    # has no '-management' suffix, unlike the loan and advance ones.
    @require_permission(['pay-period'], ['view'])
    def dashboard(self, request, pk=None):
        try:
            pay_period = (PayPeriod.objects
                          .select_related('company')
                          .filter(pk=pk)
                          .first())
            if pay_period is None:
                return Response({'error': f"Pay period '{pk}' does not exist."},
                                status=STATUS.HTTP_404_NOT_FOUND)
            PrivateUserData.can_action(request, pay_period.company_id)
            return Response(PayPeriodDashboard(pay_period).build(),
                            status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error building pay period dashboard for %s: %s',
                         pk, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
