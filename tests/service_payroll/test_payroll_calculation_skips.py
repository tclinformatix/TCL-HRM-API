"""Skipped employees outlive the calculate response: stored per run, snoozable, dismissable."""
from datetime import timedelta

from django.utils import timezone
from rest_framework import status

from service_payroll.models import PayrollRunCalculationSkip
from service_payroll.utils.utils_payroll.calculation_skips import (
    clear_calculation_skips, skip_message, sync_calculation_skips,
)

from .test_bank_advice import _AdviceFixture

NOT_EMPLOYED = 'was not employed during this pay period'
URL = '/api/service_payroll/payroll-calculation-skips/'


class SyncTests(_AdviceFixture):

    def _skip(self, employee):
        return PayrollRunCalculationSkip.objects.get(payroll_run=self.run, employee=employee)

    def test_message_names_the_employee_and_their_id(self):
        self.assertEqual(
            skip_message(self.ho_employee, NOT_EMPLOYED),
            f'Skipped employee {self.ho_employee.employee_full_name()} (ADV001): {NOT_EMPLOYED}',
        )

    def test_rows_follow_the_latest_calculation(self):
        sync_calculation_skips(self.run, [(self.ho_employee, NOT_EMPLOYED),
                                          (self.site_employee, NOT_EMPLOYED)])
        sync_calculation_skips(self.run, [(self.site_employee, NOT_EMPLOYED)])
        self.assertEqual(
            list(PayrollRunCalculationSkip.objects.filter(payroll_run=self.run)
                 .values_list('employee__employee_id', flat=True)),
            ['ADV002'],
        )

    def test_a_new_calculation_shows_dismissed_skips_again(self):
        sync_calculation_skips(self.run, [(self.ho_employee, NOT_EMPLOYED)])
        PayrollRunCalculationSkip.objects.update(
            dismissal=PayrollRunCalculationSkip.DISMISS_PERMANENT, dismissed_at=timezone.now())

        sync_calculation_skips(self.run, [(self.ho_employee, 'no active salary structure')])
        skip = self._skip(self.ho_employee)
        self.assertEqual(skip.dismissal, '')
        self.assertEqual(skip.reason, 'no active salary structure')

    def test_a_subset_recalculation_clears_the_employees_it_calculated(self):
        sync_calculation_skips(self.run, [(self.ho_employee, NOT_EMPLOYED),
                                          (self.site_employee, NOT_EMPLOYED)])
        clear_calculation_skips(self.run, [self.ho_employee.pk])
        self.assertFalse(PayrollRunCalculationSkip.objects.filter(employee=self.ho_employee).exists())
        self.assertTrue(PayrollRunCalculationSkip.objects.filter(employee=self.site_employee).exists())


class EndpointTests(_AdviceFixture):

    def setUp(self):
        super().setUp()
        sync_calculation_skips(self.run, [(self.ho_employee, NOT_EMPLOYED),
                                          (self.site_employee, NOT_EMPLOYED)])

    def _list(self):
        response = self.client.get(f'{URL}for-run/', {'payroll_run_id': self.run.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    def _dismiss(self, employee, mode):
        skip = PayrollRunCalculationSkip.objects.get(payroll_run=self.run, employee=employee)
        return self.client.post(f'{URL}{skip.pk}/dismiss/', {'mode': mode}, format='json')

    def test_lists_skips_with_full_names(self):
        data = self._list()
        self.assertEqual(data['skip_count'], 2)
        self.assertEqual(data['dismissed_count'], 0)
        self.assertEqual(data['skips'][0]['employee_id'], 'ADV001')
        self.assertEqual(data['skips'][0]['employee_name'], self.ho_employee.employee_full_name())
        self.assertEqual(data['skips'][0]['reason'], NOT_EMPLOYED)

    def test_snooze_hides_for_24_hours(self):
        response = self._dismiss(self.ho_employee, 'snooze')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        data = self._list()
        self.assertEqual([s['employee_id'] for s in data['skips']], ['ADV002'])
        self.assertEqual(data['dismissed_count'], 1)

        PayrollRunCalculationSkip.objects.filter(employee=self.ho_employee).update(
            dismissed_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self._list()['skip_count'], 2)

    def test_dismiss_hides_until_the_next_calculation(self):
        self._dismiss(self.ho_employee, 'dismiss')
        self.assertEqual(self._list()['skip_count'], 1)
        sync_calculation_skips(self.run, [(self.ho_employee, NOT_EMPLOYED),
                                          (self.site_employee, NOT_EMPLOYED)])
        self.assertEqual(self._list()['skip_count'], 2)

    def test_an_unknown_mode_is_refused(self):
        self.assertEqual(self._dismiss(self.ho_employee, 'forever').status_code,
                         status.HTTP_400_BAD_REQUEST)
