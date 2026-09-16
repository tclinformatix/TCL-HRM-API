"""
The payroll location — salary location, falling back to working location — in one place.

The records sheet and its export filtered on the working location while bank advice grouped
by the salary location, so the same run showed two head counts for the same site. Every
payroll surface now resolves through ``payroll_location``; these cases pin the rule and the
queryset form of it to each other, so the Python answer and the SQL answer cannot drift.
"""

from datetime import date, timedelta

from django.test import TestCase

from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.utils.utils_payroll.payroll_location import (
    annotate_payroll_location,
    payroll_location,
    payroll_location_name,
    payroll_location_q,
    payroll_location_short_name,
)


class PayrollLocationTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(
            name='Location Test Co', short_name='LTC', company_type='LLC',
            email='location@test.com', status='ACTIVE',
        )
        self.head_office = CompanyLocation.objects.create(
            company=self.company, name='Head Office', short_name='HO',
            location_type='HO', address_line1='Gulshan', city='Dhaka', country='BD')
        self.site = CompanyLocation.objects.create(
            company=self.company, name='Mirpur Site Project', short_name='MSP',
            location_type='SITE', address_line1='Mirpur', city='Dhaka', country='BD')

        # Works at head office, paid against the site.
        self.transferred = self._employee('LOC001', working=self.head_office, salary=self.site)
        # Works and is paid at head office — no salary location set.
        self.office = self._employee('LOC002', working=self.head_office)
        # No location at all.
        self.unplaced = self._employee('LOC003')

    def _employee(self, employee_id, working=None, salary=None):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name='Location',
            employee_last_name=employee_id,
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=400),
            employee_working_location=working,
            employee_salary_location=salary,
        )

    def test_salary_location_wins_over_working_location(self):
        self.assertEqual(payroll_location(self.transferred), self.site)
        self.assertEqual(payroll_location_name(self.transferred), 'Mirpur Site Project')
        self.assertEqual(payroll_location_short_name(self.transferred), 'MSP')

    def test_falls_back_to_working_location(self):
        self.assertEqual(payroll_location(self.office), self.head_office)

    def test_no_location_uses_the_default(self):
        self.assertIsNone(payroll_location(self.unplaced))
        self.assertEqual(payroll_location_name(self.unplaced, 'Unassigned'), 'Unassigned')

    def test_the_query_selects_exactly_who_the_python_rule_places_there(self):
        employees = EmployeeBasicInformation.objects.filter(employee_company=self.company)

        at_head_office = set(
            employees.filter(payroll_location_q([self.head_office], prefix=''))
            .values_list('employee_id', flat=True))
        at_site = set(
            employees.filter(payroll_location_q([self.site.pk], prefix=''))
            .values_list('employee_id', flat=True))

        # The transferred employee works at head office but must not be counted there.
        self.assertEqual(at_head_office, {'LOC002'})
        self.assertEqual(at_site, {'LOC001'})

        for location in (self.head_office, self.site):
            expected = {
                e.employee_id for e in employees if payroll_location(e) == location
            }
            annotated = set(
                annotate_payroll_location(employees)
                .filter(effective_location=location.pk)
                .values_list('employee_id', flat=True))
            self.assertEqual(annotated, expected, location.name)
