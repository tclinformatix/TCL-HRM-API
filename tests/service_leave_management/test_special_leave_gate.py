"""
Special leave is the last resort: it is refused while regular leave is available in
any balance year the request charges, not just the year it starts in. A year with no
balance rows yet is a full entitlement, not an empty one.
"""
import datetime as dt
from unittest import mock

from django.utils import timezone

from business_company.models import Holiday
from manage_permissions.models import UserRole
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance, LeaveRequest
from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils

from .test_leave_request_flow import HR, SELF, LeaveFlowTestBase

YEAR = 2026
DEC_25, DEC_31 = dt.date(YEAR, 12, 25), dt.date(YEAR, 12, 31)
JAN_3, JAN_10 = dt.date(YEAR + 1, 1, 3), dt.date(YEAR + 1, 1, 10)


class SpecialLeaveGateTest(LeaveFlowTestBase):

    def setUp(self):
        # Fixed "today", so the dates below stay in the future whenever this runs.
        # setUp's own window then falls in January, using up casual leave for YEAR.
        patcher = mock.patch(
            'django.utils.timezone.now',
            return_value=timezone.make_aware(dt.datetime(YEAR, 12, 20, 12, 0)),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        # Grants start at the real clock, which may be after the fixed one.
        UserRole.objects.update(effective_from=timezone.now() - dt.timedelta(days=1))
        self._retire_permission_cache()
        self.special = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Special Leave', leave_days_per_year=20, is_special_leave=True,
        )
        self.layer(self.special, 1, self.first_approver)
        self.assertEqual(self.balance(year=YEAR).get_available_balance(), 0)
        self.assertFalse(EmployeeLeaveBalance.objects.filter(year=YEAR + 1).exists())

    def payload(self, start, end, policy=None):
        return {
            'leave_policy': (policy or self.special).pk, 'leave_reason': 'Family',
            'leave_start_date': start.isoformat(), 'leave_end_date': end.isoformat(),
        }

    def submit(self, start, end, policy=None):
        return self.api(self.subject_user).post(
            f'{SELF}create/', self.payload(start, end, policy), format='json')

    def edit(self, pk, start, end, policy=None):
        return self.api(self.subject_user).patch(
            f'{SELF}{pk}/update/', self.payload(start, end, policy), format='json')

    def preview(self, start, end):
        return ServiceLeaveManagementUtils.build_leave_request_preview(self.subject, self.special, start, end)

    def assertRefused(self, response, text='other leave is available'):
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn(text, str(response.data))

    def test_refused_when_next_year_still_has_regular_leave(self):
        self.assertRefused(self.submit(DEC_25, JAN_10), f'available in {YEAR + 1}')
        self.assertFalse(LeaveRequest.objects.exists())

    def test_the_hr_form_applies_the_same_rule(self):
        payload = {**self.payload(DEC_25, JAN_10), 'employee': self.subject.pk}
        response = self.api(self.hr_user).post(f'{HR}create/', payload, format='json')
        self.assertRefused(response, f'available in {YEAR + 1}')

    def test_accepted_inside_the_year_that_is_used_up(self):
        response = self.submit(DEC_25, DEC_31)
        self.assertEqual(response.status_code, 200, response.data)

    def test_a_january_leave_is_refused_before_next_years_balances_exist(self):
        self.assertRefused(self.submit(JAN_3, JAN_10))

    def test_accepted_when_both_years_are_used_up(self):
        self.seed_balance(used=10, year=YEAR + 1)
        response = self.submit(DEC_25, JAN_10)
        self.assertEqual(response.status_code, 200, response.data)

    def test_a_year_charged_only_holidays_does_not_count(self):
        Holiday.objects.create(
            company=self.alpha, name='New Year', date=dt.date(YEAR + 1, 1, 1), end_date=JAN_10)
        response = self.submit(DEC_25, JAN_10)
        self.assertEqual(response.status_code, 200, response.data)

    def test_moving_a_special_leave_into_january_is_refused(self):
        pk = self.submit(DEC_25, DEC_31).data['id']

        self.assertRefused(self.edit(pk, DEC_25, JAN_10), f'available in {YEAR + 1}')
        self.assertEqual(LeaveRequest.objects.get(pk=pk).leave_end_date, DEC_31)

    def test_hr_moving_a_special_leave_into_january_is_refused(self):
        pk = self.submit(DEC_25, DEC_31).data['id']
        payload = {**self.payload(DEC_25, JAN_10), 'employee': self.subject.pk}
        response = self.api(self.first_user).patch(f'{HR}{pk}/update/', payload, format='json')
        self.assertRefused(response, f'available in {YEAR + 1}')

    def test_an_edit_that_keeps_policy_and_dates_is_not_rechecked(self):
        pk = self.submit(DEC_25, DEC_31).data['id']
        EmployeeLeaveBalance.objects.filter(leave_policy=self.casual, year=YEAR).update(total_used_days=0)

        preview = ServiceLeaveManagementUtils.build_leave_request_preview(
            self.subject, self.special, DEC_25, DEC_31, exclude_pk=pk)
        self.assertTrue(preview['can_submit'], preview['blocking_reason'])
        response = self.edit(pk, DEC_25, DEC_31)
        self.assertEqual(response.status_code, 200, response.data)

    def test_preview_agrees_with_submit_and_writes_nothing(self):
        rows = EmployeeLeaveBalance.objects.count()

        refused = self.preview(DEC_25, JAN_10)
        self.assertFalse(refused['can_submit'])
        self.assertIn(f'available in {YEAR + 1}', refused['blocking_reason'])
        self.assertTrue(self.preview(DEC_25, DEC_31)['can_submit'])
        self.assertEqual(EmployeeLeaveBalance.objects.count(), rows)

    def test_the_picker_offers_regular_leave_for_a_year_without_rows(self):
        def offered(year):
            return [p['leave_type'] for p in
                    ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(self.subject, year)]

        self.assertEqual(offered(YEAR), ['Special Leave'])
        self.assertEqual(offered(YEAR + 1), ['Casual Leave'])
