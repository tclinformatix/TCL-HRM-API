"""
Shared fixtures for the mess fooding API tests.

One pay period at Alpha, a mess at Alpha HQ and another at Alpha Annex, and a mess at Beta HQ.
Alice belongs to Alpha/HQ only, so anything she can reach at the Annex or at Beta is a scope
leak. ``root`` is a superuser and is used wherever scope is not the point of the test.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from service_payroll.models import PayPeriod
from mess_fooding.models import (
    MessFooding, MessFoodingCredited, MessFoodingDebited, MessFoodingHeader,
)

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

BASE = '/api/mess-fooding'
CONFIG = f'{BASE}/mess-fooding/'
HEADERS = f'{BASE}/mess-fooding-header/'
CREDITED = f'{BASE}/mess-fooding-credited/'
DEBITED = f'{BASE}/mess-fooding-debited/'
UTIL = f'{BASE}/mess-fooding-util/'

NOTIFICATIONS = 'mess_fooding.util.mess_fooding_header_util.notification_service'

ALL_ACTIONS = ('view', 'create', 'update', 'delete', 'submit', 'finalize', 'bulk_upload', 'export')
FEATURES = (
    'mess-fooding-config', 'mess-fooding-management',
    'mess-fooding-disbursement', 'mess-fooding-collection',
)


class MessFoodingTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.period = self.pay_period(self.alpha, 'July 2026', dt.date(2026, 7, 1), dt.date(2026, 7, 31))
        self.beta_period = self.pay_period(self.beta, 'July 2026', dt.date(2026, 7, 1), dt.date(2026, 7, 31))

        self.mess_hq = MessFooding.objects.create(company=self.alpha, location=self.alpha_hq)
        self.mess_annex = MessFooding.objects.create(company=self.alpha, location=self.alpha_annex)
        self.mess_beta = MessFooding.objects.create(company=self.beta, location=self.beta_hq)

        self.header = MessFoodingHeader.objects.create(mess_fooding=self.mess_hq, pay_period=self.period)
        self.annex_header = MessFoodingHeader.objects.create(mess_fooding=self.mess_annex, pay_period=self.period)
        self.beta_header = MessFoodingHeader.objects.create(mess_fooding=self.mess_beta, pay_period=self.beta_period)

        self.cook = self.employee(self.alpha, self.alpha_hq)
        self.clerk = self.employee(self.alpha, self.alpha_hq)
        self.outsider = self.employee(self.beta, self.beta_hq)

        self.root = self.user('root', superuser=True)
        self.grant(self.alice, *[(feature, action) for feature in FEATURES for action in ALL_ACTIONS])

        notifications = mock.patch(NOTIFICATIONS)
        self.notifications = notifications.start()
        self.addCleanup(notifications.stop)

    # ------------------------------------------------------------------ fixtures

    def pay_period(self, company, name, start, end, status='OPEN'):
        return PayPeriod.objects.create(
            company=company, period_name=name, start_date=start, end_date=end,
            payment_date=end + dt.timedelta(days=5), status=status,
        )

    def credit(self, header, amount, day=1):
        return MessFoodingCredited.objects.create(
            mess_fooding_header=header, date=header.pay_period.start_date.replace(day=day),
            amount=Decimal(amount),
        )

    def debit(self, header, employee, amount, day=1):
        return MessFoodingDebited.objects.create(
            mess_fooding_header=header, employee=employee,
            date=header.pay_period.start_date.replace(day=day), amount=Decimal(amount),
        )

    def set_status(self, header, status):
        header.status = status
        header.save(update_fields=['status'])

    def day(self, day):
        return self.period.start_date.replace(day=day).isoformat()

    # ------------------------------------------------------------------ assertions

    def assertRejected(self, response, fragment):
        """
        The request was refused, and said why.

        Deliberately loose on the status code: whether a validation error comes back as a
        400 or a 500 is pinned once, in ``ValidationStatusCodeTest``, rather than in every
        business-rule test, so one root cause does not fail the whole suite.
        """
        self.assertGreaterEqual(response.status_code, 400, getattr(response, 'data', response))
        self.assertIn(fragment, str(response.data.get('error', response.data)))
