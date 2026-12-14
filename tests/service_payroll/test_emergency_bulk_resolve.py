"""
Emergency Advance & Early Payouts: resolving several records at once from the list.

* ``bulk-resolve/payroll/`` pays records of **one** approved run through one
  ``mark_as_paid`` - one voucher - and is all or nothing;
* ``bulk-resolve/advance/`` raises each record's advance on its own: a refused record is
  reported and left untouched, the rest are raised;
* ``bulk-resolution/`` is what the list acts on: each record's live state.

The fixture's June 2026 run is APPROVED: ADV001 is owed 48,500 and ADV002 92,500. October
2026 has no run yet.
"""

from decimal import Decimal
from unittest import mock

from rest_framework import status

from service_payroll.models import (
    EmergencyAdvancePayout as Record, PayrollRecord, PayrollRecordPayment,
)

from .test_emergency_advance_payout import BASE, SIGNATORY
from .test_emergency_records_rules import _Fixture
from .test_partial_disbursement import POST, _erp_answer

PAYROLL = f'{BASE}bulk-resolve/payroll/'
ADVANCE = f'{BASE}bulk-resolve/advance/'
RESOLUTION = f'{BASE}bulk-resolution/'


class _BulkFixture(_Fixture):

    def _bulk_payroll(self, records, **extra):
        body = {'ids': [r.pk for r in records], 'payment_date': '2026-07-05',
                'disbursement': {'method': 'BANK'}, **extra}
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(PAYROLL, body, format='json')
        return response, post

    def _bulk_advance(self, items, **extra):
        with mock.patch(SIGNATORY):
            return self.client.post(ADVANCE, {'items': items, **extra}, format='json')

    @staticmethod
    def _voucher_rows(post):
        return [row for call in post.call_args_list for row in call.args[0]['employees']]


class BulkPayrollTests(_BulkFixture):

    def test_two_records_of_one_run_are_paid_on_one_voucher(self):
        first = self._record(self.ho_employee, self.period, amount='10000')
        second = self._record(self.site_employee, self.period, amount='92500')

        response, post = self._bulk_payroll([first, second])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(response.data['total'], '102500.00')
        self.assertEqual(post.call_count, 1, 'one voucher for the batch')
        self.assertEqual(sorted((r['employee_id'], r['net_salary']) for r in self._voucher_rows(post)),
                         [('ADV001', '10000.00'), ('ADV002', '92500.00')])
        for record in (first, second):
            record.refresh_from_db()
            self.assertEqual((record.status, record.resolution_route, record.resolution_source),
                             (Record.STATUS_RESOLVED, Record.ROUTE_PAYROLL, Record.SOURCE_RECORD))
        ho = PayrollRecord.objects.get(payroll_run=self.run, employee=self.ho_employee)
        self.assertEqual((ho.amount_paid, ho.is_paid), (Decimal('10000.00'), False))
        self.assertTrue(PayrollRecord.objects.get(payroll_run=self.run, employee=self.site_employee).is_paid)

    def test_one_unpayable_record_pays_nobody(self):
        payable = self._record(self.ho_employee, self.period, amount='10000')
        advance_route = self._record(self.site_employee, self.october, amount='1000')

        response, post = self._bulk_payroll([payable, advance_route])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertEqual([row['id'] for row in response.data['rows']], [advance_route.pk])
        self.assertEqual(post.call_count, 0)
        self.assertFalse(PayrollRecordPayment.objects.exists())
        payable.refresh_from_db()
        self.assertEqual(payable.status, Record.STATUS_UNRESOLVED)

    def test_records_of_two_runs_are_refused(self):
        june = self._record(self.ho_employee, self.period, amount='10000')
        october_run = self._calculated_october_run(self.site_employee, run_status='APPROVED')
        PayrollRecord.objects.filter(payroll_run=october_run).update(
            net_salary=Decimal('40000.00'), gross_salary=Decimal('40000.00'))
        october = self._record(self.site_employee, self.october, amount='5000')
        self.assertEqual(self.client.get(f'{BASE}{october.pk}/resolution/').data['next_action']['key'],
                         'PAY_FROM_PAYROLL')

        response, post = self._bulk_payroll([june, october])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('more than one payroll run', response.data['error'])
        self.assertEqual(post.call_count, 0)

    def test_a_part_amount_from_the_window_is_paid(self):
        first = self._record(self.ho_employee, self.period, amount='10000')
        second = self._record(self.site_employee, self.period, amount='92500')

        response, _ = self._bulk_payroll([first, second], amounts={'ADV002': '50000'})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        site = PayrollRecord.objects.get(payroll_run=self.run, employee=self.site_employee)
        self.assertEqual((site.amount_paid, site.is_paid), (Decimal('50000.00'), False))

    def test_a_confirmed_excess_is_raised_as_an_advance(self):
        excess_record = self._record(self.ho_employee, self.period, amount='60000',
                                     acknowledge_over_cap=True)
        plain = self._record(self.site_employee, self.period, amount='92500')

        response, post = self._bulk_payroll([excess_record, plain], amounts={'ADV001': '60000'})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(post.call_count, 1)
        excess_record.refresh_from_db()
        self.assertEqual(excess_record.status, Record.STATUS_IN_PROGRESS)
        self.assertEqual(excess_record.excess_advance.advance_amount, Decimal('11500.00'))
        plain.refresh_from_db()
        self.assertEqual(plain.status, Record.STATUS_RESOLVED)

    def test_the_single_resolve_still_works(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        response, post = self._resolve_payroll(record)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(post.call_count, 1)
        record.refresh_from_db()
        self.assertEqual(record.resolution_source, Record.SOURCE_RECORD)


class BulkAdvanceTests(_BulkFixture):

    def _advance_record(self, employee):
        cap = self._cap(employee, self.october)
        return self._record(employee, self.october, amount=str(min(Decimal('5000'), cap)))

    def test_each_record_is_raised_or_reported_on_its_own(self):
        ok = self._advance_record(self.ho_employee)
        refused = self._advance_record(self.site_employee)
        # Nothing can recover the second one's advance any more.
        with mock.patch('service_payroll.utils.utils_emergency_advance_payout.rules.recovery_period_from',
                        side_effect=lambda period, employee, **kw:
                        None if employee.pk == self.site_employee.pk else period):
            response = self._bulk_advance([{'id': ok.pk}, {'id': refused.pk}])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual((response.data['raised'], response.data['failed']), (1, 1))
        by_id = {row['id']: row for row in response.data['results']}
        self.assertTrue(by_id[ok.pk]['ok'])
        self.assertFalse(by_id[refused.pk]['ok'])
        self.assertIn('can recover', by_id[refused.pk]['error'])
        ok.refresh_from_db()
        self.assertEqual((ok.status, ok.salary_advance.status), (Record.STATUS_IN_PROGRESS, 'APPROVED'))
        refused.refresh_from_db()
        self.assertEqual(refused.status, Record.STATUS_UNRESOLVED)
        self.assertIsNone(refused.salary_advance)

    def test_an_amount_and_shared_remarks_are_used(self):
        record = self._advance_record(self.ho_employee)
        response = self._bulk_advance([{'id': record.pk, 'amount': '1200'}], remarks='Batch')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual((record.salary_advance.advance_amount, record.salary_advance.remarks),
                         (Decimal('1200.00'), 'Batch'))

    def test_a_payroll_route_record_is_reported(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        response = self._bulk_advance([record.pk])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertFalse(response.data['results'][0]['ok'])

    def test_no_items_is_refused(self):
        self.assertEqual(self._bulk_advance([]).status_code, status.HTTP_400_BAD_REQUEST)


class BulkResolutionTests(_BulkFixture):

    def test_each_record_comes_with_its_live_state(self):
        payroll = self._record(self.ho_employee, self.period, amount='10000')
        advance = self._record(self.site_employee, self.october, amount='1000')
        response = self.client.get(RESOLUTION, {'company_id': self.company.pk,
                                                'ids': f'{payroll.pk},{advance.pk},999999'})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        keys = {row['id']: row['resolution']['next_action']['key'] for row in response.data['results']}
        self.assertEqual(keys, {payroll.pk: 'PAY_FROM_PAYROLL', advance.pk: 'START_ADVANCE'})
        self.assertEqual(response.data['missing'], [999999])

    def test_another_company_sees_nothing(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        response = self.client.get(RESOLUTION, {'company_id': self.company.pk + 1000, 'ids': str(record.pk)})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['results'], [])

    def test_too_many_ids_are_refused(self):
        response = self.client.get(RESOLUTION, {'ids': ','.join(str(i) for i in range(1, 102))})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
