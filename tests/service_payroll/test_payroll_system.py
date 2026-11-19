"""
Viewset-level tests for the payroll API: the request/response contract, its permission
gates, its audit logging, and the workflow guards that decide what a run may do next.

These cases assert against the API as it is actually routed in ``service_payroll/urls.py``.
They previously asserted against an API nobody had built - a ``PUT`` on endpoints routed
``PATCH``, an ``/approve/`` action that does not exist because approval goes through the ERP
signatory chain, and a per-record ``update`` route where the real one is a batch endpoint on
the collection. Twenty-three of them failed for that reason alone, which made the file
useless as a regression signal: the failures were noise, so nobody could see a real one
appear among them.

The calculation engine itself is covered by ``test_payroll_calculation.py``. What is tested
here is the layer above it.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from attendance.models import AttendanceSettings
from audit.models import CRUDLog
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    PayrollRun, PayrollRecord, PaymentMethod,
    PayPeriod, SalaryStructure,
    AllowanceType, DeductionType, EmployeeLoan, SalaryAdvance, OvertimeRecord, BonusRecord, BonusType, LoanType,
    TaxBracket, PayrollSettings, EmployeeSalaryStructure, OvertimeType,
    OutstandingDeductions,
)
from service_payroll.utils.utils_payroll.calculation import (
    outstanding as outstanding_recovery,
)
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingError,
)
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

User = get_user_model()

#: finalize() pushes the run into the ERP signatory chain over HTTP. Tests patch the client
#: rather than the method under test, so the ordering guarantee - status is only committed
#: once ERP has accepted - stays under test.
SIGNATORY_CLIENT = 'service_payroll.utils.utils_payroll.utils_payroll.ERPSignatoryClient'


class BasePayrollTestCase(APITestCase):
    """Base test case with common setup for payroll tests"""

    def setUp(self):
        # Create test user
        # Superuser, because every payroll endpoint is wrapped in @require_permission and
        # this fixture grants no permissions — without it each of these tests asserted
        # against a 403 it never looked at. require_permission short-circuits on is_superuser.
        # The username has to be an employee_id. EmployeeBasicInformation is keyed by
        # employee_id, and PayrollRun.created_by/updated_by are written straight from
        # request.user.username - so a username that is not an employee leaves a dangling
        # FK that only surfaces when the deferred constraint is checked at commit.
        self.user = User.objects.create_superuser(
            username='EMP001',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)

        # Create test company
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )

        # Create test department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            name='Engineering'
        )

        # A payroll run is scoped to locations, and PaymentMethod visibility is filtered by
        # the caller's locations - so employees with no location are invisible to half the
        # API and ineligible for every run.
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Head Office',
            short_name='HO',
            location_id_prefix='H',
            address_line1='1 Main Road',
            city='Dhaka',
            country='BD',
        )

        # _calculate_working_data reads company.attendance_settings unguarded, so payroll
        # cannot be calculated at all for a company without it.
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
        )

        # Create test employees
        self.employee1 = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location,
            # 'Active', not 'ACTIVE': EMPLOYMENT_STATUS_CHOICE_LIST is title-case, and every
            # payroll eligibility filter matches on it, so 'ACTIVE' employees were silently
            # excluded from every run these tests set up.
            employee_status='Active',
            employee_joining_date=date(2024, 1, 1)
        )

        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id='EMP002',
            employee_first_name='Jane',
            employee_last_name='Smith',
            employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location,
            employee_status='Active',
            employee_joining_date=date(2024, 1, 15)
        )

        # Create payroll settings
        self.payroll_settings = PayrollSettings.objects.create(
            company=self.company,
            payroll_frequency='MONTHLY',
            currency='USD',
            pay_period_start_day=1,
            pay_period_end_day=31,
            default_payment_date=5,
            overtime_calculation_enabled=True,
            standard_working_hours_per_day=8,
            overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=True
        )

        # Create pay period
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5),
            status='OPEN'
        )

        # Create allowance and deduction types
        self.allowance_type = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Transportation',
            allowance_code='TRANS',
            calculation_type='FIXED',
            default_amount=Decimal('500.00'),
            is_taxable=True,
            is_active=True
        )

        self.deduction_type = DeductionType.objects.create(
            company=self.company,
            deduction_name='Health Insurance',
            deduction_code='HEALTH',
            category='INSURANCE',
            calculation_type='FIXED',
            default_amount=Decimal('200.00'),
            is_active=True
        )

        # Create salary structure
        self.salary_structure = SalaryStructure.objects.create(
            company=self.company,
            structure_name='Standard Structure',
            base_salary=Decimal('5000.00'),
            is_active=True
        )

        self.salary_structure.allowances.add(self.allowance_type)
        self.salary_structure.deductions.add(self.deduction_type)

        self.employee1_salary_structure=EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date(2025, 1, 1),
        )

        self.employee2_salary_structure=EmployeeSalaryStructure.objects.create(
            employee=self.employee2,
            salary_structure=self.salary_structure,
            effective_from=date(2025, 1, 1),
        )


        # Create tax bracket.
        #
        # The brackets must span the whole annual income or the engine refuses to calculate
        # - "tax brackets do not cover the full income range" is a hard error, not a
        # warning, because a partially-taxed salary is worse than an uncalculated one. The
        # old ceiling of 50,000 was below a single employee's annual gross, so every
        # calculation in this file failed on it.
        self.tax_bracket = TaxBracket.objects.create(
            company=self.company,
            bracket_name='Standard Tax',
            min_amount=Decimal('0.00'),
            max_amount=Decimal('10000000.00'),
            tax_rate=Decimal('15.00'),
            effective_from=date(2025, 1, 1),
            is_active=True
        )

        # Clear audit logs from setup
        CRUDLog.objects.all().delete()

    def make_payroll_run(self, employees=None, **kwargs):
        """A payroll run wired up the way the API creates one.

        A run is only meaningful with its location and employee sets populated: calculation
        resolves employees from ``payroll_run.employees``, and refuses a run with none.
        """
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=kwargs.pop('pay_period', self.pay_period),
            run_name=kwargs.pop('run_name', 'Test Payroll'),
            **kwargs
        )
        payroll_run.location.set([self.location])
        payroll_run.employees.set(
            [self.employee1, self.employee2] if employees is None else employees
        )
        return payroll_run


class PayrollRunViewSetTestCase(BasePayrollTestCase):
    """Test cases for PayrollRunViewSet"""

    def setUp(self):
        super().setUp()
        self.base_url = '/api/service_payroll/payroll-runs/'

    def test_fetch_all_payroll_runs(self):
        """Test fetching all payroll runs"""
        # Create test payroll runs
        PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test Payroll 1',
            status='DRAFT'
        )

        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['run_name'], 'Test Payroll 1')

        # Reads are not audited
        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())

    def test_fetch_single_payroll_run(self):
        """Test fetching a single payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test Payroll',
            status='DRAFT'
        )

        url = f'{self.base_url}{payroll_run.id}/fetch-payroll-run/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['run_name'], 'Test Payroll')
        self.assertEqual(response.data['status'], 'DRAFT')

    def test_create_payroll_run(self):
        """Test creating a new payroll run"""
        url = f'{self.base_url}create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [self.employee1.pk, self.employee2.pk],
            'run_name': 'New Payroll Run'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['run_name'], 'New Payroll Run')
        self.assertEqual(response.data['status'], 'DRAFT')

        # Verify database
        payroll_run = PayrollRun.objects.get(id=response.data['id'])
        self.assertEqual(payroll_run.run_name, 'New Payroll Run')
        self.assertEqual(list(payroll_run.location.all()), [self.location])
        self.assertEqual(payroll_run.employees.count(), 2)

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'PayrollRun')

    def test_create_payroll_run_without_a_location_is_rejected(self):
        """A run is scoped by location, so it cannot be created without one.

        This returned 500 rather than 400: an invalid serializer fell through
        create_payroll_run and returned None, which the view then read `.id` off. The
        operator saw a server error instead of the name of the field they had missed.
        """
        url = f'{self.base_url}create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'run_name': 'No Location',
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('location', str(response.data))

    def test_create_payroll_run_rejects_an_employee_not_employed_in_the_period(self):
        """Eligibility is enforced on create, not only previewed by /verify/."""
        latecomer = EmployeeBasicInformation.objects.create(
            employee_id='EMP003',
            employee_first_name='Late',
            employee_last_name='Comer',
            employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location,
            employee_status='Active',
            # Joins the month after the pay period being run.
            employee_joining_date=date(2025, 2, 1),
        )

        url = f'{self.base_url}create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [latecomer.pk],
            'run_name': 'Ineligible Employee',
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('EMP003', str(response.data))
        self.assertFalse(PayrollRun.objects.filter(run_name='Ineligible Employee').exists())

    def test_create_payroll_run_rejects_an_employee_already_paid_this_period(self):
        """Paying someone twice for one month is the expensive mistake, so it is refused.

        Nothing enforced this. The only thing preventing it was that the excluded-employee
        list never offered such a person — protection by omission, which stopped being
        protection the moment that list started showing everyone with a reason. The error
        names the run that already paid them, because that is what the operator has to go
        and look at.
        """
        first = self.make_payroll_run(run_name='First Run For The Month', status='DRAFT')
        first.employees.set([self.employee1])
        PayrollRecord.objects.create(payroll_run=first, employee=self.employee1)

        url = f'{self.base_url}create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [self.employee1.pk],
            'run_name': 'Second Run Same Month',
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already been paid', str(response.data))
        self.assertIn('First Run For The Month', str(response.data))
        self.assertFalse(PayrollRun.objects.filter(run_name='Second Run Same Month').exists())

    def test_updating_a_run_does_not_count_its_own_records_as_a_double_payment(self):
        """The run re-sends the employees it already has; that is not paying them twice."""
        run = self.make_payroll_run(run_name='Editable Run', status='DRAFT')
        run.employees.set([self.employee1])
        PayrollRecord.objects.create(payroll_run=run, employee=self.employee1)

        response = self.client.patch(
            f'{self.base_url}{run.id}/update/',
            {'employees': [self.employee1.pk], 'notes': 'Still the same people'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def _excluded(self):
        response = self.client.get(
            f'{self.base_url}verify/excluded/',
            {
                'company_id': self.company.id,
                'pay_period_id': self.pay_period.id,
                'location_ids': [self.location.id],
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {row['employee_id']: row['excluded_reason'] for row in response.data['results']}

    def test_excluded_employees_each_carry_the_rule_that_excluded_them(self):
        """One banner over the list said "No Salary Structure" for everyone.

        Four different rules drop people, and labelling every row with the last of them told
        an operator that someone was missing a salary structure when they were really
        sitting in another run, or had left before the period began. Worse, three of the
        four never appeared at all: the list was built by subtracting from a queryset that
        had already removed them.
        """
        already_paid = self.make_payroll_run(run_name='Ran Earlier', status='DRAFT')
        already_paid.employees.set([self.employee1])
        PayrollRecord.objects.create(payroll_run=already_paid, employee=self.employee1)

        EmployeeBasicInformation.objects.create(
            employee_id='EMP-LATE', employee_first_name='Late', employee_last_name='Joiner',
            employee_company=self.company, employee_department=self.department,
            employee_working_location=self.location, employee_status='Active',
            employee_joining_date=date(2030, 1, 1),
        )
        EmployeeBasicInformation.objects.create(
            employee_id='EMP-GONE', employee_first_name='Long', employee_last_name='Gone',
            employee_company=self.company, employee_department=self.department,
            employee_working_location=self.location, employee_status='Resigned',
            employee_joining_date=date(2020, 1, 1),
            employee_resigned_date=date(2021, 1, 1),
        )

        reasons = self._excluded()

        self.assertIn('Ran Earlier', reasons['EMP001'])
        self.assertIn('already paid', reasons['EMP001'].lower())
        self.assertIn('after this pay period ended', reasons['EMP-LATE'])
        self.assertIn('before this pay period began', reasons['EMP-GONE'])

    def test_an_employee_with_no_salary_structure_still_says_so(self):
        """The one reason that was reported before must keep being reported."""
        EmployeeBasicInformation.objects.create(
            employee_id='EMP-NOSAL', employee_first_name='No', employee_last_name='Salary',
            employee_company=self.company, employee_department=self.department,
            employee_working_location=self.location, employee_status='Active',
            employee_joining_date=date(2020, 1, 1),
        )

        self.assertEqual(
            self._excluded()['EMP-NOSAL'], 'No salary structure covering this pay period',
        )

    def test_update_payroll_run(self):
        """Test updating a payroll run"""
        payroll_run = self.make_payroll_run(run_name='Original Name', status='DRAFT')

        url = f'{self.base_url}{payroll_run.id}/update/'
        data = {
            'run_name': 'Updated Name',
            'notes': 'Updated notes'
        }

        # PATCH, not PUT: the route is registered for PATCH alone, and a PUT here was
        # answered with 405 by the URL resolver before any payroll code ran.
        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['run_name'], 'Updated Name')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('run_name', log.changes)

    def test_update_finalized_payroll_run_should_fail(self):
        """A run may only be edited while it is DRAFT or CALCULATED."""
        payroll_run = self.make_payroll_run(run_name='Finalized Payroll', status='FINALIZED')

        url = f'{self.base_url}{payroll_run.id}/update/'
        data = {'run_name': 'Should Not Update'}

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot update', str(response.data))
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.run_name, 'Finalized Payroll')

    def test_delete_calculated_payroll_run_should_fail(self):
        """Only a DRAFT run may be deleted - a calculated one has records behind it."""
        payroll_run = self.make_payroll_run(run_name='Calculated', status='CALCULATED')

        url = f'{self.base_url}{payroll_run.id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(PayrollRun.objects.filter(id=payroll_run.id).exists())

    def test_delete_payroll_run(self):
        """Test deleting a payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='To Delete',
            status='DRAFT'
        )
        payroll_run_id = payroll_run.id

        url = f'{self.base_url}{payroll_run_id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(PayrollRun.objects.filter(id=payroll_run_id).exists())

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(payroll_run_id))

    def test_calculate_payroll(self):
        """Test calculating payroll"""
        payroll_run = self.make_payroll_run(run_name='Calculate Test', status='DRAFT')

        url = f'{self.base_url}{payroll_run.id}/calculate/'
        data = {
            'include_overtime': True,
            'include_bonuses': True,
            'include_loans': True,
            'include_advances': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_employees', response.data)
        self.assertIn('total_gross_pay', response.data)

        # Verify payroll run status changed
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'CALCULATED')
        self.assertIsNotNone(payroll_run.calculation_completed_at)

        # Verify payroll records were created, and each got its untouched mirror
        self.assertEqual(payroll_run.payroll_records.count(), 2)  # 2 employees
        self.assertEqual(payroll_run.payroll_records_system_generated.count(), 2)

    def test_calculate_payroll_with_no_employees_is_refused(self):
        """An empty run must not be reported as a successful calculation.

        It used to leave the run in CALCULATED with nothing in it, which reads downstream
        as a payroll that produced no pay rather than one that never ran.
        """
        payroll_run = self.make_payroll_run(
            employees=[], run_name='Nobody', status='DRAFT',
        )

        url = f'{self.base_url}{payroll_run.id}/calculate/'
        response = self.client.post(url, {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'DRAFT')
        self.assertEqual(payroll_run.payroll_records.count(), 0)

    # There is no `/approve/` endpoint. A run is approved by the ERP signatory chain, which
    # finalize() pushes it into; the status arrives back over the signatory callback. What
    # is testable here is the transition finalize() guards, and the bulk_action approve
    # below it.

    def test_finalize_payroll(self):
        """A calculated run finalizes and is pushed to the ERP signatory chain."""
        payroll_run = self.make_payroll_run(run_name='Finalize Test', status='CALCULATED')

        url = f'{self.base_url}{payroll_run.id}/finalize/'
        with mock.patch(SIGNATORY_CLIENT) as client:
            client.return_value.check_existing_layers.return_value = False
            response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'FINALIZED')

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'FINALIZED')
        self.assertIsNotNone(payroll_run.finalized_at)

    def test_finalize_reverts_when_the_signatory_push_fails(self):
        """The run must not sit in FINALIZED with no approval chain behind it.

        Nothing would ever move it forward again, and it can no longer be recalculated.
        """
        payroll_run = self.make_payroll_run(run_name='ERP Down', status='CALCULATED')

        url = f'{self.base_url}{payroll_run.id}/finalize/'
        with mock.patch(SIGNATORY_CLIENT) as client:
            client.return_value.check_existing_layers.side_effect = RuntimeError('ERP down')
            response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'CALCULATED')
        self.assertIsNone(payroll_run.finalized_at)

    def test_finalize_uncalculated_payroll_should_fail(self):
        """Test finalizing a run that has not been calculated should fail"""
        payroll_run = self.make_payroll_run(run_name='Draft Payroll', status='DRAFT')

        url = f'{self.base_url}{payroll_run.id}/finalize/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('must be calculated', str(response.data))
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'DRAFT')

    def test_mark_as_paid(self):
        """Test marking payroll as paid"""
        payroll_run = self.make_payroll_run(run_name='Mark Paid Test', status='APPROVED')
        record = PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            net_salary=Decimal('4800.00'),
        )

        url = f'{self.base_url}{payroll_run.id}/mark-paid/'
        data = {'payment_date': '2025-02-05', 'employee_ids': [self.employee1.employee_id]}

        # The disbursement voucher is posted to ERP before anything is marked paid; that
        # ordering is asserted by test_mark_as_paid_rolls_back_when_erp_refuses below.
        with mock.patch.object(PayrollUtils, '_post_disbursement_to_erp') as post:
            response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        post.assert_called_once()
        record.refresh_from_db()
        self.assertTrue(record.is_paid)
        self.assertEqual(record.payment_date, date(2025, 2, 5))

    def test_mark_as_paid_requires_an_approved_run(self):
        """Test marking an unapproved payroll as paid should fail"""
        payroll_run = self.make_payroll_run(run_name='Not Approved', status='FINALIZED')

        url = f'{self.base_url}{payroll_run.id}/mark-paid/'
        response = self.client.post(url, {'payment_date': '2025-02-05'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('approved', str(response.data))

    def test_mark_as_paid_rolls_back_when_erp_refuses(self):
        """No record may be marked paid unless the money movement was recorded.

        A payroll marked paid with no voucher is cash out of the business with no
        accounting record, and nothing downstream would ever notice.
        """
        payroll_run = self.make_payroll_run(run_name='ERP Refuses', status='APPROVED')
        record = PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            net_salary=Decimal('4800.00'),
        )

        url = f'{self.base_url}{payroll_run.id}/mark-paid/'
        with mock.patch.object(
            PayrollUtils, '_post_disbursement_to_erp',
            side_effect=ERPAccountingError('no bank account configured'),
        ):
            response = self.client.post(url, {'payment_date': '2025-02-05'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        record.refresh_from_db()
        self.assertFalse(record.is_paid)
        self.assertIsNone(record.payment_date)

    def test_get_payroll_summary(self):
        """The summary totals the run's records, including its JSON deduction families.

        Every figure in this endpoint used to be a Sum() over a JSONField, or over a column
        that does not exist on the model, so it raised FieldError on every call.
        """
        payroll_run = self.make_payroll_run(run_name='Summary Test', status='CALCULATED')
        PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            allowances={'Transportation': '500.00'},
            overtime={'Overtime January': '360.00'},
            bonuses={'Performance Bonus': '1000.00'},
            tax_deductions={'Tax January': '200.00'},
            loan_deductions={'Emergency Loan': '500.00'},
            regular_deductions={'Health Insurance': '200.00'},
        )

        url = f'{self.base_url}{payroll_run.id}/summary/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_employees'], 1)
        self.assertEqual(Decimal(response.data['total_overtime']), Decimal('360.00'))
        self.assertEqual(Decimal(response.data['total_bonuses']), Decimal('1000.00'))
        self.assertEqual(Decimal(response.data['total_tax_deductions']), Decimal('200.00'))
        self.assertEqual(Decimal(response.data['total_loan_deductions']), Decimal('500.00'))
        self.assertEqual(Decimal(response.data['total_regular_deductions']), Decimal('200.00'))

        # The per-family figures must reconcile to the record's own cached total.
        families = sum(
            Decimal(response.data[f'total_{family}'])
            for family in (
                'attendance_deductions', 'regular_deductions', 'tax_deductions',
                'loan_deductions', 'advance_deductions', 'outstanding_deductions',
            )
        )
        self.assertEqual(families, Decimal(response.data['total_deductions']))

    def test_bulk_action_approve_is_refused(self):
        """
        Bulk approve is refused, and that is the fix rather than a regression.

        It used to set ``status='APPROVED'`` and nothing else.
        ``PayrollApprovalUtil._process_financial_updates`` — which decrements every loan and
        advance, writes the LoanRepayment / AdvanceRecovery rows, marks overtime and bonuses
        paid, and queues the accrual voucher — never ran. So a run read as approved while
        HRM's balances and ERP's ledger both still said it had not happened, and the
        signatory chain that actually approves a payroll was bypassed entirely.
        """
        payroll_run1 = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Bulk Test 1',
            status='CALCULATED'
        )

        # Create second pay period for second payroll run
        pay_period2 = PayPeriod.objects.create(
            company=self.company,
            period_name='February 2025',
            start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28),
            payment_date=date(2025, 3, 5),
            status='OPEN'
        )

        payroll_run2 = PayrollRun.objects.create(
            company=self.company,
            pay_period=pay_period2,
            run_name='Bulk Test 2',
            status='CALCULATED'
        )

        url = f'{self.base_url}bulk-action/'
        data = {
            'payroll_run_ids': [payroll_run1.id, payroll_run2.id],
            'action': 'APPROVE',
            'approved_by': self.employee1.employee_id,
            'notes': 'Bulk approval'
        }

        response = self.client.post(url, data, format='json')

        # A refusal per run, and nothing updated.
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 0)
        self.assertEqual(len(response.data['errors']), 2)
        self.assertIn('signatory chain', response.data['errors'][0])

        # Both runs are left exactly where they were.
        payroll_run1.refresh_from_db()
        payroll_run2.refresh_from_db()
        self.assertEqual(payroll_run1.status, 'CALCULATED')
        self.assertEqual(payroll_run2.status, 'CALCULATED')


class PayrollRecordViewSetTestCase(BasePayrollTestCase):
    """Test cases for PayrollRecordViewSet"""

    def setUp(self):
        super().setUp()
        self.base_url = '/api/service_payroll/payroll-records/'

        # Create payroll run and records
        self.payroll_run = self.make_payroll_run(status='CALCULATED')

        # The totals are derived, not stored: PayrollRecord.save() recalculates them from
        # the JSON blobs unless called with skip_recalculate. Passing gross/net directly
        # wrote values the very next save discarded, so this fixture only appeared to set
        # up a 5,500 gross / 4,800 net record.
        self.payroll_record = PayrollRecord.objects.create(
            payroll_run=self.payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            allowances={'Transportation': '500.00'},
            regular_deductions={'Health Insurance': '700.00'},
            total_working_days=22,
            days_worked=22
        )

    def test_fetch_all_payroll_records_requires_a_run(self):
        """The record sheet is always scoped to one run; there is no unscoped listing."""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Payroll Run ID', str(response.data))

    def test_fetch_payroll_records_by_run(self):
        """Test fetching payroll records by payroll run"""
        url = f'{self.base_url}fetch-all/?payroll_run_id={self.payroll_run.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id_display'], 'EMP001')

    def test_fetch_payroll_records_carry_the_deduction_column_order(self):
        """The sheet cannot derive the order from the values - jsonb loses it."""
        url = f'{self.base_url}fetch-all/?payroll_run_id={self.payroll_run.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('deduction_order', response.data[0])

    def test_fetch_payroll_records_by_employee(self):
        """Test fetching payroll records by employee"""
        url = (f'{self.base_url}fetch-all/?payroll_run_id={self.payroll_run.id}'
               f'&employee_id={self.employee1.employee_id}')
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_single_payroll_record(self):
        """Test fetching single payroll record with details"""
        url = f'{self.base_url}{self.payroll_record.id}/fetch-payroll-record/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['base_salary']), Decimal('5000.00'))
        self.assertEqual(Decimal(response.data['net_salary']), Decimal('4800.00'))
        self.assertIn('employee_details', response.data)
        self.assertIn('payroll_run_details', response.data)

    def test_update_payroll_record(self):
        """Test updating payroll records.

        The route is a PATCH on the collection taking a `payroll_records` batch, not a PUT
        on one record: the sheet saves many rows at once, and each edited row is re-run
        through the waterfall rather than written verbatim.
        """
        url = f'{self.base_url}update/'
        data = {
            'payroll_records': [{
                'id': self.payroll_record.id,
                'remarks': 'Salary adjustment',
            }],
        }

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payroll_record.refresh_from_db()
        self.assertEqual(self.payroll_record.remarks, 'Salary adjustment')

    def _patch_records(self, row):
        return self.client.patch(f'{self.base_url}update/', {'payroll_records': [row]}, format='json')

    def test_changing_monthly_salary_needs_its_own_permission(self):
        """`update` alone saves the row; a changed base_salary also needs `edit-monthly-salary`."""
        with mock.patch('service_payroll.views.payroll.payroll_record.can_edit_monthly_salary',
                        return_value=False):
            response = self._patch_records({'id': self.payroll_record.id, 'base_salary': '6000.00'})

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn('Monthly Salary', str(response.data))
        self.payroll_record.refresh_from_db()
        self.assertEqual(self.payroll_record.base_salary, Decimal('5000.00'))

    def test_an_unchanged_monthly_salary_needs_no_extra_permission(self):
        """The sheet sends the whole row, salary included - only a change is gated."""
        with mock.patch('service_payroll.views.payroll.payroll_record.can_edit_monthly_salary',
                        return_value=False):
            response = self._patch_records({'id': self.payroll_record.id, 'base_salary': 5000,
                                            'remarks': 'Days fixed'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payroll_record.refresh_from_db()
        self.assertEqual(self.payroll_record.remarks, 'Days fixed')

    def test_a_permitted_user_changes_monthly_salary(self):
        response = self._patch_records({'id': self.payroll_record.id, 'base_salary': '6000.00'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.payroll_record.refresh_from_db()
        self.assertEqual(self.payroll_record.base_salary, Decimal('6000.00'))

    def test_update_approved_payroll_record_should_fail(self):
        """Records are frozen once the run is approved - the money has been committed."""
        self.payroll_run.status = 'APPROVED'
        self.payroll_run.save()

        url = f'{self.base_url}update/'
        data = {
            'payroll_records': [{
                'id': self.payroll_record.id,
                'remarks': 'Should not apply',
            }],
        }

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot update payroll records', str(response.data))
        self.payroll_record.refresh_from_db()
        self.assertEqual(self.payroll_record.remarks, '')

    def test_delete_approved_payroll_record_should_fail(self):
        """Test deleting a record from an approved run should fail"""
        self.payroll_run.status = 'APPROVED'
        self.payroll_run.save()

        url = f'{self.base_url}{self.payroll_record.id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(PayrollRecord.objects.filter(id=self.payroll_record.id).exists())


class PaymentMethodViewSetTestCase(BasePayrollTestCase):
    """Test cases for PaymentMethodViewSet"""

    def setUp(self):
        super().setUp()
        self.base_url = '/api/service_payroll/payment-methods/'

    def test_create_payment_method(self):
        """Test creating payment method"""
        url = f'{self.base_url}create/'
        data = {
            'employee': self.employee1.employee_id,
            'method_type': 'BANK',
            'credentials': {
                'bank_name': 'Test Bank',
                'branch_name': 'Main Branch',
                'account_number': '1234567890',
                'routing_number': '021000021',
                'swift_code': 'TESTBANK'
            },
            'is_primary': True,
            'is_active': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['method_type'], 'BANK')
        self.assertTrue(response.data['is_primary'])

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'PaymentMethod')

    def test_create_payment_method_missing_credentials(self):
        """Test creating payment method with missing credentials should fail"""
        url = f'{self.base_url}create/'
        data = {
            'employee': self.employee1.employee_id,
            'method_type': 'BANK',
            'credentials': {
                'bank_name': 'Test Bank'
                # Missing required fields
            },
            'is_primary': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('required', str(response.data))

    def test_fetch_all_payment_methods(self):
        """Test fetching all payment methods"""
        PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={
                'bank_name': 'Test Bank',
                'branch_name': 'Main',
                'account_number': '123456',
                'routing_number': '021000021',
                'swift_code': 'TEST'
            },
            is_primary=True
        )

        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_payment_methods_by_employee(self):
        """Test fetching payment methods by employee"""
        PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Test Bank', 'account_number': '123', 'routing_number': '021',
                         'swift_code': 'TEST', 'branch_name': 'Main'},
            is_primary=True
        )

        url = f'{self.base_url}fetch-all/?employee_id={self.employee1.employee_id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_update_payment_method(self):
        """Test updating payment method"""
        payment_method = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Old Bank', 'account_number': '123', 'routing_number': '021',
                         'swift_code': 'TEST', 'branch_name': 'Main'},
            is_primary=True
        )

        url = f'{self.base_url}{payment_method.id}/update/'
        data = {
            'employee': self.employee1.employee_id,
            'method_type': 'BANK',
            'credentials': {
                'bank_name': 'New Bank',
                'branch_name': 'Main',
                'account_number': '123456',
                'routing_number': '021000021',
                'swift_code': 'NEWBANK'
            },
            'is_primary': True
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['credentials']['bank_name'], 'New Bank')

    def test_delete_payment_method(self):
        """Test deleting payment method"""
        payment_method = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Test Bank', 'account_number': '123', 'routing_number': '021',
                         'swift_code': 'TEST', 'branch_name': 'Main'},
            is_primary=True
        )
        payment_method_id = payment_method.id

        url = f'{self.base_url}{payment_method_id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(PaymentMethod.objects.filter(id=payment_method_id).exists())

    def test_set_as_primary(self):
        """Test setting payment method as primary"""
        # Create two payment methods
        payment_method1 = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Bank 1', 'account_number': '123', 'routing_number': '021', 'swift_code': 'TEST1',
                         'branch_name': 'Main'},
            is_primary=True
        )

        payment_method2 = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Bank 2', 'account_number': '456', 'routing_number': '021', 'swift_code': 'TEST2',
                         'branch_name': 'Main'},
            is_primary=False
        )

        url = f'{self.base_url}{payment_method2.id}/set-primary/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_primary'])

        # Verify primary status changed
        payment_method1.refresh_from_db()
        payment_method2.refresh_from_db()
        self.assertFalse(payment_method1.is_primary)
        self.assertTrue(payment_method2.is_primary)


# The PayrollWorkflowManager / PayrollOperationsManager / PayrollReportingManager /
# PayrollAnalyticsManager / PayrollValidationManager / AdvancedPayrollCalculationUtils test
# cases were removed with the code they covered.
#
# That stack was a second payroll engine: unrouted, unreachable from any view, and
# incompatible with the current schema — it wrote `total_overtime=` and scalar
# `tax_deductions=` into PayrollRecord fields that are JSON or do not exist, and called
# calculate_tax_deduction with three arguments against a two-argument signature. Its tests
# were the only thing keeping it alive, and they gave the misleading impression that payroll
# calculation was covered when the engine production actually runs had no tests at all.
#
# The real engine is now covered by tests/service_payroll/test_payroll_calculation.py.

class PayrollIntegrationTestCase(BasePayrollTestCase):
    """Integration test cases for complete payroll scenarios"""

    def test_complete_payroll_workflow(self):
        """Create → calculate → finalize → approve → pay, in the order the API allows.

        Approval is not a payroll endpoint. finalize() hands the run to the ERP signatory
        chain and the APPROVED status comes back over that chain's callback, which is why
        the step below sets it the way the callback does rather than posting to an
        /approve/ route that has never existed.
        """
        # Step 1: Create payroll run
        url = '/api/service_payroll/payroll-runs/create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [self.employee1.pk, self.employee2.pk],
            'run_name': 'Integration Test Payroll'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        payroll_run_id = response.data['id']

        # Step 2: Calculate payroll
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/calculate/'
        data = {
            'include_overtime': True,
            'include_bonuses': True,
            'include_loans': True,
            'include_advances': True
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Step 3: Finalize payroll — pushes it into the ERP signatory chain
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/finalize/'
        # Finalizing first asks ERP whether every employee has a cost centre; ERP is
        # offline in the suite, so it answers "all covered" here.
        with mock.patch(SIGNATORY_CLIENT) as client, mock.patch(
                'service_payroll.utils._utils_erp_accounting.utils_payroll_accounting'
                '.run_cost_center_coverage', return_value={'unassigned_employees': []}):
            client.return_value.check_existing_layers.return_value = False
            response = self.client.post(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Step 4: Approval arrives back from the signatory chain
        payroll_run = PayrollRun.objects.get(id=payroll_run_id)
        payroll_run.status = 'APPROVED'
        payroll_run.approved_by = self.employee1
        payroll_run.save()

        # Step 5: Mark as paid
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/mark-paid/'
        data = {'payment_date': '2025-02-05'}
        with mock.patch.object(PayrollUtils, '_post_disbursement_to_erp'):
            response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify final state
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.payroll_records.count(), 2)
        self.assertEqual(
            payroll_run.payroll_records.filter(is_paid=True).count(), 2
        )

        # Verify audit logs were created for each step
        logs = CRUDLog.objects.filter(model_name='PayrollRun').order_by('timestamp')
        self.assertGreaterEqual(logs.count(), 3)  # Create, Calculate, Finalize

    def test_payroll_with_overtime_and_bonuses(self):
        """Test payroll calculation with overtime and bonuses"""
        # Create bonus type and record
        bonus_type = BonusType.objects.create(
            company=self.company,
            bonus_name='Performance Bonus',
            bonus_code='PERF',
            calculation_type='FIXED',
            # Required for FIXED, and enforced in clean() — the type could never be saved.
            default_amount=Decimal('1000.00'),
            is_active=True
        )

        BonusRecord.objects.create(
            employee=self.employee1,
            bonus_type=bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date(2025, 1, 15),
            status='APPROVED'
        )

        # Create overtime record. total_amount is derived on save() from the type's
        # rate_multiplier, so the type is required — 8h x 30.00 x 1.5 = 360.00.
        overtime_type = OvertimeType.objects.create(
            company=self.company,
            overtime_name='Regular Overtime',
            overtime_code='OT',
            calculation_type='HOURLY',
            rate_multiplier=Decimal('1.50'),
            is_active=True,
        )

        OvertimeRecord.objects.create(
            employee=self.employee1,
            overtime_type=overtime_type,
            pay_period=self.pay_period,
            overtime_date=date(2025, 1, 20),
            hours_worked=Decimal('8.0'),
            hourly_rate=Decimal('30.00'),
            status='APPROVED'
        )

        # Create and calculate payroll
        payroll_run = self.make_payroll_run(
            employees=[self.employee1], run_name='Overtime Bonus Test', status='DRAFT',
            include_overtime=True, include_bonuses=True,
        )

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify overtime and bonus were included
        payroll_record = PayrollRecord.objects.get(
            payroll_run=payroll_run,
            employee=self.employee1
        )

        # total_overtime / total_bonuses are not fields on PayrollRecord — overtime and
        # bonuses are JSONFields of {description: amount}, and both roll up into
        # total_allowances.
        self.assertEqual(
            sum(Decimal(str(v)) for v in payroll_record.overtime.values()),
            Decimal('360.00'),
        )
        self.assertEqual(
            sum(Decimal(str(v)) for v in payroll_record.bonuses.values()),
            Decimal('1000.00'),
        )

        # Verify line items were created
        overtime_items = payroll_record.line_items.filter(
            line_item_type__startswith='MONTHLY-OVERTIME-')
        bonus_items = payroll_record.line_items.filter(
            line_item_type__startswith='MONTHLY-BONUS-')

        self.assertEqual(overtime_items.count(), 1)
        self.assertEqual(bonus_items.count(), 1)

    def test_payroll_with_loans_and_advances(self):
        """Test payroll calculation with loan and advance deductions"""
        # Create loan type and loan
        loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Emergency Loan',
            loan_code='EMERGENCY',
            # max_amount / max_installments are not fields on LoanType; the real names are
            # max_loan_amount and max_repayment_period_months.
            max_loan_amount=Decimal('10000.00'),
            max_repayment_period_months=12,
            interest_rate=Decimal('5.00'),
            is_active=True
        )

        EmployeeLoan.objects.create(
            employee=self.employee1,
            loan_type=loan_type,
            loan_amount=Decimal('6000.00'),
            interest_rate=Decimal('0.00'),
            loan_date=date(2024, 12, 1),
            total_installments=12,
            installment_amount=Decimal('500.00'),
            remaining_balance=Decimal('5000.00'),
            repayment_start_date=date(2025, 1, 1),
            status='ACTIVE'
        )

        # Create salary advance
        SalaryAdvance.objects.create(
            employee=self.employee1,
            advance_amount=Decimal('2000.00'),
            advance_date=date(2024, 12, 15),
            recovery_start_period=self.pay_period,
            recovery_installments=4,
            installment_amount=Decimal('500.00'),
            remaining_balance=Decimal('1500.00'),
            status='APPROVED'
        )

        # Create and calculate payroll
        payroll_run = self.make_payroll_run(
            employees=[self.employee1], run_name='Loan Advance Test', status='DRAFT',
            include_loans=True, include_advances=True,
        )

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify deductions were applied.
        #
        # loan_deductions and advance_deductions are JSONFields holding
        # {description: amount}, not scalars — the descriptions are per-company
        # configuration, so there is no column to compare against.
        payroll_record = PayrollRecord.objects.get(
            payroll_run=payroll_run,
            employee=self.employee1
        )

        self.assertEqual(
            sum(Decimal(str(v)) for v in payroll_record.loan_deductions.values()),
            Decimal('500.00'),
        )
        # The advance is APPROVED but never disbursed, so nothing may be recovered from it:
        # SalaryAdvance.RECOVERABLE_STATUSES is DISBURSED alone.
        self.assertEqual(payroll_record.advance_deductions, {})

        # Verify line items. The engine stamps the period into line_item_type
        # ('MONTHLY-LOAN-January-2025'), so these are matched by prefix.
        self.assertEqual(
            payroll_record.line_items.filter(line_item_type__startswith='MONTHLY-LOAN-').count(),
            1,
        )
        self.assertEqual(
            payroll_record.line_items.filter(line_item_type__startswith='MONTHLY-ADVANCE-').count(),
            0,
        )

    def test_payroll_recovers_a_disbursed_advance(self):
        """The counterpart to the APPROVED advance above: DISBURSED is recoverable."""
        SalaryAdvance.objects.create(
            employee=self.employee1,
            advance_amount=Decimal('2000.00'),
            advance_date=date(2024, 12, 15),
            recovery_start_period=self.pay_period,
            recovery_installments=4,
            installment_amount=Decimal('500.00'),
            remaining_balance=Decimal('1500.00'),
            status='DISBURSED'
        )

        payroll_run = self.make_payroll_run(
            employees=[self.employee1], run_name='Advance Recovery', status='DRAFT',
            include_advances=True,
        )

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        payroll_record = PayrollRecord.objects.get(
            payroll_run=payroll_run, employee=self.employee1,
        )
        self.assertEqual(
            sum(Decimal(str(v)) for v in payroll_record.advance_deductions.values()),
            Decimal('500.00'),
        )


class AuditLogTestCase(BasePayrollTestCase):
    """Test cases for audit logging functionality"""

    def test_audit_log_creation_on_payroll_operations(self):
        """Test that audit logs are created for all payroll operations"""
        initial_log_count = CRUDLog.objects.count()

        # Create payroll run
        url = '/api/service_payroll/payroll-runs/create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [self.employee1.pk],
            'run_name': 'Audit Test'
        }
        self.client.post(url, data, format='json')

        # Check CREATE log was created
        create_log = CRUDLog.objects.filter(action='CREATE', model_name='PayrollRun').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.user, self.user)
        self.assertIn('run_name', create_log.changes)

        # Read payroll run
        payroll_run = PayrollRun.objects.last()
        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/fetch-payroll-run/'
        self.client.get(url)

        # Reads are not audited
        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())

        # Update payroll run
        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/update/'
        data = {'run_name': 'Updated Audit Test'}
        self.client.patch(url, data, format='json')

        # Check UPDATE log
        update_log = CRUDLog.objects.filter(action='UPDATE', model_name='PayrollRun').last()
        self.assertIsNotNone(update_log)
        self.assertIn('run_name', update_log.changes)
        self.assertEqual(update_log.changes['run_name']['old'], 'Audit Test')
        self.assertEqual(update_log.changes['run_name']['new'], 'Updated Audit Test')

        # Verify significantly more logs were created
        final_log_count = CRUDLog.objects.count()
        self.assertGreaterEqual(final_log_count - initial_log_count, 2)

    def test_audit_log_ip_address_capture(self):
        """Test that IP addresses are captured in audit logs"""
        # A write, since reads are not audited
        url = '/api/service_payroll/payroll-runs/create/'
        self.client.post(url, {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [self.employee1.pk],
            'run_name': 'Header Capture Test'
        }, format='json', HTTP_X_FORWARDED_FOR='192.168.1.100')

        log = CRUDLog.objects.filter(action='CREATE', model_name='PayrollRun').last()
        self.assertIsNotNone(log.ip_address)

    def test_audit_log_user_agent_capture(self):
        """Test that user agents are captured in audit logs"""
        # A write, since reads are not audited
        url = '/api/service_payroll/payroll-runs/create/'
        self.client.post(url, {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'location': [self.location.id],
            'employees': [self.employee1.pk],
            'run_name': 'Header Capture Test'
        }, format='json', HTTP_USER_AGENT='Test User Agent')

        log = CRUDLog.objects.filter(action='CREATE', model_name='PayrollRun').last()
        self.assertEqual(log.user_agent, 'Test User Agent')


class PayrollErrorHandlingTestCase(BasePayrollTestCase):
    """Test cases for error handling scenarios"""

    def test_invalid_payroll_run_id(self):
        """Test handling of invalid payroll run ID"""
        url = '/api/service_payroll/payroll-runs/999/fetch-payroll-run/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invalid_json_data(self):
        """Test handling of invalid JSON data"""
        url = '/api/service_payroll/payroll-runs/create/'
        response = self.client.post(
            url,
            'invalid json data',
            content_type='application/json'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/payroll-runs/create/'
        data = {'run_name': 'Test'}  # Missing company and pay_period

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company', str(response.data) + str(response.content))

    def test_unauthorized_access(self):
        """Test handling of unauthorized access"""
        self.client.logout()

        url = '/api/service_payroll/payroll-runs/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_payroll_calculation_with_missing_salary_structure(self):
        """An employee with no salary structure is skipped, not fatal to the run.

        The structure is assigned through EmployeeSalaryStructure, not a
        SalaryStructure.employees relation — which does not exist, so this test could only
        ever raise AttributeError before reaching its assertions.
        """
        self.employee1_salary_structure.delete()

        payroll_run = self.make_payroll_run(run_name='Error Test', status='DRAFT')

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')

        # Should still succeed but with warnings
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['errors'])

        # Only employee2 should have a record
        self.assertEqual(payroll_run.payroll_records.count(), 1)
        record = payroll_run.payroll_records.first()
        self.assertEqual(record.employee, self.employee2)
        self.assertEqual(record.employee, self.employee2)

class CancelReversesArrearsThroughTheApiTestCase(BasePayrollTestCase):
    """The cancel endpoint, end to end, over the arrears a run had collected.

    The unit tests in ``test_payroll_calculation`` pin ``reverse_run`` itself. This pins the
    route an operator actually takes: POST the bulk CANCEL action and check that the arrears
    an earlier period was still owed are owed again, and that the response says so. Until
    ``reverse_run`` learned to reverse the arrears recovery, cancelling an approved run left
    a carried-forward mess fooding shortfall collected by nobody — no voucher, no payment,
    and no balance behind it to re-bill from.
    """

    def setUp(self):
        super().setUp()
        self.url = '/api/service_payroll/payroll-runs/bulk-action/'

        # December raised the shortfall; January collects it.
        self.december = PayPeriod.objects.create(
            company=self.company, period_name='December 2024',
            start_date=date(2024, 12, 1), end_date=date(2024, 12, 31),
            payment_date=date(2025, 1, 5), status='OPEN',
        )
        earlier_run = PayrollRun.objects.create(
            company=self.company, pay_period=self.december,
            run_name='December', status='PAID',
        )
        self.arrears = OutstandingDeductions.objects.create(
            employee=self.employee1, payroll_run=earlier_run,
            payroll_record=PayrollRecord.objects.create(
                payroll_run=earlier_run, employee=self.employee1),
            total_outstanding=Decimal('9000.00'),
            outstanding={'Outstanding Mess Fooding': 9000.0},
        )

        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.pay_period,
            run_name='January', status='APPROVED',
        )
        self.run.location.set([self.location])
        self.run.employees.set([self.employee1])
        outstanding_recovery.consume(
            OutstandingDeductions, self.employee1, self.run,
            Decimal('30000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )
        outstanding_recovery.settle_consumption(self.run)
        self.arrears.refresh_from_db()
        self.assertEqual(self.arrears.total_outstanding, Decimal('0.00'))

    def _cancel(self):
        """Only the ERP voucher reversal is stubbed — it crosses the network."""
        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow'
            '.reverse_payroll_run_vouchers', return_value=[],
        ):
            return self.client.post(self.url, {
                'payroll_run_ids': [self.run.id],
                'action': 'CANCEL',
                'notes': 'wrong period',
            }, format='json')

    def test_cancelling_through_the_api_gives_the_arrears_back(self):
        response = self._cancel()

        self.assertEqual(response.status_code, status.HTTP_200_OK, msg=response.data)
        self.assertEqual(response.data['updated_count'], 1)
        self.arrears.refresh_from_db()
        self.assertEqual(self.arrears.total_outstanding, Decimal('9000.00'))
        self.assertEqual(self.arrears.outstanding['Outstanding Mess Fooding'], 9000.0)

    def test_the_response_reports_what_the_cancellation_unwound(self):
        """`reverse_run` returns a summary so the caller can show it; the endpoint used to
        read one key off it and throw the rest away."""
        response = self._cancel()

        reversals = response.data.get('reversals')
        self.assertTrue(reversals, msg=response.data)
        self.assertEqual(reversals[0]['payroll_run_id'], self.run.id)
        self.assertEqual(reversals[0]['status'], 'CANCELLED')
        self.assertEqual(reversals[0]['arrears_restored'], 1)

    def test_the_cancelled_run_is_not_left_holding_the_collection(self):
        self._cancel()

        self.run.refresh_from_db()
        self.arrears.refresh_from_db()
        self.assertEqual(self.run.status, 'CANCELLED')
        # The history entry is removed with the money, so a later recalculation cannot try
        # to give the same payment back a second time.
        self.assertEqual(self.arrears.payment_history, [])
