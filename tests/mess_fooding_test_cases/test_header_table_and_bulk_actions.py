"""
The Mess Fooding Management table's money columns, and bulk submit / finalize.

Bulk actions run each header on its own: one that cannot move is reported and the rest still
move, and a header outside the caller's scope is reported as not found rather than touched.
"""
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from mess_fooding.models import MessFoodingHeader, MessFoodingPayrollCollection
from service_payroll.models import PayrollRun

from .base import HEADERS, MessFoodingTestBase


class HeaderTableTotalsTest(MessFoodingTestBase):

    def rows(self, user=None):
        response = self.api(user or self.root).get(f'{HEADERS}list/', {'company_id': self.alpha.pk})
        self.assertEqual(response.status_code, 200, response.data)
        return {row['pk']: row for row in response.data['results']}

    def test_each_row_carries_its_totals(self):
        self.credit(self.header, '1000', day=1)
        self.credit(self.header, '500', day=2)
        self.debit(self.header, self.cook, '300', day=3)
        self.debit(self.header, self.clerk, '200', day=3)
        run = PayrollRun.objects.create(
            company=self.alpha, pay_period=self.period, run_name='July', status='APPROVED',
        )
        MessFoodingPayrollCollection.objects.create(
            mess_fooding_header=self.header, payroll_run=run,
            amount=Decimal('450'), debited_amount=Decimal('500'), employee_count=2,
        )

        row = self.rows()[self.header.pk]

        self.assertEqual(row['total_disbursed'], '1500.00')
        self.assertEqual(row['total_collectable'], '500.00')
        self.assertEqual(row['total_collected'], '450.00')
        self.assertEqual(row['net_balance'], '1000.00')
        self.assertTrue(row['can_submit'])
        self.assertFalse(row['can_finalize'])

    def test_a_header_with_nothing_shows_zeros(self):
        row = self.rows()[self.annex_header.pk]

        self.assertEqual(
            (row['total_disbursed'], row['total_collectable'], row['total_collected'], row['net_balance']),
            ('0.00', '0.00', '0.00', '0.00'),
        )

    def test_a_pay_period_carries_grand_totals_across_every_page(self):
        self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '300')
        self.credit(self.annex_header, '200')
        self.debit(self.annex_header, self.clerk, '50')
        run = PayrollRun.objects.create(
            company=self.alpha, pay_period=self.period, run_name='July', status='APPROVED',
        )
        MessFoodingPayrollCollection.objects.create(
            mess_fooding_header=self.header, payroll_run=run,
            amount=Decimal('250'), debited_amount=Decimal('300'), employee_count=1,
        )

        response = self.api(self.root).get(f'{HEADERS}list/', {
            'company_id': self.alpha.pk, 'pay_period_id': self.period.pk, 'page_size': 1,
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['totals'], {
            'total_disbursed': '1200.00',
            'total_collectable': '350.00',
            'total_collected': '250.00',
            'net_balance': '850.00',
        })

    def test_no_grand_totals_without_a_pay_period(self):
        response = self.api(self.root).get(f'{HEADERS}list/', {'company_id': self.alpha.pk})

        self.assertNotIn('totals', response.data)

    def test_more_rows_do_not_mean_more_queries(self):
        client = self.api(self.root)
        list_url = f'{HEADERS}list/'
        client.get(list_url, {'company_id': self.alpha.pk})  # warm permission / scope caches

        with CaptureQueriesContext(connection) as two_rows:
            client.get(list_url, {'company_id': self.alpha.pk})
        MessFoodingHeader.objects.create(
            mess_fooding=self.mess_hq,
            pay_period=self.pay_period(self.alpha, 'August 2026',
                                       self.period.start_date.replace(month=8),
                                       self.period.end_date.replace(month=8)),
        )
        with CaptureQueriesContext(connection) as three_rows:
            client.get(list_url, {'company_id': self.alpha.pk})

        self.assertEqual(len(three_rows.captured_queries), len(two_rows.captured_queries))


class BulkHeaderActionTest(MessFoodingTestBase):

    def setUp(self):
        super().setUp()
        for header in (self.header, self.annex_header):
            self.credit(header, '1000')
            self.debit(header, self.cook, '100')

    def bulk(self, verb, ids, user=None, company=None):
        return self.api(user or self.root).post(f'{HEADERS}bulk-{verb}/', {
            'company_id': (company or self.alpha).pk, 'ids': ids,
        }, format='json')

    def status_of(self, header):
        header.refresh_from_db()
        return header.status

    def test_bulk_submit_then_bulk_finalize(self):
        ids = [self.header.pk, self.annex_header.pk]

        submitted = self.bulk('submit', ids)

        self.assertEqual(submitted.status_code, 200, submitted.data)
        self.assertEqual((submitted.data['success_count'], submitted.data['failed_count']), (2, 0))
        self.assertEqual({self.status_of(self.header), self.status_of(self.annex_header)}, {'SUBMITTED'})

        finalized = self.bulk('finalize', ids)

        self.assertEqual(finalized.status_code, 200, finalized.data)
        self.assertEqual(finalized.data['success_count'], 2)
        self.assertEqual({self.status_of(self.header), self.status_of(self.annex_header)}, {'FINALIZED'})

    def test_bulk_submit_sends_one_notification_for_the_batch(self):
        self.bulk('submit', [self.header.pk, self.annex_header.pk])

        self.notifications.send_to_multiple_users.assert_called_once()
        description = self.notifications.create_notification.call_args.kwargs['description']
        self.assertIn('Finalize 2 Mess Fooding Records', description)

    def test_a_header_that_cannot_move_is_reported_and_the_rest_still_move(self):
        empty = MessFoodingHeader.objects.create(
            mess_fooding=self.mess_hq,
            pay_period=self.pay_period(self.alpha, 'August 2026',
                                       self.period.start_date.replace(month=8),
                                       self.period.end_date.replace(month=8)),
        )

        response = self.bulk('submit', [self.header.pk, empty.pk])

        self.assertEqual((response.data['success_count'], response.data['failed_count']), (1, 1))
        failed = next(row for row in response.data['results'] if not row['success'])
        self.assertEqual(failed['id'], empty.pk)
        self.assertIn('No Employees added', failed['message'])
        self.assertEqual(self.status_of(self.header), 'SUBMITTED')
        self.assertEqual(self.status_of(empty), 'DRAFT')

    def test_finalizing_a_draft_is_reported_not_done(self):
        response = self.bulk('finalize', [self.header.pk])

        self.assertEqual(response.data['failed_count'], 1)
        self.assertIn('Cannot finalize', response.data['results'][0]['message'])
        self.assertEqual(self.status_of(self.header), 'DRAFT')

    def test_headers_outside_the_callers_scope_are_not_touched(self):
        """Alice is granted Alpha HQ only; the Annex header is not hers."""
        response = self.bulk('submit', [self.header.pk, self.annex_header.pk], user=self.alice)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['success_count'], response.data['failed_count']), (1, 1))
        self.assertEqual(self.status_of(self.header), 'SUBMITTED')
        self.assertEqual(self.status_of(self.annex_header), 'DRAFT')

    def test_a_header_of_another_company_is_not_touched(self):
        self.credit(self.beta_header, '1000')
        self.debit(self.beta_header, self.outsider, '100')

        response = self.bulk('submit', [self.beta_header.pk])

        self.assertEqual(response.data['failed_count'], 1)
        self.assertEqual(self.status_of(self.beta_header), 'DRAFT')

    def test_bad_requests_are_400(self):
        self.assertEqual(self.bulk('submit', []).status_code, 400)
        self.assertEqual(self.bulk('submit', 'nope').status_code, 400)
        self.assertEqual(
            self.api(self.root).post(f'{HEADERS}bulk-submit/', {'ids': [1]}, format='json').status_code, 400,
        )

    def test_each_action_needs_its_own_permission(self):
        bob = self.user('bob', self.employee(self.alpha, self.alpha_hq))
        self.grant(bob, ('mess-fooding-management', 'view'), ('mess-fooding-management', 'submit'))

        self.assertEqual(self.bulk('finalize', [self.header.pk], user=bob).status_code, 403)
        self.assertEqual(self.bulk('submit', [self.header.pk], user=bob).status_code, 200)
