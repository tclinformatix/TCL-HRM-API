"""
Employee list search behaviour.

Covers the two things the search has to get right at once: finding the person
when the operator mistypes the name, and not letting that tolerance widen the
result set past what the caller is allowed to see.
"""
from datetime import date

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.request import Request
from rest_framework.test import APITestCase, APIRequestFactory

from business_company.models import (
    Company, CompanyDepartment, CompanyLocation, Designation,
)
from employee.models import EmployeeBasicInformation, EmployeeContactInformation
from employee.utils.utils_employee.employee_utils import EmployeeUtils

User = get_user_model()

LIST_URL = '/api/employee/employee/fetch-employees/'


class EmployeeListSearchTests(APITestCase):
    """Search is exercised through the real endpoint as a superuser."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='searchtester', password='testpass123', email='search@example.com',
        )
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Search Co', short_name='SC', company_type='LLC',
            email='search@co.com', status='ACTIVE',
        )
        self.dhaka = CompanyLocation.objects.create(
            company=self.company, name='Dhaka Office', location_type='HQ',
            location_id_prefix=100, address_line1='1 Test Rd', city='Dhaka', country='BD',
        )
        self.chattogram = CompanyLocation.objects.create(
            company=self.company, name='Chattogram Office', location_type='BR',
            location_id_prefix=200, address_line1='2 Test Rd', city='Chattogram', country='BD',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, location=self.dhaka, name='Engineering',
        )
        self.designation = Designation.objects.create(
            company=self.company, title='Software Engineer',
            designation_weight=100, is_management=False, is_executive=False,
        )

        self.bayezid = self._employee('SC001', 'Md.', 'Mehedi', 'Bayezid', self.dhaka)
        self.uzzal = self._employee('SC002', 'Md.', None, 'Uzzal', self.dhaka)
        self.rahman = self._employee('SC003', 'Mizanur', None, 'Rahman', self.chattogram)
        self.unrelated = self._employee('SC004', 'Tanvir', None, 'Ahmed', self.chattogram)
        self.tutan = self._employee('SC006', 'Tutan', 'Kumar', 'Roy', self.dhaka)

    def _employee(self, employee_id, first, middle, last, location, status_value='Active'):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name=first,
            employee_middle_name=middle,
            employee_last_name=last,
            employee_company=self.company,
            employee_working_location=location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status=status_value,
            employee_joining_date=date(2022, 1, 15),
        )

    def _search(self, term=None, **extra):
        params = {'company_id': self.company.id, 'page_size': 50, **extra}
        if term is not None:
            params['search'] = term
        response = self.client.get(LIST_URL, params)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return [row['employee_id'] for row in response.data['results']]

    # ── phonetic matching ────────────────────────────────────────────────────
    # Transliterated Bengali names are spelled many ways. Trigram similarity
    # cannot see these as the same word — "toton" and "Tutan" share no trigram
    # at all and score 0.167 — so matching goes through soundex codes.

    def test_sound_alike_spelling_finds_the_employee(self):
        self.assertIn('SC006', self._search('toton'))

    def test_sound_alike_first_name_with_correct_second_name(self):
        """The reported failure: wrong first word, space, right second word."""
        self.assertIn('SC006', self._search('toton roy'))

    def test_sound_alike_first_name_with_correct_middle_name(self):
        self.assertIn('SC006', self._search('toton kumar'))

    def test_every_token_sound_alike(self):
        self.assertIn('SC006', self._search('toton ray'))

    def test_sound_alike_tokens_in_any_order(self):
        self.assertIn('SC006', self._search('roy toton'))

    def test_sound_alike_does_not_drag_in_everyone(self):
        """
        Phonetic buckets must stay tight: soundex codes are only built from
        words of 3+ characters, otherwise the honorific "Md" shares a bucket
        with the whole mehedi family and swamps the results.
        """
        results = self._search('toton')
        self.assertNotIn('SC004', results)
        self.assertNotIn('SC003', results)

    def test_honorific_does_not_match_every_md_employee(self):
        """'mehdi' and 'Md' share the soundex code M300 if short words count."""
        results = self._search('mehdi')
        self.assertIn('SC001', results)      # Md. Mehedi Bayezid — a real hit
        self.assertNotIn('SC002', results)   # Md. Uzzal — matched only on "Md."

    def test_wrong_first_letter_falls_back_to_trigram(self):
        """
        soundex keys on the first letter, so it cannot repair one. The trigram
        fallback covers it, and only runs when nothing else matched.
        """
        self.assertIn('SC003', self._search('bizanur'))

    # ── typo tolerance ───────────────────────────────────────────────────────

    def test_misspelled_name_still_finds_the_employee(self):
        """The whole point: 'bayzid' is not a substring of 'Bayezid'."""
        self.assertIn('SC001', self._search('bayzid'))

    def test_misspelled_name_across_two_tokens(self):
        """Both tokens are mistyped, and both must still resolve."""
        self.assertIn('SC001', self._search('mehdi bayzid'))

    def test_typo_tolerance_does_not_match_unrelated_names(self):
        self.assertNotIn('SC004', self._search('bayzid'))

    def test_name_is_matched_as_a_whole_not_per_column(self):
        """First and last name live in different columns."""
        self.assertIn('SC001', self._search('Mehedi Bayezid'))

    # ── ranking ──────────────────────────────────────────────────────────────

    def test_literal_match_outranks_typo_match(self):
        """
        'Uzzal' matches SC002 literally; it is also close enough to trigram-match
        other rows. The literal hit has to come first.
        """
        self.assertEqual(self._search('Uzzal')[0], 'SC002')

    def test_exact_employee_id_ranks_first(self):
        self.assertEqual(self._search('SC003')[0], 'SC003')

    # ── token semantics ──────────────────────────────────────────────────────

    def test_every_token_must_match(self):
        """
        'Rahman' matches SC003, but SC003 is not in Dhaka, so adding the
        location token has to exclude it rather than OR it back in.
        """
        self.assertNotIn('SC003', self._search('Rahman Dhaka'))

    def test_tokens_may_match_across_different_fields(self):
        """Name in one field, working location in another."""
        self.assertIn('SC003', self._search('Rahman Chattogram'))

    def test_search_combines_with_column_filters(self):
        self._employee('SC005', 'Mehedi', None, 'Bayezid', self.dhaka, status_value='Resigned')
        results = self._search('bayezid', status='Active')
        self.assertIn('SC001', results)
        self.assertNotIn('SC005', results)

    # ── other searchable fields ──────────────────────────────────────────────

    def test_contact_number_is_searchable(self):
        EmployeeContactInformation.objects.create(
            employee_id=self.uzzal,
            employee_personal_contact_no='01712345678',
            employee_personal_email='uzzal@example.com',
            employee_present_address='Dhaka',
            employee_permanent_address='Dhaka',
        )
        self.assertEqual(self._search('01712345678'), ['SC002'])

    # ── no-op / degenerate queries ───────────────────────────────────────────

    def test_blank_search_returns_the_unfiltered_list(self):
        self.assertEqual(len(self._search('   ')), 5)

    def test_absent_search_returns_the_unfiltered_list(self):
        self.assertEqual(len(self._search(None)), 5)

    def test_search_with_no_match_returns_nothing(self):
        self.assertEqual(self._search('zzzzzzzzzz'), [])

    def test_like_wildcards_are_treated_literally(self):
        """'%' must not behave as 'match everything'."""
        self.assertEqual(self._search('%'), [])


class EmployeeListSearchScopeTests(APITestCase):
    """
    Regression guard: fuzzy matching must never reach outside the caller's
    permitted locations.

    The earlier implementation ran fuzzy matching only when the literal search
    found nothing, and rebuilt the queryset from scratch to do it — dropping
    the `employee_working_location__in=self.locations` restriction. A mistyped
    name was therefore enough to list employees from every location in the
    company.
    """

    def setUp(self):
        self.factory = APIRequestFactory()

        self.company = Company.objects.create(
            name='Scope Co', short_name='SCO', company_type='LLC',
            email='scope@co.com', status='ACTIVE',
        )
        self.visible = CompanyLocation.objects.create(
            company=self.company, name='Visible Office', location_type='HQ',
            location_id_prefix=100, address_line1='1 Rd', city='Dhaka', country='BD',
        )
        self.hidden = CompanyLocation.objects.create(
            company=self.company, name='Hidden Office', location_type='BR',
            location_id_prefix=200, address_line1='2 Rd', city='Sylhet', country='BD',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, location=self.visible, name='Ops',
        )
        self.designation = Designation.objects.create(
            company=self.company, title='Officer',
            designation_weight=50, is_management=False, is_executive=False,
        )

        # Same name in both locations, so only the scope decides what comes back.
        self.insider = self._employee('SCO001', 'Bayezid', self.visible)
        self.outsider = self._employee('SCO002', 'Bayezid', self.hidden)

        # A user whose profile sits in the visible location only.
        self.user = User.objects.create_user(
            username='scoped', password='testpass123', email='scoped@example.com',
        )
        self.user.employee_profile = self.insider
        self.user.save()

    def _employee(self, employee_id, last_name, location):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name='Md.',
            employee_last_name=last_name,
            employee_company=self.company,
            employee_working_location=location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status='Active',
            employee_joining_date=date(2022, 1, 15),
        )

    def _search(self, term):
        """
        Call the utility directly: the endpoint's permission decorator is a
        separate concern, and the scoping bug lived in this layer.
        """
        request = self.factory.get(
            '/fetch-employees',
            {'company_id': self.company.id, 'search': term, 'page_size': 50},
        )
        request.user = self.user
        drf_request = Request(request)
        drf_request.user = self.user
        return [row['employee_id'] for row in EmployeeUtils(drf_request).fetch_all()['results']]

    def test_scope_holds_for_a_literal_match(self):
        results = self._search('Bayezid')
        self.assertIn('SCO001', results)
        self.assertNotIn('SCO002', results)

    def test_scope_holds_for_a_typo_match(self):
        """The path that used to leak."""
        results = self._search('bayzid')
        self.assertIn('SCO001', results)
        self.assertNotIn('SCO002', results)
