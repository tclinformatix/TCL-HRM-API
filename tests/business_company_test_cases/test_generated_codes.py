"""
The auto-generated ``*_code`` fields fit the columns they are stored in.

These codes are built inside ``save()``, which is what made the original bug so
unhelpful: ``generate_company_department_code`` emits
``AAA-XXXXXXXX-{company_pk}-{location_pk}`` — 14 fixed characters plus both primary
keys — against a ``varchar(20)``. Once a company id and a location id together ran to
seven digits, every department insert failed with a bare "value too long for type
character varying(20)" and no field error, because the value is not something a user
typed and no form validation ever sees it. Creating a department simply stopped
working, at a threshold that depends on how many rows the database already holds.

The cases below assert against the model's own ``max_length`` rather than a literal, so
widening or narrowing a column keeps them honest, and they use deliberately large ids —
the sizes a live database reaches after a few years, and the ones a test database never
does.
"""

from django.test import TestCase

from business_company.models import (
    CompanyDepartment, CompanyLocation, Designation,
    generate_company_department_code, generate_company_location_code,
    generate_designation_code,
)

#: Ids far beyond anything a test fixture creates. The point is that the codes have to
#: fit for a database that has been in use, not for a fresh one.
BIG_COMPANY_PK = 987654
BIG_LOCATION_PK = 123456

#: A name whose first three characters are all the generator keeps.
LONG_NAME = 'Engineering and Industrial Maintenance Division'


def _max_length(model, field):
    return model._meta.get_field(field).max_length


class GeneratedCodeLengthTests(TestCase):

    def test_department_code_fits_its_column(self):
        code = generate_company_department_code(
            company_pk=BIG_COMPANY_PK, location_pk=BIG_LOCATION_PK,
            department_name=LONG_NAME)

        self.assertLessEqual(
            len(code), _max_length(CompanyDepartment, 'department_code'),
            f'{code!r} would be rejected by the database on insert')

    def test_department_code_fits_with_no_location(self):
        """The FK is nullable, and the 'X' slot must not change the arithmetic."""
        code = generate_company_department_code(
            company_pk=BIG_COMPANY_PK, location_pk=None, department_name=LONG_NAME)

        self.assertLessEqual(
            len(code), _max_length(CompanyDepartment, 'department_code'))

    def test_location_code_fits_its_column(self):
        code = generate_company_location_code(
            company_pk=BIG_COMPANY_PK, location_name=LONG_NAME)

        self.assertLessEqual(len(code), _max_length(CompanyLocation, 'location_code'))

    def test_designation_code_fits_its_column(self):
        code = generate_designation_code(
            company_pk=BIG_COMPANY_PK, designation_title=LONG_NAME)

        self.assertLessEqual(len(code), _max_length(Designation, 'designation_code'))

    def test_a_department_with_large_ids_actually_saves(self):
        """
        The end-to-end version of the above: the generator running inside `save()`.

        Asserting on string length alone would still pass if somebody changed the
        format without changing the column, so this exercises the insert itself with
        primary keys forced past the old limit.
        """
        from business_company.models import Company

        company = Company.objects.create(
            pk=BIG_COMPANY_PK, name='Large Id Co', short_name='LIC',
            company_type='LLC', email='large@test.com', status='ACTIVE')
        location = CompanyLocation.objects.create(
            pk=BIG_LOCATION_PK, company=company, name='Head Office',
            location_type='HO', location_id_prefix='1',
            address_line1='1 Road', city='Dhaka', country='BD')

        department = CompanyDepartment.objects.create(
            company=company, location=location, name=LONG_NAME)

        self.assertTrue(department.department_code)
        self.assertIn(str(BIG_COMPANY_PK), department.department_code)
