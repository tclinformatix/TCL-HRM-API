"""
Disbursement (credited) and collection (debited) entries under a header.

The rules: entries only go into a DRAFT header of an OPEN pay period, on a date inside that
period, once per date (per employee, for collections); and the collections under a header may
never add up to more than what was disbursed to it.
"""
from decimal import Decimal

from mess_fooding.models import MessFoodingCredited, MessFoodingDebited

from .base import CREDITED, DEBITED, MessFoodingTestBase


class DisbursementTest(MessFoodingTestBase):

    def create(self, header=None, amount='1000.00', day=5):
        payload = {'mess_fooding_header': (header or self.header).pk, 'date': self.day(day), 'amount': amount}
        return self.api(self.root).post(f'{CREDITED}create/', payload, format='json')

    def test_create(self):
        response = self.create()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(MessFoodingCredited.objects.get(pk=response.data['pk']).amount, Decimal('1000.00'))

    def test_one_entry_per_header_and_date(self):
        self.create()
        self.assertRejected(self.create(), 'already exists')

    def test_date_must_fall_inside_the_pay_period(self):
        payload = {'mess_fooding_header': self.header.pk, 'date': '2026-08-01', 'amount': '10'}
        response = self.api(self.root).post(f'{CREDITED}create/', payload, format='json')

        self.assertRejected(response, 'not within the pay period')

    def test_pay_period_must_be_open(self):
        self.period.status = 'CLOSED'
        self.period.save(update_fields=['status'])

        self.assertRejected(self.create(), 'is not OPEN')

    def test_header_must_be_a_draft(self):
        for status in ('SUBMITTED', 'FINALIZED', 'COLLECTED'):
            with self.subTest(status=status):
                self.set_status(self.header, status)
                self.assertRejected(self.create(), 'cannot be edited')

    def test_amount_cannot_be_negative(self):
        self.assertRejected(self.create(amount='-1'), 'greater than or equal to 0')

    def test_update_and_delete_only_while_draft(self):
        entry = self.credit(self.header, '500')
        client = self.api(self.root)

        updated = client.patch(f'{CREDITED}{entry.pk}/update/', {'amount': '600'}, format='json')
        self.assertEqual(updated.status_code, 200, updated.data)
        entry.refresh_from_db()
        self.assertEqual(entry.amount, Decimal('600'))

        self.set_status(self.header, 'SUBMITTED')
        self.assertRejected(client.patch(f'{CREDITED}{entry.pk}/update/', {'amount': '700'}, format='json'),
                            'Cannot update')
        self.assertRejected(client.delete(f'{CREDITED}{entry.pk}/delete/'), 'Cannot delete')
        self.assertTrue(MessFoodingCredited.objects.filter(pk=entry.pk).exists())

    def test_update_cannot_move_onto_a_date_already_taken(self):
        self.credit(self.header, '100', day=1)
        second = self.credit(self.header, '100', day=2)

        response = self.api(self.root).patch(f'{CREDITED}{second.pk}/update/', {'date': self.day(1)}, format='json')

        self.assertRejected(response, 'already exists')

    def test_disbursement_cannot_be_cut_below_what_was_already_collected(self):
        """Otherwise the header ends up having collected more than it ever disbursed."""
        entry = self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '800')

        response = self.api(self.root).patch(f'{CREDITED}{entry.pk}/update/', {'amount': '500'}, format='json')

        self.assertGreaterEqual(response.status_code, 400, response.data)
        entry.refresh_from_db()
        self.assertEqual(entry.amount, Decimal('1000'))

    def test_disbursement_cannot_be_deleted_from_under_its_collections(self):
        entry = self.credit(self.header, '1000', day=1)
        spare = self.credit(self.header, '200', day=2)
        self.debit(self.header, self.cook, '900')
        client = self.api(self.root)

        self.assertRejected(client.delete(f'{CREDITED}{entry.pk}/delete/'), 'below what has already been collected')
        self.assertTrue(MessFoodingCredited.objects.filter(pk=entry.pk).exists())
        self.assertEqual(client.delete(f'{CREDITED}{spare.pk}/delete/').status_code, 200)

    def test_list_totals_and_filters(self):
        self.credit(self.header, '1000', day=1)
        self.credit(self.header, '250', day=10)
        self.credit(self.annex_header, '75', day=1)

        response = self.api(self.root).get(f'{CREDITED}list/', {
            'company_id': self.alpha.pk, 'location_id': self.alpha_hq.pk,
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(Decimal(response.data['grand_total_credited']), Decimal('1250'))

        ranged = self.api(self.root).get(f'{CREDITED}list/', {
            'company_id': self.alpha.pk, 'start_date': self.day(5), 'end_date': self.day(31),
        })
        self.assertEqual(ranged.data['count'], 1)


class CollectionTest(MessFoodingTestBase):

    def setUp(self):
        super().setUp()
        self.credit(self.header, '1000')

    def create(self, employee=None, amount='300.00', day=5, header=None):
        payload = {
            'mess_fooding_header': (header or self.header).pk, 'employee': (employee or self.cook).pk,
            'date': self.day(day), 'amount': amount,
        }
        return self.api(self.root).post(f'{DEBITED}create/', payload, format='json')

    def test_create(self):
        response = self.create()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(MessFoodingDebited.objects.get(pk=response.data['pk']).employee, self.cook)

    def test_one_entry_per_employee_header_and_date(self):
        self.create()
        self.assertRejected(self.create(), 'already exists')
        self.assertEqual(self.create(day=6).status_code, 200)
        self.assertEqual(self.create(employee=self.clerk).status_code, 200)

    def test_collections_cannot_exceed_the_disbursement(self):
        self.assertEqual(self.create(amount='600').status_code, 200)

        self.assertRejected(self.create(employee=self.clerk, amount='400.01'), 'Remaining budget: 400')
        self.assertEqual(self.create(employee=self.clerk, amount='400').status_code, 200)

    def test_a_header_with_no_disbursement_accepts_no_collection(self):
        self.assertRejected(self.create(header=self.annex_header, amount='1'), 'exceed')

    def test_update_is_checked_against_the_budget_excluding_itself(self):
        entry = self.debit(self.header, self.cook, '600')
        self.debit(self.header, self.clerk, '300')
        client = self.api(self.root)

        self.assertEqual(
            client.patch(f'{DEBITED}{entry.pk}/update/', {'amount': '700'}, format='json').status_code, 200,
        )
        self.assertRejected(
            client.patch(f'{DEBITED}{entry.pk}/update/', {'amount': '700.01'}, format='json'), 'exceed',
        )

    def test_employee_must_belong_to_the_header_company(self):
        response = self.create(employee=self.outsider)

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertFalse(MessFoodingDebited.objects.filter(employee=self.outsider).exists())

    def test_header_must_be_a_draft(self):
        entry = self.debit(self.header, self.cook, '100')
        self.set_status(self.header, 'SUBMITTED')
        client = self.api(self.root)

        self.assertRejected(self.create(employee=self.clerk), 'cannot be edited')
        self.assertRejected(client.patch(f'{DEBITED}{entry.pk}/update/', {'amount': '1'}, format='json'),
                            'cannot be edited')
        self.assertRejected(client.delete(f'{DEBITED}{entry.pk}/delete/'), 'Cannot delete')

    def test_details_expose_what_the_header_status_allows(self):
        entry = self.debit(self.header, self.cook, '100')
        flags = ('can_submit', 'can_edit', 'can_delete', 'can_finalize')
        expected = {
            'DRAFT': (True, True, True, False),
            'SUBMITTED': (False, False, False, True),
            'FINALIZED': (False, False, False, False),
        }

        for status, values in expected.items():
            with self.subTest(status=status):
                self.set_status(self.header, status)
                response = self.api(self.root).get(f'{DEBITED}{entry.pk}/details/')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(tuple(response.data[flag] for flag in flags), values)

    def test_delete(self):
        entry = self.debit(self.header, self.cook, '100')

        response = self.api(self.root).delete(f'{DEBITED}{entry.pk}/delete/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(MessFoodingDebited.objects.filter(pk=entry.pk).exists())

    def test_list_reports_disbursed_collected_and_page_totals(self):
        self.debit(self.header, self.cook, '300', day=1)
        self.debit(self.header, self.clerk, '200', day=2)

        response = self.api(self.root).get(f'{DEBITED}list/', {
            'company_id': self.alpha.pk, 'mess_fooding_header_id': self.header.pk, 'page_size': 1,
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(Decimal(response.data['grand_total_credited']), Decimal('1000'))
        self.assertEqual(Decimal(response.data['grand_total_debited']), Decimal('500'))
        self.assertEqual(Decimal(response.data['grand_total_collected_by_payroll']), Decimal('0'))
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(Decimal(response.data['total_debited_current_page']),
                         Decimal(response.data['results'][0]['amount']))

    def test_list_filters_by_employee_and_search(self):
        self.debit(self.header, self.cook, '300')
        self.debit(self.header, self.clerk, '200')
        client = self.api(self.root)

        by_employee = client.get(f'{DEBITED}list/', {'company_id': self.alpha.pk, 'employee_id': self.cook.employee_id})
        by_search = client.get(f'{DEBITED}list/', {'company_id': self.alpha.pk, 'search': self.clerk.employee_id})

        self.assertEqual([r['employee_id_display'] for r in by_employee.data['results']], [self.cook.employee_id])
        self.assertEqual([r['employee_id_display'] for r in by_search.data['results']], [self.clerk.employee_id])

    def test_summary_lists_the_disbursements(self):
        response = self.api(self.root).get(f'{DEBITED}summary/', {
            'company_id': self.alpha.pk, 'mess_fooding_header_id': self.header.pk,
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['header_status'], 'Draft')
