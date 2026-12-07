"""Cross-year leave: how a request spanning a year boundary is split and validated.

Balances are per year, so a December-to-January leave charges each year only for
the days that fall in it, and each year has to cover its own days on its own.
These cover evaluate_year_balances(), which backs both clean() and the request
preview the UI draws.
"""
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase

from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    EmployeeLeaveBalance,
    LeaveRequest,
)


class CrossYearLeaveTestCase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name='Cross Year Co', short_name='CYC', company_type='LLC',
            email='cy@company.com', status='ACTIVE',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Engineering',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ',
            location_id_prefix=100, address_line1='1 Test St',
            city='Dhaka', country='BD',
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='CY001', employee_first_name='Cross',
            employee_last_name='Year', employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=900),
        )
        # include_holidays=True charges every calendar day, keeping these tests
        # about the year split rather than about the holiday calendar.
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Annual Leave',
            leave_days_per_year=20, max_carry_forward_percentage=50,
            is_paid=True, include_holidays=True,
        )
        # save() builds approval records and refuses a policy with no signatory,
        # so the tests that persist a request need one configured.
        self.approver = EmployeeBasicInformation.objects.create(
            employee_id='CY002', employee_first_name='App',
            employee_last_name='Rover', employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=1200),
        )
        layer = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=self.policy,
            signatory_layer=1,
            signatory_department=self.department,
            signatory_location=self.location,
        )
        layer.signatories.add(self.approver)

    def _balance(self, year, used=0, carry=0):
        balance, _ = EmployeeLeaveBalance.objects.update_or_create(
            employee=self.employee, leave_policy=self.policy, year=year,
            defaults={'total_used_days': used, 'carry_forward_balance': carry},
        )
        return balance

    def _request(self, start, end, status='Pending'):
        return LeaveRequest(
            employee=self.employee, leave_policy=self.policy,
            leave_start_date=start, leave_end_date=end,
            leave_days=0, status=status,
        )

    # ---- day splitting -------------------------------------------------

    def test_days_are_split_across_the_year_boundary(self):
        """Dec 26 -> Jan 10 charges 6 days to the old year and 10 to the new."""
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))
        self.assertEqual(
            request.get_days_breakdown_for_year_interval(), {2025: 6, 2026: 10},
        )

    def test_single_year_request_reports_one_year(self):
        request = self._request(date(2026, 3, 2), date(2026, 3, 6))
        self.assertEqual(request.get_days_breakdown_for_year_interval(), {2026: 5})

    # ---- evaluation ----------------------------------------------------

    def test_each_year_is_evaluated_against_its_own_balance(self):
        self._balance(2025, used=14)   # 20 - 14 = 6 available
        self._balance(2026, used=0)    # 20 available
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))

        rows = {row['year']: row for row in request.evaluate_year_balances()}

        self.assertEqual(rows[2025]['days_in_year'], 6)
        self.assertEqual(rows[2025]['current_leave_balance'], 6)
        self.assertTrue(rows[2025]['fits'])
        self.assertEqual(rows[2026]['days_in_year'], 10)
        self.assertTrue(rows[2026]['fits'])

    def test_a_year_that_cannot_cover_its_own_days_does_not_fit(self):
        """The far year being flush does not rescue the near year."""
        self._balance(2025, used=17)   # only 3 left, needs 6
        self._balance(2026, used=0)    # plenty
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))

        rows = {row['year']: row for row in request.evaluate_year_balances()}

        self.assertFalse(rows[2025]['fits'])
        self.assertEqual(rows[2025]['reason'], 'balance')
        self.assertEqual(rows[2025]['shortfall'], 3)
        self.assertTrue(rows[2026]['fits'])

    def test_carry_forward_counts_toward_the_year_it_applies_to(self):
        self._balance(2025, used=17, carry=5)  # 20 + 5 - 17 = 8 available
        self._balance(2026, used=0)
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))

        rows = {row['year']: row for row in request.evaluate_year_balances()}

        self.assertEqual(rows[2025]['carry_forward_balance'], 5)
        self.assertEqual(rows[2025]['current_leave_balance'], 8)
        self.assertTrue(rows[2025]['fits'])

    def test_pending_days_are_reserved_per_year(self):
        self._balance(2025, used=10)   # 10 available
        self._balance(2026, used=0)
        # An existing pending request eats 6 of 2025's 10.
        existing = self._request(date(2025, 12, 1), date(2025, 12, 6))
        existing.save()

        request = self._request(date(2025, 12, 26), date(2026, 1, 10))
        rows = {row['year']: row for row in request.evaluate_year_balances()}

        self.assertEqual(rows[2025]['pending_leave_days'], 6)
        self.assertEqual(rows[2025]['usable_leave_days'], 4)
        self.assertFalse(rows[2025]['fits'])       # needs 6, only 4 usable
        self.assertEqual(rows[2025]['reason'], 'pending')
        self.assertEqual(rows[2026]['pending_leave_days'], 0)

    def test_exclude_pk_drops_the_requests_own_pending_days(self):
        """Editing a request must not count its own days against itself."""
        self._balance(2025, used=10)
        self._balance(2026, used=0)
        saved = self._request(date(2025, 12, 26), date(2026, 1, 10))
        saved.save()

        without = {r['year']: r for r in saved.evaluate_year_balances()}
        with_exclude = {
            r['year']: r
            for r in saved.evaluate_year_balances(exclude_pk=saved.pk)
        }

        self.assertEqual(without[2025]['pending_leave_days'], 6)
        self.assertEqual(with_exclude[2025]['pending_leave_days'], 0)

    def test_evaluation_is_read_only_by_default(self):
        """A preview must not create balance rows as a side effect."""
        EmployeeLeaveBalance.objects.all().delete()
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))

        rows = request.evaluate_year_balances()

        self.assertEqual(EmployeeLeaveBalance.objects.count(), 0)
        # An untouched year reports full entitlement rather than being omitted.
        self.assertEqual(rows[0]['current_leave_balance'], 20)
        self.assertEqual(rows[0]['annual_leave_entitlement'], 20)

    # ---- clean() still enforces the same rule --------------------------

    def test_clean_names_the_year_that_fails_on_a_cross_year_request(self):
        self._balance(2025, used=17)   # 3 left, needs 6
        self._balance(2026, used=0)
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))

        with self.assertRaises(ValidationError) as ctx:
            request.clean()

        self.assertIn('2025', str(ctx.exception))

    def test_clean_message_for_a_single_year_request_omits_the_year(self):
        """Single-year wording is unchanged by the per-year refactor."""
        self._balance(2026, used=18)   # 2 left, needs 5
        request = self._request(date(2026, 3, 2), date(2026, 3, 6))

        with self.assertRaises(ValidationError) as ctx:
            request.clean()

        message = str(ctx.exception)
        self.assertIn('Insufficient leave balance.', message)
        self.assertNotIn('for 2026', message)

    def test_clean_passes_when_both_years_cover_their_own_days(self):
        self._balance(2025, used=14)
        self._balance(2026, used=0)
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))

        request.clean()  # must not raise

    def test_approval_deducts_from_each_year_separately(self):
        self._balance(2025, used=0)
        self._balance(2026, used=0)
        request = self._request(date(2025, 12, 26), date(2026, 1, 10))
        request.save()

        request.status = 'Approved'
        request.save()

        self.assertEqual(
            EmployeeLeaveBalance.objects.get(
                employee=self.employee, leave_policy=self.policy, year=2025,
            ).total_used_days, 6,
        )
        self.assertEqual(
            EmployeeLeaveBalance.objects.get(
                employee=self.employee, leave_policy=self.policy, year=2026,
            ).total_used_days, 10,
        )


class LeaveRequestPreviewTestCase(CrossYearLeaveTestCase):
    """The preview the UI draws, built from the same evaluator clean() uses."""

    def _preview(self, start, end, exclude_pk=None):
        from service_leave_management.utils.utils_service_leavel_management import (
            ServiceLeaveManagementUtils,
        )
        return ServiceLeaveManagementUtils.build_leave_request_preview(
            self.employee, self.policy, start, end, exclude_pk=exclude_pk,
        )

    def test_cross_year_preview_reports_a_row_per_year(self):
        self._balance(2025, used=14)
        self._balance(2026, used=0)

        preview = self._preview(date(2025, 12, 26), date(2026, 1, 10))

        self.assertTrue(preview['spans_multiple_years'])
        self.assertEqual(preview['leave_days'], 16)
        self.assertEqual([row['year'] for row in preview['years']], [2025, 2026])
        self.assertEqual(preview['years'][0]['days_in_year'], 6)
        self.assertEqual(preview['years'][1]['days_in_year'], 10)
        self.assertTrue(preview['can_submit'])

    def test_single_year_preview_is_not_marked_as_spanning(self):
        self._balance(2026, used=0)

        preview = self._preview(date(2026, 3, 2), date(2026, 3, 6))

        self.assertFalse(preview['spans_multiple_years'])
        self.assertEqual(len(preview['years']), 1)
        self.assertEqual(preview['leave_days'], 5)

    def test_preview_blocks_when_the_near_year_is_short(self):
        """The far year having room must not make the request submittable."""
        self._balance(2025, used=17)   # 3 left, needs 6
        self._balance(2026, used=0)

        preview = self._preview(date(2025, 12, 26), date(2026, 1, 10))

        self.assertFalse(preview['can_submit'])
        self.assertIn('2025', preview['blocking_reason'])
        self.assertFalse(preview['years'][0]['fits'])
        self.assertTrue(preview['years'][1]['fits'])

    def test_preview_blocks_when_the_far_year_is_short(self):
        """The case the old single-year UI let through to a 400 on submit."""
        self._balance(2025, used=0)
        self._balance(2026, used=18)   # 2 left, needs 10

        preview = self._preview(date(2025, 12, 26), date(2026, 1, 10))

        self.assertFalse(preview['can_submit'])
        self.assertIn('2026', preview['blocking_reason'])
        self.assertTrue(preview['years'][0]['fits'])
        self.assertFalse(preview['years'][1]['fits'])

    def test_preview_agrees_with_clean(self):
        """Whatever the preview says is submittable, clean() must accept."""
        self._balance(2025, used=14)
        self._balance(2026, used=0)
        start, end = date(2025, 12, 26), date(2026, 1, 10)

        preview = self._preview(start, end)
        self.assertTrue(preview['can_submit'])

        self._request(start, end).clean()  # must not raise

    def test_preview_refusal_agrees_with_clean(self):
        self._balance(2025, used=17)
        self._balance(2026, used=0)
        start, end = date(2025, 12, 26), date(2026, 1, 10)

        preview = self._preview(start, end)
        self.assertFalse(preview['can_submit'])

        with self.assertRaises(ValidationError) as ctx:
            self._request(start, end).clean()
        self.assertEqual(preview['blocking_reason'], ctx.exception.messages[0])

    def test_preview_writes_nothing(self):
        EmployeeLeaveBalance.objects.all().delete()

        self._preview(date(2025, 12, 26), date(2026, 1, 10))

        self.assertEqual(EmployeeLeaveBalance.objects.count(), 0)
        self.assertEqual(LeaveRequest.objects.count(), 0)

    def test_preview_flags_an_overlapping_request(self):
        self._balance(2025, used=0)
        self._balance(2026, used=0)
        existing = self._request(date(2025, 12, 20), date(2025, 12, 28))
        existing.save()

        preview = self._preview(date(2025, 12, 26), date(2026, 1, 10))

        self.assertFalse(preview['can_submit'])
        self.assertEqual(preview['overlapping_request_id'], existing.pk)
        self.assertIn('overlaps', preview['blocking_reason'])

    def test_preview_excludes_the_request_being_edited(self):
        self._balance(2025, used=0)
        self._balance(2026, used=0)
        saved = self._request(date(2025, 12, 26), date(2026, 1, 10))
        saved.save()

        # Re-previewing the same range without the exclusion trips the overlap
        # check against itself; excluding it is what an edit screen must do.
        self.assertFalse(self._preview(saved.leave_start_date, saved.leave_end_date)['can_submit'])

        preview = self._preview(
            saved.leave_start_date, saved.leave_end_date, exclude_pk=saved.pk,
        )
        self.assertTrue(preview['can_submit'])
        self.assertEqual(preview['years'][0]['pending_leave_days'], 0)

    def test_preview_rejects_an_inverted_range(self):
        # The API layer's ValidationError, so the viewset turns it into a 400.
        from rest_framework.exceptions import ValidationError as APIValidationError

        with self.assertRaises(APIValidationError):
            self._preview(date(2026, 1, 10), date(2025, 12, 26))
