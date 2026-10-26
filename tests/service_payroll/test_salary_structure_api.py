"""
Tests for the salary structure endpoints (`SalaryStructureViewSet` / `SalaryStructureUtils`).

These replace `test_salary_structure_advanced.py` and
`test_salary_structure_allowance_deduction.py`, which tested pre-refactor routes
(`copy/`, `calculate-breakdown/`, `company-summary/`, `bulk-update-allowances/`,
`structure-allowances/*`, `structure-deductions/*`, ...) that no longer exist. A
structure's allowances and deductions are now set through `create/` and `update/`.

Every error the viewset raises - an unknown id included, since `get_object_or_404`
is caught by the same `except Exception` - comes back as a 400 with `{"error": ...}`.

The pricing fixture: a 50,000 base with a 40% housing and a 500 transport allowance,
less a 10% tax and a 300 insurance deduction -
    allowances 20,000 + 500 = 20,500, gross 70,500
    deductions  5,000 + 300 =  5,300, net   65,200
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.test import APITestCase

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    AllowanceType, DeductionType, EmployeeSalaryStructure, SalaryGrade, SalaryStructure,
)

BASE = '/api/service_payroll/salary-structures/'


class SalaryStructureAPITestCase(APITestCase):

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser.
        self.user = get_user_model().objects.create_superuser(
            username='structure-api', password='pass12345', email='structure-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Structure Co', short_name='SC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='PRIVATE', status='ACTIVE')

        self.grade = SalaryGrade.objects.create(
            company=self.company, grade_name='Mid Level', grade_code='MID',
            min_salary=Decimal('40000.00'), max_salary=Decimal('80000.00'))
        self.other_grade = SalaryGrade.objects.create(
            company=self.other_company, grade_name='Other Grade', grade_code='OG',
            min_salary=Decimal('1.00'), max_salary=Decimal('1000000.00'))

        self.housing = AllowanceType.objects.create(
            company=self.company, allowance_name='Housing', allowance_code='HOUSE',
            calculation_type='PERCENTAGE', default_amount=Decimal('40.00'))
        self.transport = AllowanceType.objects.create(
            company=self.company, allowance_name='Transport', allowance_code='TRANS',
            calculation_type='FIXED', default_amount=Decimal('500.00'))
        self.tax = DeductionType.objects.create(
            company=self.company, deduction_name='Income Tax', deduction_code='TAX',
            category='TAX', calculation_type='PERCENTAGE', default_amount=Decimal('10.00'))
        self.insurance = DeductionType.objects.create(
            company=self.company, deduction_name='Insurance', deduction_code='INS',
            category='INSURANCE', calculation_type='FIXED', default_amount=Decimal('300.00'))
        self.other_allowance = AllowanceType.objects.create(
            company=self.other_company, allowance_name='Foreign', allowance_code='FOR',
            default_amount=Decimal('1.00'))

        self.structure = self._structure(
            'Standard', base_salary=Decimal('50000.00'), salary_grade=self.grade,
            allowances=[self.housing, self.transport], deductions=[self.tax, self.insurance])
        self.small = self._structure('Small', base_salary=Decimal('30000.00'))

    # -- fixtures ---------------------------------------------------------

    def _structure(self, name, allowances=(), deductions=(), company=None, **fields):
        structure = SalaryStructure.objects.create(
            company=company or self.company, structure_name=name, **fields)
        structure.allowances.set(allowances)
        structure.deductions.set(deductions)
        return structure

    def _employee(self, employee_id):
        if not hasattr(self, 'location'):
            self.location = CompanyLocation.objects.create(
                company=self.company, name='Head Office', short_name='HO',
                location_id_prefix='H', address_line1='1 Road', city='Dhaka', country='BD')
            self.department = CompanyDepartment.objects.create(company=self.company, name='Ops')
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name=employee_id,
            employee_last_name='Tester', employee_company=self.company,
            employee_department=self.department, employee_working_location=self.location,
            employee_status='Active', employee_joining_date=date(2024, 1, 1))

    def _assign(self, employee, structure=None):
        return EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=structure or self.structure,
            effective_from=date(2024, 1, 1), is_active=True)


class UtilsTests(SalaryStructureAPITestCase):

    def test_static_lists_companies_and_salary_types(self):
        response = self.client.get(f'{BASE}utils/', {'static': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertEqual(set(response.data['salary_type']), {'BASE_SALARY', 'HOURLY_RATE'})

    def test_company_scoped_dropdowns(self):
        response = self.client.get(f'{BASE}utils/', {
            'company_id': self.company.pk, 'salary_grade': 'true',
            'allowance_type': 'true', 'deduction_type': 'true',
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual([g['id'] for g in response.data['salary_grade']['results']], [self.grade.pk])
        self.assertEqual({a['id'] for a in response.data['allowance_type']['results']},
                         {self.housing.pk, self.transport.pk})
        self.assertEqual({d['id'] for d in response.data['deduction_type']['results']},
                         {self.tax.pk, self.insurance.pk})


class FetchAllTests(SalaryStructureAPITestCase):

    def _fetch(self, **params):
        return self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk, **params})

    def _names(self, response):
        return {row['structure_name'] for row in response.data['results']}

    def test_company_id_is_required(self):
        response = self.client.get(f'{BASE}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rows_carry_their_counts(self):
        self._assign(self._employee('EMP-1'))
        self._structure('Elsewhere', base_salary=Decimal('1.00'), company=self.other_company)

        response = self._fetch()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)
        row = next(r for r in response.data['results'] if r['id'] == self.structure.pk)
        self.assertEqual(row['allowances_count'], 2)
        self.assertEqual(row['deductions_count'], 2)
        self.assertEqual(row['employees_count'], 1)
        self.assertEqual(row['salary_grade_name'], 'Mid Level')
        self.assertEqual(row['salary_type'], 'BASE_SALARY')

    def test_salary_type_filter(self):
        AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'))
        self._structure('Hourly', hourly_rate=Decimal('100.00'))

        self.assertEqual(self._names(self._fetch(salary_type='HOURLY_RATE')), {'Hourly'})
        self.assertEqual(self._names(self._fetch(salary_type='BASE_SALARY')), {'Standard', 'Small'})

    def test_grade_active_and_search_filters(self):
        self.small.is_active = False
        self.small.save()

        self.assertEqual(self._names(self._fetch(salary_grade_id=self.grade.pk)), {'Standard'})
        self.assertEqual(self._names(self._fetch(is_active='false')), {'Small'})
        self.assertEqual(self._names(self._fetch(search='small')), {'Small'})
        self.assertEqual(self._names(self._fetch(search='mid level')), {'Standard'})


class DetailsTests(SalaryStructureAPITestCase):

    def test_nests_the_grade_and_types(self):
        response = self.client.get(f'{BASE}{self.structure.pk}/details/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['salary_grade_details']['grade_code'], 'MID')
        self.assertEqual({a['id'] for a in response.data['allowances']},
                         {self.housing.pk, self.transport.pk})
        self.assertEqual({d['id'] for d in response.data['deductions']},
                         {self.tax.pk, self.insurance.pk})
        self.assertEqual(response.data['employees_count'], 0)

    def test_an_unknown_structure_is_a_400(self):
        response = self.client.get(f'{BASE}999999/details/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class CreateTests(SalaryStructureAPITestCase):

    def _payload(self, **overrides):
        payload = {
            'company': self.company.pk, 'structure_name': 'Executive',
            'salary_grade': self.grade.pk, 'base_salary': '60000.00',
            'allowances': [self.housing.pk], 'deductions': [self.tax.pk],
        }
        payload.update(overrides)
        return payload

    def _assert_refused(self, payload, fragment=None):
        response = self.client.post(f'{BASE}create/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        if fragment:
            self.assertIn(fragment, str(response.data['error']))
        self.assertFalse(SalaryStructure.objects.filter(structure_name=payload.get('structure_name')).exists())

    def test_creates_a_structure_with_its_types(self):
        response = self.client.post(f'{BASE}create/', self._payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        structure = SalaryStructure.objects.get(pk=response.data['id'])
        self.assertEqual(list(structure.allowances.all()), [self.housing])
        self.assertEqual(list(structure.deductions.all()), [self.tax])
        self.assertEqual(structure.salary_grade, self.grade)

    def test_a_blank_grade_is_stored_as_null(self):
        response = self.client.post(f'{BASE}create/', self._payload(salary_grade=''), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertIsNone(SalaryStructure.objects.get(pk=response.data['id']).salary_grade)

    def test_needs_exactly_one_of_base_salary_and_hourly_rate(self):
        self._assert_refused(self._payload(base_salary=None), 'Either base salary or hourly rate')
        self._assert_refused(self._payload(hourly_rate='100.00'), 'Cannot provide both')

    def test_a_non_positive_base_salary_is_refused(self):
        self._assert_refused(self._payload(base_salary='0'))
        self._assert_refused(self._payload(base_salary='-100'))

    def test_an_inactive_company_is_refused(self):
        inactive = Company.objects.create(
            name='Closed Co', short_name='CC', company_type='PRIVATE', status='INACTIVE')
        self._assert_refused(self._payload(company=inactive.pk, salary_grade=None,
                                           allowances=[], deductions=[]), 'inactive company')

    def test_the_grade_must_be_this_companys_and_active(self):
        self._assert_refused(self._payload(salary_grade=self.other_grade.pk), 'same company')
        self.grade.is_active = False
        self.grade.save()
        self._assert_refused(self._payload(), 'inactive salary grade')

    def test_the_salary_must_sit_inside_the_grade(self):
        self._assert_refused(self._payload(base_salary='90000.00'), 'according to the salary grade')

    def test_types_must_be_this_companys_and_active(self):
        self._assert_refused(self._payload(allowances=[self.other_allowance.pk]), 'same company')
        self.tax.is_active = False
        self.tax.save()
        self._assert_refused(self._payload(), 'is inactive')

    def test_company_is_required(self):
        payload = self._payload()
        del payload['company']
        self._assert_refused(payload, 'Company ID is required')


class UpdateTests(SalaryStructureAPITestCase):

    def test_replaces_the_allowance_and_deduction_sets(self):
        response = self.client.patch(f'{BASE}{self.structure.pk}/update/', {
            'allowances': [self.transport.pk], 'deductions': [],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(list(self.structure.allowances.all()), [self.transport])
        self.assertFalse(self.structure.deductions.exists())

    def test_adding_a_foreign_type_is_refused(self):
        response = self.client.patch(f'{BASE}{self.structure.pk}/update/', {
            'allowances': [self.housing.pk, self.other_allowance.pk],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.structure.allowances.count(), 2)

    def test_the_company_cannot_be_moved(self):
        self.client.patch(f'{BASE}{self.small.pk}/update/', {
            'company': self.other_company.pk, 'description': 'x',
        }, format='json')
        self.small.refresh_from_db()
        self.assertEqual(self.small.company, self.company)

    def test_switching_to_hourly_needs_the_base_salary_cleared(self):
        refused = self.client.patch(
            f'{BASE}{self.small.pk}/update/', {'hourly_rate': '150.00'}, format='json')
        self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.patch(
            f'{BASE}{self.small.pk}/update/', {'hourly_rate': '150.00', 'base_salary': None},
            format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.small.refresh_from_db()
        self.assertIsNone(self.small.base_salary)
        self.assertEqual(self.small.hourly_rate, Decimal('150.00'))

    def test_a_new_salary_is_checked_against_the_existing_grade(self):
        response = self.client.patch(
            f'{BASE}{self.structure.pk}/update/', {'base_salary': '20000.00'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_empty_body_is_refused(self):
        response = self.client.patch(f'{BASE}{self.structure.pk}/update/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DeleteTests(SalaryStructureAPITestCase):

    def test_deletes_an_unassigned_structure(self):
        response = self.client.delete(f'{BASE}{self.small.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(SalaryStructure.objects.filter(pk=self.small.pk).exists())

    def test_a_structure_with_employees_is_kept(self):
        self._assign(self._employee('EMP-1'))

        response = self.client.delete(f'{BASE}{self.structure.pk}/delete/')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('assigned to 1 employee', str(response.data['error']))
        self.assertTrue(SalaryStructure.objects.filter(pk=self.structure.pk).exists())

    def test_an_unknown_structure_is_a_400(self):
        response = self.client.delete(f'{BASE}999999/delete/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class CloneTests(SalaryStructureAPITestCase):

    def test_a_same_company_clone_keeps_the_grade_and_types(self):
        response = self.client.post(
            f'{BASE}{self.structure.pk}/clone/', {'structure_name': 'Standard Copy'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        clone = SalaryStructure.objects.get(pk=response.data['id'])
        self.assertEqual(clone.structure_name, 'Standard Copy')
        self.assertEqual(clone.base_salary, Decimal('50000.00'))
        self.assertEqual(clone.salary_grade, self.grade)
        self.assertEqual(set(clone.allowances.all()), {self.housing, self.transport})
        self.assertEqual(set(clone.deductions.all()), {self.tax, self.insurance})

    def test_a_cross_company_clone_drops_the_company_scoped_links(self):
        response = self.client.post(
            f'{BASE}{self.structure.pk}/clone/', {'company': self.other_company.pk}, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        clone = SalaryStructure.objects.get(pk=response.data['id'])
        self.assertEqual(clone.company, self.other_company)
        self.assertIsNone(clone.salary_grade)
        self.assertFalse(clone.allowances.exists())
        self.assertFalse(clone.deductions.exists())

    def test_body_fields_override_the_source(self):
        response = self.client.post(
            f'{BASE}{self.structure.pk}/clone/', {'base_salary': '70000.00'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Decimal(response.data['base_salary']), Decimal('70000.00'))
        self.assertEqual(SalaryStructure.objects.get(pk=self.structure.pk).base_salary, Decimal('50000.00'))


class BreakdownTests(SalaryStructureAPITestCase):

    def test_prices_the_structures_own_salary(self):
        response = self.client.get(f'{BASE}{self.structure.pk}/breakdown/')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['calculation_base'], 'structure')
        breakdown = response.data['breakdown']
        self.assertEqual(breakdown['salary_type'], 'BASE_SALARY')
        self.assertEqual(breakdown['monthly_salary'], '50000.00')
        amounts = {line['code']: line['amount'] for line in breakdown['allowances'] + breakdown['deductions']}
        self.assertEqual(amounts, {'HOUSE': '20000.00', 'TRANS': '500.00', 'TAX': '5000.00', 'INS': '300.00'})
        self.assertEqual(breakdown['totals'], {
            'total_allowances': '20500.00', 'total_deductions': '5300.00',
            'gross_salary': '70500.00', 'net_salary': '65200.00',
        })

    def test_a_custom_base_salary_reprices_the_percentages(self):
        response = self.client.get(f'{BASE}{self.structure.pk}/breakdown/', {'base_salary': '60000'})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['calculation_base'], 'custom')
        # 60,000 + 24,000 + 500 = 84,500 gross; less 6,000 + 300.
        self.assertEqual(response.data['breakdown']['totals']['gross_salary'], '84500.00')
        self.assertEqual(response.data['breakdown']['totals']['net_salary'], '78200.00')

    def test_inactive_types_are_left_out(self):
        self.housing.is_active = False
        self.housing.save()

        response = self.client.get(f'{BASE}{self.structure.pk}/breakdown/')

        codes = [line['code'] for line in response.data['breakdown']['allowances']]
        self.assertEqual(codes, ['TRANS'])
        self.assertEqual(response.data['breakdown']['totals']['gross_salary'], '50500.00')

    def test_bad_preview_values_are_refused(self):
        for params in ({'base_salary': '-1000'}, {'base_salary': 'invalid'}, {'hourly_rate': '0'},
                       {'base_salary': '50000', 'hourly_rate': '100'}):
            with self.subTest(params=params):
                response = self.client.get(f'{BASE}{self.structure.pk}/breakdown/', params)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_unknown_structure_is_a_400(self):
        response = self.client.get(f'{BASE}999999/breakdown/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ValidateTests(SalaryStructureAPITestCase):

    def _validate(self, structure):
        response = self.client.get(f'{BASE}{structure.pk}/validate/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    def test_a_complete_structure_is_valid(self):
        result = self._validate(self.structure)
        self.assertTrue(result['is_valid'])
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['warnings'], [])

    def test_a_bare_structure_warns_about_missing_types(self):
        result = self._validate(self.small)
        self.assertTrue(result['is_valid'])
        self.assertIn('No allowances are defined for this structure.', result['warnings'])
        self.assertIn('No deductions are defined for this structure.', result['warnings'])

    def test_inactive_and_missing_mandatory_types_are_warned_about(self):
        self.transport.is_active = False
        self.transport.save()
        AllowanceType.objects.create(
            company=self.company, allowance_name='Medical', allowance_code='MED',
            default_amount=Decimal('100.00'), is_mandatory=True)

        warnings = ' '.join(self._validate(self.structure)['warnings'])

        self.assertIn("Allowance 'Transport' is inactive", warnings)
        self.assertIn('Missing mandatory allowances: Medical', warnings)

    def test_deductions_wiping_out_the_salary_is_an_error(self):
        heavy = DeductionType.objects.create(
            company=self.company, deduction_name='Heavy', deduction_code='HVY',
            default_amount=Decimal('40000.00'))
        structure = self._structure('Underwater', base_salary=Decimal('30000.00'), deductions=[heavy])

        result = self._validate(structure)

        self.assertFalse(result['is_valid'])
        self.assertTrue(any('Net salary is zero or negative' in e for e in result['errors']))


class CompareTests(SalaryStructureAPITestCase):

    def _compare(self, **body):
        return self.client.post(f'{BASE}compare/', body, format='json')

    def test_compares_on_each_structures_own_salary(self):
        response = self._compare(structures=[self.structure.pk, self.small.pk])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['base_salary_used'], 'structure')
        self.assertEqual([c['structure_id'] for c in response.data['comparison']],
                         [self.structure.pk, self.small.pk])
        summary = response.data['summary']
        self.assertEqual(summary['highest_net_salary'], {'structure_id': self.structure.pk, 'net_salary': '65200.00'})
        self.assertEqual(summary['lowest_net_salary'], {'structure_id': self.small.pk, 'net_salary': '30000.00'})
        self.assertEqual(summary['average_net_salary'], '47600.00')
        self.assertEqual(summary['difference_highest_lowest'], '35200.00')

    def test_a_shared_base_salary_prices_them_all(self):
        response = self._compare(structures=[self.structure.pk, self.small.pk], base_salary='10000')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['base_salary_used'], '10000.00')
        monthly = {c['breakdown']['monthly_salary'] for c in response.data['comparison']}
        self.assertEqual(monthly, {'10000.00'})

    def test_bad_requests_are_refused(self):
        for body in ({}, {'structures': [self.structure.pk]},
                     {'structures': [self.structure.pk, self.structure.pk]},
                     {'structures': [self.structure.pk, 'abc']},
                     {'structures': [self.structure.pk, 999999]},
                     {'structures': [self.structure.pk, self.small.pk], 'base_salary': '-5'}):
            with self.subTest(body=body):
                self.assertEqual(self._compare(**body).status_code, status.HTTP_400_BAD_REQUEST)


class SummaryTests(SalaryStructureAPITestCase):

    def test_company_id_is_required(self):
        response = self.client.get(f'{BASE}summary/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_lists_active_structures_with_averages(self):
        self._structure('Dormant', base_salary=Decimal('99999.00'), is_active=False)
        self._assign(self._employee('EMP-1'))

        response = self.client.get(f'{BASE}summary/', {'company_id': self.company.pk})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        rows = {row['structure_name']: row for row in response.data['structures']}
        self.assertEqual(set(rows), {'Standard', 'Small'})
        self.assertEqual(rows['Standard']['net_salary'], '65200.00')
        self.assertEqual(rows['Standard']['employees_count'], 1)
        self.assertEqual(rows['Standard']['salary_grade_name'], 'Mid Level')
        self.assertEqual(response.data['statistics'], {
            'total_structures': 2, 'active_structures': 2, 'inactive_structures': 0,
            'average_gross_salary': '50250.00', 'average_net_salary': '47600.00',
        })

    def test_include_inactive_lists_them_but_keeps_them_out_of_the_averages(self):
        self._structure('Dormant', base_salary=Decimal('99999.00'), is_active=False)

        response = self.client.get(
            f'{BASE}summary/', {'company_id': self.company.pk, 'include_inactive': 'true'})

        statistics = response.data['statistics']
        self.assertEqual(statistics['total_structures'], 3)
        self.assertEqual(statistics['inactive_structures'], 1)
        self.assertEqual(statistics['average_net_salary'], '47600.00')


class EmployeeAssignmentTests(SalaryStructureAPITestCase):

    def setUp(self):
        super().setUp()
        self.alice = self._employee('EMP-1')
        self.bob = self._employee('EMP-2')

    def _assign_request(self, structure, **body):
        body.setdefault('effective_from', '2025-01-01')
        return self.client.post(f'{BASE}{structure.pk}/assign-employees/', body, format='json')

    def test_assigns_new_employees(self):
        response = self._assign_request(self.structure, employees=['EMP-1', 'EMP-2'])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['created_count'], 2)
        self.assertEqual(response.data['updated_count'], 0)
        self.assertEqual(EmployeeSalaryStructure.objects.filter(salary_structure=self.structure).count(), 2)

    def test_an_assigned_employee_is_moved_not_duplicated(self):
        self._assign(self.alice, structure=self.small)

        response = self._assign_request(
            self.structure, employees=['EMP-1', 'EMP-2'], custom_base_salary='55000.00')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['created_count'], 1)
        self.assertEqual(response.data['updated_count'], 1)
        assignment = EmployeeSalaryStructure.objects.get(employee=self.alice)
        self.assertEqual(assignment.salary_structure, self.structure)
        self.assertEqual(assignment.custom_base_salary, Decimal('55000.00'))

    def test_one_unknown_employee_saves_nothing(self):
        response = self._assign_request(self.structure, employees=['EMP-1', 'NOPE'])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Employee not found', str(response.data['error']))
        self.assertFalse(EmployeeSalaryStructure.objects.exists())

    def test_an_inactive_structure_cannot_take_employees(self):
        self.small.is_active = False
        self.small.save()

        response = self._assign_request(self.small, employees=['EMP-1'])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(EmployeeSalaryStructure.objects.exists())

    def test_an_empty_list_is_refused(self):
        response = self._assign_request(self.structure, employees=[])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_lists_the_assigned_employees(self):
        self._assign(self.alice)
        self._assign(self.bob, structure=self.small)

        response = self.client.get(f'{BASE}{self.structure.pk}/employees/')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual([row['employee'] for row in response.data['results']], ['EMP-1'])

    def test_removing_with_an_end_date_keeps_the_history(self):
        self._assign(self.alice)

        response = self.client.post(f'{BASE}{self.structure.pk}/remove-employees/', {
            'employees': ['EMP-1'], 'effective_to': '2025-06-30',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['removed'][0]['action'], 'deactivated')
        assignment = EmployeeSalaryStructure.objects.get(employee=self.alice)
        self.assertFalse(assignment.is_active)
        self.assertEqual(assignment.effective_to, date(2025, 6, 30))

    def test_removing_without_an_end_date_deletes(self):
        self._assign(self.alice)

        response = self.client.post(
            f'{BASE}{self.structure.pk}/remove-employees/', {'employees': ['EMP-1']}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['removed'][0]['action'], 'deleted')
        self.assertFalse(EmployeeSalaryStructure.objects.filter(employee=self.alice).exists())

    def test_removing_an_unassigned_employee_changes_nothing(self):
        self._assign(self.alice)

        response = self.client.post(f'{BASE}{self.structure.pk}/remove-employees/', {
            'employees': ['EMP-1', 'EMP-2'],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('not assigned to this salary structure', str(response.data['error']))
        self.assertTrue(EmployeeSalaryStructure.objects.filter(employee=self.alice).exists())

    def test_an_end_date_before_the_start_is_refused(self):
        self._assign(self.alice)

        response = self.client.post(f'{BASE}{self.structure.pk}/remove-employees/', {
            'employees': ['EMP-1'], 'effective_to': '2023-12-31',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(EmployeeSalaryStructure.objects.get(employee=self.alice).is_active)


class HistoryTests(SalaryStructureAPITestCase):

    def test_instance_history_lists_the_update(self):
        self.client.patch(f'{BASE}{self.small.pk}/update/', {'description': 'Entry level'}, format='json')
        response = self.client.get(f'{BASE}{self.small.pk}/history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data['total_changes'], 1)

    def test_model_history(self):
        response = self.client.get(f'{BASE}model-history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class ModelTests(SalaryStructureAPITestCase):

    def test_zero_base_salary_structure_cannot_be_saved(self):
        """A structure with neither base salary nor hourly rate is refused at save.

        Carried over from `test_salary_structure_advanced.py`: SalaryStructure.clean()
        (called from save()) treats a zero base salary as no base salary at all.
        """
        with self.assertRaises(DjangoValidationError) as raised:
            SalaryStructure.objects.create(
                company=self.company, structure_name='Invalid Structure',
                base_salary=Decimal('0.00'), is_active=True)

        self.assertIn('Either base salary or hourly rate must be provided.', str(raised.exception))
        self.assertFalse(SalaryStructure.objects.filter(structure_name='Invalid Structure').exists())


class AccessTests(SalaryStructureAPITestCase):

    def test_unauthenticated_requests_are_refused(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk})
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_a_user_without_the_permission_is_forbidden(self):
        plain = get_user_model().objects.create_user(
            username='structure-plain', password='pass12345', email='structure-plain@test.com')
        self.client.force_authenticate(user=plain)

        response = self.client.delete(f'{BASE}{self.small.pk}/delete/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(SalaryStructure.objects.filter(pk=self.small.pk).exists())
