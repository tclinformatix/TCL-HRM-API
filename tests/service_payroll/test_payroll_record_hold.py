"""
Salary holds.

HR can stop one employee's salary in one run from being paid. The salary is still
calculated and approved; only disbursement is refused, by every route, until the hold is
released with a note. These cases pin:

* **the lifecycle** — who can be held, one active hold at a time, release needs a note;
* **every route refuses a held salary** — naming a held employee refuses the batch, "pay
  everyone" leaves them out and says so, bank advices never include them, an employee's
  early-collection request is refused;
* **a hold outlives recalculation**, which deletes and rebuilds the records;
* **the run cannot turn PAID** while a held salary is unpaid;
* **permissions** — holding is its own grant on ``payroll-disbursement``, not something
  ``payroll-run-management`` confers.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework import status

from service_payroll.models import PayrollRecord, PayrollRecordHold
from service_payroll.utils.bank_advice_templates import generation

from .test_partial_disbursement import POST, _erp_answer, _PartialFixture

HOLD_URL = '/api/service_payroll/payroll/disbursement/{run}/hold/'
RELEASE_URL = '/api/service_payroll/payroll/disbursement/holds/release/'


class _HoldFixture(_PartialFixture):

    def _hold(self, codes, reason='Clearance form not returned', category='CLEARANCE_PENDING'):
        return self.client.post(HOLD_URL.format(run=self.run.pk),
                                {'employee_ids': codes, 'reason': reason,
                                 'category': category}, format='json')

    def _release(self, hold_ids, note='Clearance received'):
        return self.client.post(RELEASE_URL, {'hold_ids': hold_ids, 'note': note},
                                format='json')

    def _active(self, employee):
        return PayrollRecordHold.objects.filter(
            payroll_run=self.run, employee=employee,
            status=PayrollRecordHold.STATUS_ACTIVE).first()


class HoldLifecycleTests(_HoldFixture):

    def test_holding_a_salary(self):
        response = self._hold(['ADV001'])
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        hold = self._active(self.ho_employee)
        self.assertIsNotNone(hold)
        self.assertEqual(hold.category, 'CLEARANCE_PENDING')
        self.assertEqual(hold.payroll_record, self._record(self.ho_employee))
        self.assertEqual(response.data['holds'][0]['category_display'], 'Clearance pending')

    def test_one_active_hold_per_employee_per_run(self):
        self._hold(['ADV001'])
        response = self._hold(['ADV001'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already on hold', response.data['error'])

    def test_the_database_enforces_it_too(self):
        self._hold(['ADV001'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            PayrollRecordHold.objects.create(
                payroll_run=self.run, employee=self.ho_employee, reason='again')

    def test_a_reason_is_required(self):
        response = self._hold(['ADV001'], reason='  ')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_unknown_category_is_refused(self):
        response = self._hold(['ADV001'], category='VIBES')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_someone_outside_the_run_cannot_be_held(self):
        response = self._hold(['NOPE01'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('no payroll record', response.data['error'])

    def test_a_salary_paid_in_full_cannot_be_held(self):
        self._pay(['ADV001'])
        response = self._hold(['ADV001'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('paid in full', response.data['error'])

    def test_a_part_paid_salary_can_be_held(self):
        self._pay(['ADV001'], {'ADV001': '100'})
        self.assertEqual(self._hold(['ADV001']).status_code, status.HTTP_201_CREATED)

    def test_a_paid_run_cannot_take_a_hold(self):
        self.run.status = 'PAID'
        self.run.save(update_fields=['status'])
        response = self._hold(['ADV002'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_releasing_needs_a_note(self):
        self._hold(['ADV001'])
        hold = self._active(self.ho_employee)
        self.assertEqual(self._release([hold.pk], note='').status_code,
                         status.HTTP_400_BAD_REQUEST)
        self.assertIsNotNone(self._active(self.ho_employee))

    def test_releasing_a_hold(self):
        self._hold(['ADV001'])
        hold = self._active(self.ho_employee)
        response = self._release([hold.pk])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        hold.refresh_from_db()
        self.assertEqual(hold.status, PayrollRecordHold.STATUS_RELEASED)
        self.assertEqual(hold.release_note, 'Clearance received')
        self.assertIsNotNone(hold.released_at)

    def test_a_released_hold_cannot_be_released_again(self):
        self._hold(['ADV001'])
        hold = self._active(self.ho_employee)
        self._release([hold.pk])
        response = self._release([hold.pk])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already been released', response.data['error'])

    def test_bad_hold_ids_are_a_refusal_not_a_crash(self):
        self.assertEqual(self._release(['abc']).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self._release([999999]).status_code, status.HTTP_400_BAD_REQUEST)

    def test_holding_and_releasing_are_audited(self):
        from audit.models import CRUDLog

        before = CRUDLog.objects.count()
        self._hold(['ADV001'])
        self._release([self._active(self.ho_employee).pk])
        self.assertGreaterEqual(CRUDLog.objects.count(), before + 2)

    def test_a_hold_outlives_recalculation(self):
        """Recalculating deletes and rebuilds records; the hold is keyed on run and employee."""
        self._hold(['ADV001'])
        PayrollRecord.objects.filter(payroll_run=self.run, employee=self.ho_employee).delete()
        PayrollRecord.objects.create(payroll_run=self.run, employee=self.ho_employee,
                                     base_salary=Decimal('48500'))
        hold = self._active(self.ho_employee)
        self.assertIsNotNone(hold)
        self.assertIsNone(hold.payroll_record)
        response, post = self._pay(['ADV001'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        post.assert_not_called()


class HeldSalaryIsNeverPaidTests(_HoldFixture):

    def setUp(self):
        super().setUp()
        self._hold(['ADV001'])

    def test_naming_a_held_employee_refuses_the_batch(self):
        response, post = self._pay(['ADV001', 'ADV002'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('ADV001', response.data['error'])
        self.assertIn('on hold', response.data['error'])
        post.assert_not_called()
        self.assertFalse(self._record(self.site_employee).is_paid)

    def test_paying_everyone_leaves_the_held_salary_out_and_says_so(self):
        response, post = self._pay([])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['skipped_on_hold'], ['ADV001'])
        paid = [row['employee_id'] for row in self._rows(post)]
        self.assertNotIn('ADV001', paid)
        self.assertFalse(self._record(self.ho_employee).is_paid)
        self.assertTrue(self._record(self.site_employee).is_paid)

    def test_the_run_cannot_turn_paid_while_a_held_salary_is_unpaid(self):
        self._pay([])
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'APPROVED')

    def test_once_released_the_salary_pays_and_the_run_completes(self):
        self._pay([])
        self._release([self._active(self.ho_employee).pk])
        response, _ = self._pay(['ADV001'])
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'PAID')

    def test_a_disbursement_page_batch_of_only_held_people_is_refused(self):
        """Everyone else paid, only the held salary left: "pay everyone" pays nobody."""
        self._pay(['ADV002', 'ADV003', 'ADV004'])
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(
                f'/api/service_payroll/payroll/disbursement/{self.run.pk}/disburse/',
                {'employee_ids': [], 'payment_date': '2026-07-05'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('on hold', response.data['error'])
        post.assert_not_called()

    def test_the_advice_picker_flags_the_held_salary_as_ineligible(self):
        employees, _, _ = generation.selection_options(self.run)
        row = next(e for e in employees if e['employee_id'] == 'ADV001')
        self.assertIn('ON_HOLD', row['flags'])
        self.assertTrue(row['on_hold'])
        self.assertFalse(row['eligible'])

    def test_a_location_advice_leaves_the_held_salary_off(self):
        advice = generation.generate_advice(
            self.run, company=self.company, bank_name='Trust Bank Ltd',
            location_ids=[self.head_office.pk, self.site.pk])
        self.assertEqual(list(advice.lines.values_list('employee_code', flat=True)),
                         ['ADV002'])

    def test_naming_a_held_employee_on_an_advice_is_refused(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError) as caught:
            generation.generate_advice(
                self.run, company=self.company, bank_name='Trust Bank Ltd',
                employee_ids=['ADV001'], location_ids=None)
        self.assertIn('salary on hold', str(caught.exception))

    def test_an_early_collection_request_is_refused(self):
        from service_payroll.serializers import PayrollPaymentCollectionCreateSerializer
        serializer = PayrollPaymentCollectionCreateSerializer(
            data={'payroll_run': self.run.pk, 'reason': 'Family emergency'},
            context={'request': SimpleNamespace(user=self.user),
                     'employee': self.ho_employee})
        self.assertFalse(serializer.is_valid())
        self.assertIn('on hold', str(serializer.errors))

    def test_the_roster_reports_the_hold(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/disbursement/{self.run.pk}/records/?state=held')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual([r['employee_id'] for r in response.data['results']], ['ADV001'])
        self.assertEqual(response.data['results'][0]['hold']['reason'],
                         'Clearance form not returned')


class HoldPermissionTests(_HoldFixture):
    """Holding is granted on ``payroll-disbursement`` alone."""

    def _user_with(self, *pairs):
        from manage_permissions.models import Action, Feature, Permission, UserPermission

        user = get_user_model().objects.create_user(
            username=f'U{len(pairs)}{"".join(a for _, a in pairs)[:6]}',
            password='pw123456', email=f'u{id(pairs)}@test.com')
        grant = UserPermission.objects.create(user=user)
        for feature_name, action_name in pairs:
            feature, _ = Feature.objects.get_or_create(name=feature_name)
            action, _ = Action.objects.get_or_create(name=action_name)
            permission, _ = Permission.objects.get_or_create(feature=feature, action=action)
            grant.permission.add(permission)
        return user

    def _as(self, user):
        from django.core.cache import cache
        cache.clear()
        self.client.force_authenticate(user=user)

    def test_run_management_does_not_confer_holding(self):
        self._as(self._user_with(('payroll-run-management', 'mark-as-pay'),
                                 ('payroll-run-management', 'view')))
        self.assertEqual(self._hold(['ADV001']).status_code, status.HTTP_403_FORBIDDEN)

    def test_holding_without_release_cannot_release(self):
        self._hold(['ADV001'])
        hold = self._active(self.ho_employee)
        self._as(self._user_with(('payroll-disbursement', 'hold')))
        self.assertEqual(self._release([hold.pk]).status_code, status.HTTP_403_FORBIDDEN)

    def test_no_grant_cannot_hold(self):
        self._as(self._user_with(('payroll-disbursement', 'view')))
        self.assertEqual(self._hold(['ADV001']).status_code, status.HTTP_403_FORBIDDEN)

    def test_the_hold_grant_passes_the_gate(self):
        self._as(self._user_with(('payroll-disbursement', 'hold')))
        self.assertNotEqual(self._hold(['ADV001']).status_code, status.HTTP_403_FORBIDDEN)
