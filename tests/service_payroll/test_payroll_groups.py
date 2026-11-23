"""
Payroll groups ("Operators", "Drivers") and the disbursement lists' group filter.

* CRUD under ``payroll-groups/``, scoped to a company, names unique per company.
* **One group per employee.** Adding someone who is in another group is refused with a 409
  listing the conflicts; resending with ``move_existing`` moves them.
* ``options/`` gives the payroll screens each active group's member pks (the records sheet
  filters on those in the browser).
* The disbursement To Pay / Paid lists take ``payroll_group_id`` (comma-separated, any of),
  while ``counts`` stays the whole run - and no report reads groups.
"""
from datetime import date

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import PayrollGroup, PayrollGroupMember

from .test_payroll_disbursement_search import _SearchFixture

BASE = '/api/service_payroll/payroll-groups/'


class PayrollGroupAPITests(APITestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='group-api', password='pass12345', email='group-api@test.com')
        self.client.force_authenticate(user=self.user)
        self.company = Company.objects.create(
            name='Group Co', short_name='GRC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Group Co', short_name='OGC', company_type='PRIVATE', status='ACTIVE')
        self.e1, self.e2, self.e3 = (self._employee(f'GRP{i}') for i in (1, 2, 3))
        self.outsider = self._employee('GRPX', company=self.other_company)

    def _employee(self, code, company=None):
        return EmployeeBasicInformation.objects.create(
            employee_id=code, employee_first_name=code, employee_last_name='Member',
            employee_company=company or self.company, employee_status='Active',
            employee_joining_date=date(2024, 1, 1))

    def _create(self, name='Operators', employees=(), **extra):
        return self.client.post(f'{BASE}create/', {
            'company': self.company.pk, 'name': name,
            'employee_ids': [e.pk for e in employees], **extra}, format='json')

    def _group(self, response):
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return PayrollGroup.objects.get(pk=response.data['id'])

    # ── create / read ────────────────────────────────────────────────────────
    def test_create_with_members(self):
        group = self._group(self._create(employees=[self.e1, self.e2]))

        self.assertEqual(set(group.members.values_list('employee_id', flat=True)),
                         {self.e1.pk, self.e2.pk})
        detail = self.client.get(f'{BASE}{group.pk}/').data
        self.assertEqual(detail['member_count'], 2)
        self.assertEqual([m['employee_id'] for m in detail['members']], ['GRP1', 'GRP2'])

    def test_fetch_all_is_company_scoped_and_counts_members(self):
        self._group(self._create(employees=[self.e1]))
        PayrollGroup.objects.create(company=self.other_company, name='Elsewhere')

        data = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk}).data

        self.assertEqual([(g['name'], g['member_count']) for g in data['results']], [('Operators', 1)])
        self.assertIsNone(data['results'][0]['members'])

    def test_fetch_all_needs_a_company(self):
        response = self.client.get(f'{BASE}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_search_finds_by_member_id(self):
        self._group(self._create('Operators', [self.e1]))
        self._group(self._create('Drivers', [self.e2]))

        data = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk, 'search': 'GRP2'}).data

        self.assertEqual([g['name'] for g in data['results']], ['Drivers'])

    def test_names_are_unique_per_company_ignoring_case(self):
        self._group(self._create('Operators'))
        response = self._create('operators')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Another company may reuse it.
        other = self.client.post(f'{BASE}create/', {'company': self.other_company.pk,
                                                    'name': 'Operators'}, format='json')
        self.assertEqual(other.status_code, status.HTTP_201_CREATED, other.data)

    def test_a_member_must_belong_to_the_groups_company(self):
        response = self._create(employees=[self.outsider])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(PayrollGroup.objects.filter(company=self.company).exists())

    # ── one group per employee ───────────────────────────────────────────────
    def test_adding_a_member_of_another_group_is_refused_with_the_conflicts(self):
        operators = self._group(self._create('Operators', [self.e1]))

        response = self._create('Drivers', [self.e1, self.e2])

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.data)
        self.assertEqual(response.data['code'], 'members_in_other_groups')
        self.assertEqual([(c['employee_id'], c['group']) for c in response.data['conflicts']],
                         [('GRP1', 'Operators')])
        # Nothing half-done: the new group was rolled back with the refusal.
        self.assertFalse(PayrollGroup.objects.filter(name='Drivers').exists())
        self.assertEqual(PayrollGroupMember.objects.get(employee=self.e1).group, operators)

    def test_move_existing_moves_them(self):
        operators = self._group(self._create('Operators', [self.e1, self.e3]))

        drivers = self._group(self._create('Drivers', [self.e1, self.e2], move_existing=True))

        self.assertEqual(PayrollGroupMember.objects.get(employee=self.e1).group, drivers)
        self.assertEqual(list(operators.members.values_list('employee_id', flat=True)), [self.e3.pk])

    # ── update / delete ──────────────────────────────────────────────────────
    def test_update_replaces_the_member_list(self):
        group = self._group(self._create(employees=[self.e1, self.e2]))

        response = self.client.patch(f'{BASE}{group.pk}/update/', {
            'name': 'Machine Operators', 'employee_ids': [self.e2.pk, self.e3.pk]}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        group.refresh_from_db()
        self.assertEqual(group.name, 'Machine Operators')
        self.assertEqual(set(group.members.values_list('employee_id', flat=True)),
                         {self.e2.pk, self.e3.pk})

    def test_update_without_employee_ids_keeps_members(self):
        group = self._group(self._create(employees=[self.e1]))
        self.client.patch(f'{BASE}{group.pk}/update/', {'is_active': False}, format='json')
        group.refresh_from_db()
        self.assertFalse(group.is_active)
        self.assertEqual(group.members.count(), 1)

    def test_company_cannot_change(self):
        group = self._group(self._create())
        response = self.client.patch(f'{BASE}{group.pk}/update/',
                                     {'company': self.other_company.pk}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_frees_its_members(self):
        group = self._group(self._create(employees=[self.e1]))
        response = self.client.delete(f'{BASE}{group.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(PayrollGroupMember.objects.filter(employee=self.e1).exists())
        self.assertEqual(self._create('Drivers', [self.e1]).status_code, status.HTTP_201_CREATED)

    # ── options for the payroll screens ──────────────────────────────────────
    def test_options_lists_active_groups_with_member_pks(self):
        self._group(self._create('Operators', [self.e1, self.e2]))
        inactive = self._group(self._create('Old', [self.e3]))
        inactive.is_active = False
        inactive.save()

        data = self.client.get(f'{BASE}options/', {'company_id': self.company.pk}).data

        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['name'], 'Operators')
        self.assertEqual(sorted(data[0]['employee_ids']), sorted([self.e1.pk, self.e2.pk]))


class DisbursementGroupFilterTests(_SearchFixture):
    """ADV001 (head office), ADV002 + ADV003 (site), ADV004 (head office, nothing owed)."""

    def setUp(self):
        super().setUp()
        self.operators = PayrollGroup.objects.create(company=self.company, name='Operators')
        self.drivers = PayrollGroup.objects.create(company=self.company, name='Drivers')
        PayrollGroupMember.objects.create(group=self.operators, employee=self.ho_employee)
        PayrollGroupMember.objects.create(group=self.drivers, employee=self.no_account)

    def test_one_group(self):
        data = self._records(state='all', payroll_group_id=self.operators.pk)
        self.assertEqual(self._codes(data), ['ADV001'])

    def test_several_groups_are_any_of(self):
        data = self._records(state='all', payroll_group_id=f'{self.operators.pk},{self.drivers.pk}')
        self.assertEqual(self._codes(data), ['ADV001', 'ADV003'])

    def test_combines_with_the_state_and_location_filters(self):
        ids = f'{self.operators.pk},{self.drivers.pk}'
        self.assertEqual(self._codes(self._records(state='all', payroll_group_id=ids,
                                                   location_id=self.site.pk)), ['ADV003'])
        self._pay(['ADV001'])
        self.assertEqual(self._codes(self._records(state='paid', payroll_group_id=ids)), ['ADV001'])
        self.assertEqual(self._codes(self._records(state='payable', payroll_group_id=ids)), ['ADV003'])

    def test_counts_stay_the_whole_run(self):
        whole = self._records(state='all')['counts']
        filtered = self._records(state='all', payroll_group_id=self.drivers.pk)['counts']
        self.assertEqual(filtered, whole)

    def test_a_blank_or_garbage_param_is_no_filter(self):
        self.assertEqual(len(self._codes(self._records(state='all', payroll_group_id=''))), 4)
        self.assertEqual(len(self._codes(self._records(state='all', payroll_group_id='abc'))), 4)

    def test_paged_lists_filter_too(self):
        data = self._records(state='all', payroll_group_id=self.drivers.pk, page=1, page_size=10)
        self.assertEqual(data['count'], 1)
        self.assertEqual(self._codes(data), ['ADV003'])


class PayrollGroupEmployeePickerTests(APITestCase):
    setUp = PayrollGroupAPITests.setUp
    _employee = PayrollGroupAPITests._employee
    _create = PayrollGroupAPITests._create
    _group = PayrollGroupAPITests._group

    def test_lists_company_employees_with_their_current_group(self):
        from business_company.models import CompanyLocation
        site = CompanyLocation.objects.create(
            company=self.company, name='Plant', short_name='PL', location_id_prefix='P',
            address_line1='1 Rd', city='Dhaka', country='BD')
        EmployeeBasicInformation.objects.filter(employee_company=self.company).update(
            employee_working_location=site)
        self._group(self._create('Operators', [self.e1]))

        rows = self.client.get(f'{BASE}employees/', {'company_id': self.company.pk}).data

        by_code = {r['employee_id']: r for r in rows}
        self.assertEqual(set(by_code), {'GRP1', 'GRP2', 'GRP3'})
        self.assertEqual(by_code['GRP1']['group']['name'], 'Operators')
        self.assertIsNone(by_code['GRP2']['group'])
        self.assertEqual(by_code['GRP1']['location'], 'Plant')
