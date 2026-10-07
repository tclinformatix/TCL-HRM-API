from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from audit.models import CRUDLog
from bulk_operations.constants import BulkJobKind, BulkJobStatus
from bulk_operations.jobs import build_context
from bulk_operations.models import BulkUploadJob
from bulk_operations.spec import RowErrors
from business_company.models import Company, CompanyLocation, CompanyDepartment, Designation
from employee.models import EmployeeBasicInformation
from service_payroll.bulk_upload.specs.bonus_record import bonus_record_bulk_spec
from service_payroll.models import BonusType, BonusRecord, PayPeriod, SalaryStructure, EmployeeSalaryStructure
from service_payroll.serializers import BonusRecordDetailSerializer

User = get_user_model()

BONUS_TYPES = '/api/service_payroll/bonus-types/'
BONUS_RECORDS = '/api/service_payroll/bonus-records/'


class BonusFixtureMixin:
    """Two companies, one location, two employees, a pay period and a FIXED bonus type."""

    def create_fixtures(self):
        self.company = Company.objects.create(
            name='Test Company', short_name='TC', company_type='LLC',
            email='test@company.com', status='ACTIVE'
        )
        self.company2 = Company.objects.create(
            name='Other Company', short_name='OC', company_type='LLC',
            email='other@company.com', status='ACTIVE'
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='Main Office', location_type='HQ', location_id_prefix=100,
            address_line1='123 Test St', city='Test City', country='US'
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, location=self.location, name='Engineering'
        )
        self.designation = Designation.objects.create(
            company=self.company, title='Software Engineer', designation_weight=100
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC-100-001', employee_first_name='John', employee_last_name='Doe',
            employee_company=self.company, employee_working_location=self.location,
            employee_department=self.department, employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=365)
        )
        self.approver = EmployeeBasicInformation.objects.create(
            employee_id='TC-100-002', employee_first_name='Jane', employee_last_name='Manager',
            employee_company=self.company, employee_working_location=self.location,
            employee_department=self.department, employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=730)
        )
        self.pay_period = PayPeriod.objects.create(
            company=self.company, period_name='January 2025',
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5), status='OPEN'
        )
        self.bonus_type = BonusType.objects.create(
            company=self.company, bonus_name='Annual Bonus', bonus_code='ANNUAL',
            calculation_type='FIXED', default_amount=Decimal('5000.00'),
            is_taxable=True, is_active=True, description='Annual performance bonus'
        )
        self.other_company_bonus_type = BonusType.objects.create(
            company=self.company2, bonus_name='Other Bonus', bonus_code='OTHER',
            calculation_type='FIXED', default_amount=Decimal('100.00')
        )

    def create_record(self, **overrides):
        data = {
            'employee': self.employee,
            'bonus_type': self.bonus_type,
            'pay_period': self.pay_period,
            'bonus_date': date(2025, 1, 15),
        }
        data.update(overrides)
        return BonusRecord.objects.create(**data)


class BonusAPITestCase(BonusFixtureMixin, APITestCase):

    def setUp(self):
        # Superuser: every endpoint is wrapped in @require_permission, and
        # require_permission short-circuits on is_superuser.
        self.user = User.objects.create_superuser(
            username='testuser', password='testpass123', email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        self.create_fixtures()
        self.user.employee_profile = self.approver
        self.user.save()
        CRUDLog.objects.all().delete()


# ---------------------------------------------------------------------------
# Bonus type
# ---------------------------------------------------------------------------

class BonusTypeViewSetTests(BonusAPITestCase):

    def create_payload(self, **overrides):
        data = {
            'company': self.company.id,
            'bonus_name': 'Eid Bonus',
            'calculation_type': 'FIXED',
            'default_amount': '2500.00',
        }
        data.update(overrides)
        return data

    def test_utils_returns_static_choices(self):
        response = self.client.get(f'{BONUS_TYPES}utils/?static=true')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIn('companies', response.data)
        self.assertEqual(response.data['calculation_types']['PERCENTAGE'], 'Percentage of Salary')

    def test_fetch_all_requires_company(self):
        response = self.client.get(f'{BONUS_TYPES}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_all_is_paginated_and_company_scoped(self):
        response = self.client.get(f'{BONUS_TYPES}fetch-all/?company_id={self.company.id}')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['bonus_code'], 'ANNUAL')
        self.assertEqual(response.data['results'][0]['calculation_type_display'], 'Fixed Amount')

        log = CRUDLog.objects.last()
        self.assertEqual((log.action, log.model_name), ('READ', 'BonusType'))

    def test_fetch_all_filters(self):
        BonusType.objects.create(
            company=self.company, bonus_name='Festival Bonus', bonus_code='FEST',
            calculation_type='PERCENTAGE', percentage=Decimal('50'), is_active=False
        )
        url = f'{BONUS_TYPES}fetch-all/?company_id={self.company.id}'
        self.assertEqual(self.client.get(f'{url}&is_active=false').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&calculation_type=PERCENTAGE').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&search=annual').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&search=fest').data['results'][0]['bonus_code'], 'FEST')

    def test_details(self):
        response = self.client.get(f'{BONUS_TYPES}{self.bonus_type.id}/details/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['company_details']['id'], self.company.id)
        self.assertEqual(response.data['amount_display'], '5,000.00')

    def test_details_of_missing_bonus_type(self):
        response = self.client.get(f'{BONUS_TYPES}999999/details/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_generates_code(self):
        response = self.client.post(f'{BONUS_TYPES}create/', self.create_payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertTrue(response.data['bonus_code'].startswith('EID-BONUS-'))
        self.assertTrue(BonusType.objects.filter(pk=response.data['id']).exists())

        log = CRUDLog.objects.last()
        self.assertEqual((log.action, log.model_name), ('CREATE', 'BonusType'))

    def test_create_rejects_supplied_code(self):
        response = self.client.post(
            f'{BONUS_TYPES}create/', self.create_payload(bonus_code='MINE'), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_requires_company(self):
        payload = self.create_payload()
        payload.pop('company')
        response = self.client.post(f'{BONUS_TYPES}create/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_rejects_short_name(self):
        response = self.client.post(f'{BONUS_TYPES}create/', self.create_payload(bonus_name='AB'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fixed_requires_positive_default_amount(self):
        for amount in (None, '0'):
            response = self.client.post(
                f'{BONUS_TYPES}create/', self.create_payload(default_amount=amount), format='json'
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, amount)

    def test_fixed_rejects_percentage(self):
        response = self.client.post(
            f'{BONUS_TYPES}create/', self.create_payload(percentage='10'), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_percentage_type(self):
        ok = self.client.post(f'{BONUS_TYPES}create/', self.create_payload(
            calculation_type='PERCENTAGE', default_amount='', percentage='50'
        ), format='json')
        self.assertEqual(ok.status_code, status.HTTP_201_CREATED, ok.data)
        self.assertIsNone(ok.data['default_amount'])

        missing = self.client.post(f'{BONUS_TYPES}create/', self.create_payload(
            bonus_name='Second Eid', calculation_type='PERCENTAGE', default_amount=None
        ), format='json')
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)

        with_amount = self.client.post(f'{BONUS_TYPES}create/', self.create_payload(
            bonus_name='Third Eid', calculation_type='PERCENTAGE', percentage='10'
        ), format='json')
        self.assertEqual(with_amount.status_code, status.HTTP_400_BAD_REQUEST)

    def test_performance_type_allows_no_amount(self):
        response = self.client.post(f'{BONUS_TYPES}create/', self.create_payload(
            calculation_type='PERFORMANCE', default_amount=None
        ), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    def test_partial_update(self):
        response = self.client.patch(
            f'{BONUS_TYPES}{self.bonus_type.id}/update/', {'is_active': False}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.bonus_type.refresh_from_db()
        self.assertFalse(self.bonus_type.is_active)

        log = CRUDLog.objects.last()
        self.assertEqual((log.action, log.model_name), ('UPDATE', 'BonusType'))

    def test_update_switching_calculation_type_clears_stored_unused_field(self):
        response = self.client.patch(f'{BONUS_TYPES}{self.bonus_type.id}/update/', {
            'calculation_type': 'PERCENTAGE', 'percentage': '20'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.bonus_type.refresh_from_db()
        self.assertIsNone(self.bonus_type.default_amount)
        self.assertEqual(self.bonus_type.percentage, Decimal('20'))

    def test_update_cannot_change_company_or_code(self):
        response = self.client.patch(f'{BONUS_TYPES}{self.bonus_type.id}/update/', {
            'company': self.company2.id, 'bonus_name': 'Renamed Bonus'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.bonus_type.refresh_from_db()
        self.assertEqual(self.bonus_type.company_id, self.company.id)

        response = self.client.patch(
            f'{BONUS_TYPES}{self.bonus_type.id}/update/', {'bonus_code': 'NEW'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_with_no_fields(self):
        response = self.client.patch(f'{BONUS_TYPES}{self.bonus_type.id}/update/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete(self):
        response = self.client.delete(f'{BONUS_TYPES}{self.bonus_type.id}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertFalse(BonusType.objects.filter(pk=self.bonus_type.id).exists())

        log = CRUDLog.objects.last()
        self.assertEqual((log.action, log.model_name), ('DELETE', 'BonusType'))

    def test_delete_refused_when_used_by_records(self):
        self.create_record()
        response = self.client.delete(f'{BONUS_TYPES}{self.bonus_type.id}/delete/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(BonusType.objects.filter(pk=self.bonus_type.id).exists())


# ---------------------------------------------------------------------------
# Bonus record
# ---------------------------------------------------------------------------

class BonusRecordViewSetTests(BonusAPITestCase):

    def create_payload(self, **overrides):
        data = {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'pay_period': self.pay_period.id,
            'bonus_amount': '3000.00',
            'bonus_date': '2025-01-15',
            'remarks': 'Year end',
        }
        data.update(overrides)
        return data

    def test_utils(self):
        response = self.client.get(
            f'{BONUS_RECORDS}utils/?static=true&employee=true&bonus_type=true&pay_period=true'
            f'&company_id={self.company.id}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['status']['PENDING'], 'Pending Approval')
        self.assertEqual(response.data['employees']['count'], 2)
        self.assertEqual(response.data['bonus_type']['count'], 1)
        self.assertEqual(response.data['payperiods']['count'], 1)

    def test_fetch_all_requires_company(self):
        response = self.client.get(f'{BONUS_RECORDS}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_all_and_filters(self):
        self.create_record()
        self.create_record(employee=self.approver, status='APPROVED', bonus_date=date(2025, 3, 1))
        url = f'{BONUS_RECORDS}fetch-all/?company_id={self.company.id}'

        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(self.client.get(f'{url}&status=PENDING').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&employee_id={self.approver.employee_id}').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&bonus_date_from=2025-02-01').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&search=John').data['count'], 1)
        self.assertEqual(self.client.get(f'{url}&bonus_type_id={self.bonus_type.id}').data['count'], 2)

    def test_list_handles_missing_pay_period(self):
        self.create_record(pay_period=None)
        response = self.client.get(f'{BONUS_RECORDS}fetch-all/?company_id={self.company.id}')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIsNone(response.data['results'][0]['pay_period_name'])

    def test_details(self):
        record = self.create_record(pay_period=self.pay_period)
        response = self.client.get(f'{BONUS_RECORDS}{record.id}/details/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['employee_details']['employee_id'], self.employee.employee_id)
        self.assertEqual(response.data['bonus_type_details']['bonus_code'], 'ANNUAL')
        self.assertEqual(response.data['pay_period_details']['start_date'], '2025-01-01')
        self.assertEqual(Decimal(response.data['calculated_amount']), Decimal('5000'))
        self.assertEqual(response.data['approved_by_details'], {})

    def test_calculate_amount(self):
        response = self.client.get(
            f'{BONUS_RECORDS}calculate-amount/?employee_id={self.employee.employee_id}'
            f'&bonus_type_id={self.bonus_type.id}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(Decimal(response.data['calculated_amount']), Decimal('5000'))

    def test_calculate_amount_percentage_without_salary(self):
        percentage = BonusType.objects.create(
            company=self.company, bonus_name='Eid Bonus', bonus_code='EID',
            calculation_type='PERCENTAGE', percentage=Decimal('50')
        )
        response = self.client.get(
            f'{BONUS_RECORDS}calculate-amount/?employee_id={self.employee.employee_id}'
            f'&bonus_type_id={percentage.id}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIsNone(response.data['calculated_amount'])
        self.assertIsNone(response.data['breakdown']['salary'])

    def test_calculate_amount_validation(self):
        missing = self.client.get(f'{BONUS_RECORDS}calculate-amount/')
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)

        cross_company = self.client.get(
            f'{BONUS_RECORDS}calculate-amount/?employee_id={self.employee.employee_id}'
            f'&bonus_type_id={self.other_company_bonus_type.id}'
        )
        self.assertEqual(cross_company.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_starts_pending_and_ignores_status(self):
        response = self.client.post(
            f'{BONUS_RECORDS}create/', self.create_payload(status='APPROVED'), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['status'], 'PENDING')
        self.assertEqual(BonusRecord.objects.get(pk=response.data['id']).status, 'PENDING')

        log = CRUDLog.objects.last()
        self.assertEqual((log.action, log.model_name), ('CREATE', 'BonusRecord'))

    def test_bonus_amount_is_required(self):
        missing = self.create_payload()
        del missing['bonus_amount']
        for label, payload in {
            'blank': self.create_payload(bonus_amount=''),
            'null': self.create_payload(bonus_amount=None),
            'missing': missing,
        }.items():
            response = self.client.post(f'{BONUS_RECORDS}create/', payload, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, label)
            self.assertIn('Bonus amount is required', str(response.data), label)
        self.assertFalse(BonusRecord.objects.exists())

    def test_update_cannot_clear_bonus_amount(self):
        record = self.create_record(bonus_amount=Decimal('100'))
        response = self.client.patch(
            f'{BONUS_RECORDS}{record.id}/update/', {'bonus_amount': ''}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_calculated_amount_ignores_the_entered_amount(self):
        response = self.client.post(f'{BONUS_RECORDS}create/', self.create_payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Decimal(response.data['bonus_amount']), Decimal('3000'))
        self.assertEqual(Decimal(response.data['calculated_amount']), Decimal('5000'))
        # Payroll pays what the user entered.
        self.assertEqual(BonusRecord.objects.get(pk=response.data['id']).get_bonus_amount(), Decimal('3000'))

    def test_percentage_bonus_is_calculated_from_salary(self):
        structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard', base_salary=Decimal('40000')
        )
        EmployeeSalaryStructure.objects.create(
            employee=self.employee, salary_structure=structure, effective_from=date(2024, 1, 1)
        )
        percentage = BonusType.objects.create(
            company=self.company, bonus_name='Eid Bonus', bonus_code='EID',
            calculation_type='PERCENTAGE', percentage=Decimal('50')
        )
        preview = self.client.get(
            f'{BONUS_RECORDS}calculate-amount/?employee_id={self.employee.employee_id}'
            f'&bonus_type_id={percentage.id}'
        )
        self.assertEqual(Decimal(preview.data['calculated_amount']), Decimal('20000'))
        salary = preview.data['breakdown']['salary']
        self.assertEqual(salary['salary_structure_name'], 'Standard')
        self.assertEqual(salary['salary_basis'], 'BASE_SALARY')
        self.assertFalse(salary['is_custom'])
        self.assertEqual(Decimal(salary['monthly_salary']), Decimal('40000'))
        bonus_type = preview.data['breakdown']['bonus_type']
        self.assertEqual(bonus_type['calculation_type'], 'PERCENTAGE')
        self.assertEqual(Decimal(bonus_type['percentage']), Decimal('50'))

        response = self.client.post(
            f'{BONUS_RECORDS}create/',
            self.create_payload(bonus_type=percentage.id, bonus_amount='18000'), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Decimal(response.data['bonus_amount']), Decimal('18000'))
        self.assertEqual(Decimal(response.data['calculated_amount']), Decimal('20000'))

    def test_create_validation(self):
        cases = {
            'non-positive amount': self.create_payload(bonus_amount='0'),
            'cross-company bonus type': self.create_payload(bonus_type=self.other_company_bonus_type.id),
            'missing date': self.create_payload(bonus_date=None),
            'blank pay period': self.create_payload(pay_period=''),
            'null pay period': self.create_payload(pay_period=None),
        }
        no_period = self.create_payload()
        del no_period['pay_period']
        cases['missing pay period'] = no_period
        other_period = PayPeriod.objects.create(
            company=self.company2, period_name='Other Jan', start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31), payment_date=date(2025, 2, 5), status='OPEN'
        )
        cases['cross-company pay period'] = self.create_payload(pay_period=other_period.id)
        self.bonus_type.is_active = False
        self.bonus_type.save()
        cases['inactive bonus type'] = self.create_payload()

        for label, payload in cases.items():
            response = self.client.post(f'{BONUS_RECORDS}create/', payload, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, label)
        self.assertFalse(BonusRecord.objects.exists())

    def test_update_pending(self):
        record = self.create_record()
        response = self.client.patch(
            f'{BONUS_RECORDS}{record.id}/update/',
            {'bonus_amount': '700', 'employee': self.approver.employee_id}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.bonus_amount, Decimal('700'))
        self.assertEqual(record.employee_id, self.employee.employee_id)  # employee is fixed

        log = CRUDLog.objects.last()
        self.assertEqual((log.action, log.model_name), ('UPDATE', 'BonusRecord'))

    def test_update_cannot_clear_or_omit_pay_period(self):
        record = self.create_record()
        response = self.client.patch(
            f'{BONUS_RECORDS}{record.id}/update/', {'pay_period': ''}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        legacy = self.create_record(pay_period=None, bonus_type=BonusType.objects.create(
            company=self.company, bonus_name='Legacy', bonus_code='LEGACY',
            calculation_type='FIXED', default_amount=Decimal('10')
        ))
        response = self.client.patch(
            f'{BONUS_RECORDS}{legacy.id}/update/', {'bonus_amount': '20'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Pay period is required', str(response.data))

    def test_one_bonus_of_a_type_per_employee_per_period(self):
        self.create_record()
        duplicate = self.client.post(f'{BONUS_RECORDS}create/', self.create_payload(), format='json')
        self.assertEqual(duplicate.status_code, status.HTTP_400_BAD_REQUEST)

        other_type = BonusType.objects.create(
            company=self.company, bonus_name='Eid Bonus', bonus_code='EID',
            calculation_type='FIXED', default_amount=Decimal('100')
        )
        response = self.client.post(
            f'{BONUS_RECORDS}create/', self.create_payload(bonus_type=other_type.id), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        other_period = PayPeriod.objects.create(
            company=self.company, period_name='February 2025', start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28), payment_date=date(2025, 3, 5), status='OPEN'
        )
        response = self.client.post(
            f'{BONUS_RECORDS}create/', self.create_payload(pay_period=other_period.id), format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        # Moving the EID bonus onto the ANNUAL type collides with the existing ANNUAL one.
        eid = BonusRecord.objects.get(bonus_type=other_type)
        response = self.client.patch(
            f'{BONUS_RECORDS}{eid.id}/update/', {'bonus_type': self.bonus_type.id}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejected_bonus_does_not_block_a_new_one(self):
        self.create_record(status='REJECTED')
        response = self.client.post(f'{BONUS_RECORDS}create/', self.create_payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.notification_service')
    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.ManagePermission.get_users_with_permission')
    def test_create_notifies_approvers_including_creator(self, get_users, notifications):
        decider = User.objects.create_user(username='decider', password='x')
        get_users.return_value = {decider, self.user}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f'{BONUS_RECORDS}create/', self.create_payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(get_users.call_args.kwargs['company_id'], self.company.id)
        sent_to = notifications.send_to_multiple_users.call_args.kwargs['users']
        self.assertEqual(sent_to, {decider, self.user})

    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.notification_service')
    def test_failed_create_notifies_nobody(self, notifications):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f'{BONUS_RECORDS}create/', self.create_payload(bonus_amount='0'), format='json'
            )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        notifications.create_notification.assert_not_called()

    def test_update_refuses_cross_company_bonus_type(self):
        record = self.create_record()
        response = self.client.patch(
            f'{BONUS_RECORDS}{record.id}/update/',
            {'bonus_type': self.other_company_bonus_type.id}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_refused_unless_pending(self):
        for record_status in ('APPROVED', 'REJECTED', 'PAID'):
            record = self.create_record(status=record_status)
            response = self.client.patch(
                f'{BONUS_RECORDS}{record.id}/update/', {'bonus_amount': '1'}, format='json'
            )
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, record_status)

    def test_delete_pending(self):
        record = self.create_record()
        response = self.client.delete(f'{BONUS_RECORDS}{record.id}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(BonusRecord.objects.filter(pk=record.id).exists())

    def test_delete_refused_unless_pending(self):
        for record_status in ('APPROVED', 'REJECTED', 'PAID'):
            record = self.create_record(status=record_status)
            response = self.client.delete(f'{BONUS_RECORDS}{record.id}/delete/')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, record_status)
            self.assertTrue(BonusRecord.objects.filter(pk=record.id).exists())

    def test_approve(self):
        record = self.create_record(remarks='Original')
        response = self.client.post(
            f'{BONUS_RECORDS}{record.id}/approve/', {'remarks': 'Approved by HR'}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['status'], 'APPROVED')
        self.assertEqual(response.data['approved_by_details']['employee_id'], self.approver.employee_id)

        record.refresh_from_db()
        self.assertEqual(record.status, 'APPROVED')
        self.assertEqual(record.approved_by_id, self.approver.employee_id)
        self.assertIsNotNone(record.approved_at)
        self.assertEqual(record.remarks, 'Approved by HR')

        log = CRUDLog.objects.last()
        self.assertEqual(log.changes['status'], {'old': 'PENDING', 'new': 'APPROVED'})

    def test_reject_without_remarks_keeps_existing_remarks(self):
        record = self.create_record(remarks='Original')
        response = self.client.post(f'{BONUS_RECORDS}{record.id}/reject/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.status, 'REJECTED')
        self.assertEqual(record.remarks, 'Original')

    def test_approve_and_reject_only_pending(self):
        for record_status in ('APPROVED', 'REJECTED', 'PAID'):
            record = self.create_record(status=record_status)
            for decision in ('approve', 'reject'):
                response = self.client.post(f'{BONUS_RECORDS}{record.id}/{decision}/', {}, format='json')
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, (record_status, decision))
            record.refresh_from_db()
            self.assertEqual(record.status, record_status)

    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.notification_service')
    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.ManagePermission.get_users_with_permission')
    def test_approve_notifies_payers_including_approver(self, get_users, notifications):
        payer = User.objects.create_user(username='payer', password='x')
        get_users.return_value = {payer, self.user}
        record = self.create_record()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f'{BONUS_RECORDS}{record.id}/approve/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        # Only the mark-as-paid grant is asked for, not the approve/reject one.
        permissions_sql = str(get_users.call_args.args[0].query)
        self.assertIn('mark-as-pay', permissions_sql)
        self.assertNotIn('approve', permissions_sql)
        self.assertEqual(get_users.call_args.kwargs['company_id'], self.company.id)
        self.assertEqual(notifications.send_to_multiple_users.call_args.kwargs['users'], {payer, self.user})

    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.notification_service')
    def test_reject_notifies_nobody(self, notifications):
        record = self.create_record()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f'{BONUS_RECORDS}{record.id}/reject/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        notifications.create_notification.assert_not_called()

    def test_bulk_approve_reports_each_record(self):
        pending = self.create_record()
        other_type = BonusType.objects.create(
            company=self.company, bonus_name='Eid Bonus', bonus_code='EID',
            calculation_type='FIXED', default_amount=Decimal('100')
        )
        second = self.create_record(bonus_type=other_type)
        paid = self.create_record(status='PAID', bonus_type=other_type, pay_period=None)
        response = self.client.post(
            f'{BONUS_RECORDS}bulk-action/',
            {'action': 'approve', 'bonus_record_ids': [pending.id, second.id, paid.id, pending.id, 999999],
             'remarks': 'Bulk approved'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual((response.data['total'], response.data['succeeded'], response.data['failed']), (4, 2, 2))
        outcome = {result['bonus_record_id']: result['success'] for result in response.data['results']}
        self.assertEqual(outcome, {pending.id: True, second.id: True, paid.id: False, 999999: False})
        for record in (pending, second):
            record.refresh_from_db()
            self.assertEqual((record.status, record.remarks), ('APPROVED', 'Bulk approved'))
        paid.refresh_from_db()
        self.assertEqual(paid.status, 'PAID')

    def test_bulk_reject(self):
        record = self.create_record()
        response = self.client.post(
            f'{BONUS_RECORDS}bulk-action/', {'action': 'reject', 'bonus_record_ids': [record.id]}, format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.status, 'REJECTED')

    def test_bulk_action_validates_body(self):
        for body in ({'action': 'delete', 'bonus_record_ids': [1]}, {'action': 'approve', 'bonus_record_ids': []}):
            response = self.client.post(f'{BONUS_RECORDS}bulk-action/', body, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, body)

    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.notification_service')
    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.ManagePermission.get_users_with_permission')
    def test_bulk_approve_sends_one_notification_per_company(self, get_users, notifications):
        get_users.return_value = {User.objects.create_user(username='payer', password='x')}
        other_type = BonusType.objects.create(
            company=self.company, bonus_name='Eid Bonus', bonus_code='EID',
            calculation_type='FIXED', default_amount=Decimal('100')
        )
        ids = [self.create_record().id, self.create_record(bonus_type=other_type).id]
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f'{BONUS_RECORDS}bulk-action/', {'action': 'approve', 'bonus_record_ids': ids}, format='json'
            )
        self.assertEqual(response.data['succeeded'], 2, response.data)
        notifications.create_notification.assert_called_once()
        self.assertTrue(notifications.create_notification.call_args.kwargs['title'].startswith('2 bonuses'))

    def test_mark_as_paid(self):
        pending = self.create_record()
        response = self.client.post(f'{BONUS_RECORDS}{pending.id}/mark-as-paid/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        approved = self.create_record(status='APPROVED')
        response = self.client.post(f'{BONUS_RECORDS}{approved.id}/mark-as-paid/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        approved.refresh_from_db()
        self.assertEqual(approved.status, 'PAID')

    def test_bulk_template_and_options(self):
        template = self.client.get(f'{BONUS_RECORDS}bulk/template/excel/?company_id={self.company.id}')
        self.assertEqual(template.status_code, status.HTTP_200_OK)
        options = self.client.get(f'{BONUS_RECORDS}bulk/options/?company_id={self.company.id}')
        self.assertEqual(options.status_code, status.HTTP_200_OK)


class BonusRecordDetailFlagsTests(BonusFixtureMixin, TestCase):
    """can_* flags depend on both the record's status and the caller's bonus-records permissions."""

    def setUp(self):
        self.create_fixtures()
        self.user = User.objects.create_user(username='hr', password='x')

    def flags(self, record, granted=()):
        request = SimpleNamespace(user=self.user)
        with patch(
            'manage_permissions.manage_permission_decorators.check_user_permission',
            side_effect=lambda user, feature, action, company_id=None: (
                feature == 'bonus-records' and action in granted
            ),
        ):
            data = BonusRecordDetailSerializer(record, context={'request': request}).data
        return {key: value for key, value in data.items() if key.startswith('can_')}

    def test_pending_with_all_permissions(self):
        flags = self.flags(self.create_record(), granted=('update', 'delete', 'approve', 'reject'))
        self.assertEqual(flags, {
            'can_edit': True, 'can_delete': True, 'can_approve': True,
            'can_reject': True, 'can_mark_as_paid': False,
        })

    def test_pending_without_permissions(self):
        flags = self.flags(self.create_record())
        self.assertFalse(any(flags.values()))

    def test_approve_and_reject_follow_their_own_permission(self):
        flags = self.flags(self.create_record(), granted=('approve',))
        self.assertTrue(flags['can_approve'])
        self.assertFalse(flags['can_reject'])

    def test_approved(self):
        flags = self.flags(
            self.create_record(status='APPROVED'), granted=('update', 'delete', 'approve', 'reject', 'mark-as-pay')
        )
        self.assertEqual(flags, {
            'can_edit': False, 'can_delete': False, 'can_approve': False,
            'can_reject': False, 'can_mark_as_paid': True,
        })

    def test_mark_as_paid_needs_its_own_permission(self):
        flags = self.flags(self.create_record(status='APPROVED'), granted=('update',))
        self.assertFalse(flags['can_mark_as_paid'])

    def test_rejected_allows_nothing(self):
        flags = self.flags(
            self.create_record(status='REJECTED'), granted=('update', 'delete', 'approve', 'reject', 'mark-as-pay')
        )
        self.assertFalse(any(flags.values()))

    def test_no_request_in_context(self):
        data = BonusRecordDetailSerializer(self.create_record()).data
        self.assertFalse(data['can_approve'])

    def test_superuser_gets_every_status_allowed_action(self):
        self.user.is_superuser = True
        flags = self.flags(self.create_record())
        self.assertTrue(flags['can_approve'] and flags['can_reject'] and flags['can_edit'])


class BonusRecordBulkSpecTests(BonusFixtureMixin, TestCase):

    def setUp(self):
        self.create_fixtures()
        self.user = User.objects.create_superuser(username='bulkuser', password='x', email='b@example.com')
        self.job = BulkUploadJob.objects.create(
            feature=bonus_record_bulk_spec.feature, spec_key=bonus_record_bulk_spec.key,
            kind=BulkJobKind.UPLOAD, upload_format='xlsx', company=self.company,
            original_filename='bonuses.xlsx', status=BulkJobStatus.COMMITTING,
            requested_by_username=self.user.username,
        )
        self.ctx = build_context(self.job)

    def row(self, **overrides):
        row = {
            'employee_id': self.employee.employee_id,
            'bonus_type': 'ANNUAL',
            'bonus_amount': Decimal('1500'),
            'bonus_date': date(2025, 1, 15),
            'pay_period': 'January 2025',
            'remarks': 'Bulk',
        }
        row.update(overrides)
        return row

    def validate(self, row):
        errors = RowErrors()
        bonus_record_bulk_spec.validate_row(self.ctx, row, errors)
        return [error['field'] for error in errors]

    def test_valid_row_passes_and_is_canonicalised(self):
        row = self.row(employee_id=self.employee.employee_id.lower(), bonus_type='annual', pay_period='january 2025')
        self.assertEqual(self.validate(row), [])
        self.assertEqual(row['employee_id'], self.employee.employee_id)
        self.assertEqual(row['bonus_type'], 'ANNUAL')
        self.assertEqual(row['pay_period'], 'January 2025')

    def test_optional_columns_may_be_blank(self):
        self.assertEqual(self.validate(self.row(remarks=None)), [])

    def test_bonus_amount_is_required(self):
        self.assertTrue(bonus_record_bulk_spec.column('bonus_amount').required)
        self.assertIn('bonus_amount', self.validate(self.row(bonus_amount=None)))

    def test_pay_period_is_required(self):
        self.assertIn('pay_period', self.validate(self.row(pay_period=None)))

    def test_duplicate_of_existing_record_is_rejected(self):
        self.create_record()
        self.assertIn('bonus_type', self.validate(self.row()))

    def test_in_file_duplicates_are_keyed_on_pay_period(self):
        self.assertIn(('employee_id', 'bonus_type', 'pay_period'), bonus_record_bulk_spec.unique_within_file)

    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.notification_service')
    @patch('service_payroll.utils.utils_bonuses.utils_bonus_record.ManagePermission.get_users_with_permission')
    def test_after_commit_sends_one_notification_including_uploader(self, get_users, notifications):
        decider = User.objects.create_user(username='decider', password='x')
        get_users.return_value = {decider, self.user}
        with self.captureOnCommitCallbacks(execute=True):
            bonus_record_bulk_spec.after_commit(self.ctx, [{'id': '1'}, {'id': '2'}])
        notifications.create_notification.assert_called_once()
        self.assertIn('2 bonus records', notifications.create_notification.call_args.kwargs['title'])
        self.assertEqual(notifications.send_to_multiple_users.call_args.kwargs['users'], {decider, self.user})

    def test_unknown_lookups_are_rejected(self):
        self.assertIn('employee_id', self.validate(self.row(employee_id='NOPE')))
        self.assertIn('bonus_type', self.validate(self.row(bonus_type='NOPE')))
        self.assertIn('pay_period', self.validate(self.row(pay_period='NOPE')))

    def test_other_company_bonus_type_is_unknown(self):
        self.assertIn('bonus_type', self.validate(self.row(bonus_type='OTHER')))

    def test_non_positive_amount_is_rejected(self):
        self.assertIn('bonus_amount', self.validate(self.row(bonus_amount=Decimal('0'))))

    def test_inactive_bonus_type_is_rejected(self):
        self.bonus_type.is_active = False
        self.bonus_type.save()
        self.assertIn('bonus_type', self.validate(self.row()))

    def test_commit_creates_pending_record_and_audits(self):
        instance, label = bonus_record_bulk_spec.commit_row(self.ctx, self.row())
        self.assertEqual(instance.status, 'PENDING')
        self.assertEqual(instance.pay_period_id, self.pay_period.id)
        self.assertEqual(instance.bonus_amount, Decimal('1500'))
        self.assertEqual(label, f'{self.employee.employee_id} — ANNUAL')

        log = CRUDLog.objects.filter(
            model_name='BonusRecord', record_id=str(instance.pk), action='CREATE'
        ).get()
        self.assertIn(str(self.job.pk), log.operation)

    def test_commit_refuses_unknown_employee(self):
        with self.assertRaises(ValueError):
            bonus_record_bulk_spec.commit_row(self.ctx, self.row(employee_id='NOPE'))
        self.assertFalse(BonusRecord.objects.exists())

    # ── Excel template: salary and auto-filled bonus amount ─────────────────

    def template(self):
        from io import BytesIO

        from openpyxl import load_workbook

        from bulk_operations.templates_engine.xlsx_builder import build_xlsx_template

        return load_workbook(BytesIO(build_xlsx_template(bonus_record_bulk_spec, self.ctx)))

    def test_template_ships_salaries_and_bonus_type_rules(self):
        structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard', base_salary=Decimal('40000'),
        )
        EmployeeSalaryStructure.objects.create(
            employee=self.employee, salary_structure=structure, effective_from=date(2024, 1, 1),
        )
        workbook = self.template()

        employees = {row[1]: row for row in workbook['Ref - Employees'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(employees[self.employee.employee_id][3], '40000.00')
        self.assertIsNone(employees[self.approver.employee_id][3])  # no salary structure

        bonus_types = {row[1]: row for row in workbook['Ref - Bonus Types'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(bonus_types['ANNUAL'][3:], ('FIXED', None, '5000.00'))

    def test_template_salary_is_locked_and_bonus_amount_is_an_editable_default(self):
        sheet = self.template()['Template']
        headers = [cell.value for cell in sheet[4]]
        self.assertEqual(headers[:4], ['Employee ID *', 'Salary', 'Bonus Type Code *', 'Bonus Amount *'])

        salary, amount = sheet['B5'], sheet['D5']
        self.assertIn('VLOOKUP(A5', salary.value)
        self.assertIn('"PERCENTAGE"', amount.value)
        self.assertIn('VLOOKUP(C5', amount.value)

        guarded = {
            str(cell_range)
            for dv in sheet.data_validations.dataValidation if dv.formula1 == 'FALSE()'
            for cell_range in dv.sqref.ranges
        }
        self.assertIn('B5:B1000', guarded)  # salary: read-only
        self.assertFalse(any(r.startswith('D5') for r in guarded))  # bonus amount: editable

    def test_salary_column_is_not_read_back(self):
        self.assertFalse(bonus_record_bulk_spec.column('salary').is_input)
