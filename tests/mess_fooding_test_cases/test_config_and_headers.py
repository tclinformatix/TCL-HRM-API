"""
Mess fooding configuration (company x location) and headers (mess x pay period).

Pins the uniqueness rules on both, the DRAFT -> SUBMITTED -> FINALIZED lifecycle, and that
only a DRAFT header can be edited or deleted.
"""
from mess_fooding.models import (
    MessFooding, MessFoodingCredited, MessFoodingDebited, MessFoodingHeader,
)

from .base import CONFIG, DEBITED, HEADERS, MessFoodingTestBase


class MessFoodingConfigTest(MessFoodingTestBase):

    def test_list_requires_a_company(self):
        response = self.api(self.root).get(f'{CONFIG}list/')
        self.assertRejected(response, 'Company ID is required')

    def test_list_returns_the_company_messes_only(self):
        response = self.api(self.root).get(f'{CONFIG}list/', {'company_id': self.alpha.pk})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            {row['pk'] for row in response.data['results']},
            {self.mess_hq.pk, self.mess_annex.pk},
        )

    def test_list_filters_by_location_and_search(self):
        client = self.api(self.root)

        by_location = client.get(f'{CONFIG}list/', {'company_id': self.alpha.pk, 'location_id': self.alpha_annex.pk})
        by_search = client.get(f'{CONFIG}list/', {'company_id': self.alpha.pk, 'search': 'annex'})

        self.assertEqual([r['pk'] for r in by_location.data['results']], [self.mess_annex.pk])
        self.assertEqual([r['pk'] for r in by_search.data['results']], [self.mess_annex.pk])

    def test_details(self):
        response = self.api(self.root).get(f'{CONFIG}{self.mess_hq.pk}/details/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['company_information']['id'], self.alpha.pk)
        self.assertEqual(response.data['location_information']['id'], self.alpha_hq.pk)

    def test_create(self):
        MessFoodingHeader.objects.filter(mess_fooding=self.mess_annex).delete()
        self.mess_annex.delete()

        response = self.api(self.root).post(
            f'{CONFIG}create/', {'company': self.alpha.pk, 'location': self.alpha_annex.pk}, format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(MessFooding.objects.filter(company=self.alpha, location=self.alpha_annex).exists())

    def test_a_company_location_pair_has_one_mess(self):
        response = self.api(self.root).post(
            f'{CONFIG}create/', {'company': self.alpha.pk, 'location': self.alpha_hq.pk}, format='json',
        )

        self.assertRejected(response, 'already exists')
        self.assertEqual(MessFooding.objects.filter(company=self.alpha, location=self.alpha_hq).count(), 1)

    def test_location_must_belong_to_the_company(self):
        response = self.api(self.root).post(
            f'{CONFIG}create/', {'company': self.alpha.pk, 'location': self.beta_hq.pk}, format='json',
        )

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertFalse(MessFooding.objects.filter(company=self.alpha, location=self.beta_hq).exists())

    def test_update_cannot_move_a_mess_onto_an_existing_pair(self):
        """Partial update sending only ``location`` must still hit the uniqueness check."""
        response = self.api(self.root).patch(
            f'{CONFIG}{self.mess_annex.pk}/update/', {'location': self.alpha_hq.pk}, format='json',
        )

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertEqual(MessFooding.objects.filter(company=self.alpha, location=self.alpha_hq).count(), 1)

    def test_a_mess_with_headers_cannot_be_deleted(self):
        response = self.api(self.root).delete(f'{CONFIG}{self.mess_hq.pk}/delete/')

        self.assertGreaterEqual(response.status_code, 400)
        self.assertTrue(MessFooding.objects.filter(pk=self.mess_hq.pk).exists())

    def test_delete(self):
        self.annex_header.delete()

        response = self.api(self.root).delete(f'{CONFIG}{self.mess_annex.pk}/delete/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(MessFooding.objects.filter(pk=self.mess_annex.pk).exists())


class MessFoodingHeaderTest(MessFoodingTestBase):

    def test_list_carries_payroll_collections_and_filters_by_status(self):
        self.set_status(self.annex_header, 'SUBMITTED')

        response = self.api(self.root).get(
            f'{HEADERS}list/', {'company_id': self.alpha.pk, 'status': 'SUBMITTED'},
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([r['pk'] for r in response.data['results']], [self.annex_header.pk])
        self.assertEqual(response.data['results'][0]['status'], 'Submitted')
        self.assertEqual(response.data['results'][0]['payroll_collections'], [])

    def test_details(self):
        response = self.api(self.root).get(f'{HEADERS}{self.header.pk}/details/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'Draft')
        self.assertEqual(response.data['mess_fooding_information']['pk'], self.mess_hq.pk)

    def test_create(self):
        period = self.pay_period(self.alpha, 'August 2026', self.period.end_date.replace(month=8, day=1),
                                 self.period.end_date.replace(month=8, day=31))

        response = self.api(self.root).post(
            f'{HEADERS}create/', {'mess_fooding': self.mess_hq.pk, 'pay_period': period.pk}, format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        created = MessFoodingHeader.objects.get(pk=response.data['pk'])
        self.assertEqual(created.status, 'DRAFT')

    def test_one_header_per_mess_and_period(self):
        response = self.api(self.root).post(
            f'{HEADERS}create/', {'mess_fooding': self.mess_hq.pk, 'pay_period': self.period.pk}, format='json',
        )

        self.assertRejected(response, 'already exists')

    def test_pay_period_must_belong_to_the_mess_company(self):
        response = self.api(self.root).post(
            f'{HEADERS}create/', {'mess_fooding': self.mess_hq.pk, 'pay_period': self.beta_period.pk},
            format='json',
        )

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertFalse(MessFoodingHeader.objects.filter(mess_fooding=self.mess_hq, pay_period=self.beta_period).exists())

    def test_update_cannot_create_a_duplicate_through_a_partial_payload(self):
        """Sending only ``mess_fooding`` must still be checked against the header's own period."""
        response = self.api(self.root).patch(
            f'{HEADERS}{self.annex_header.pk}/update/', {'mess_fooding': self.mess_hq.pk}, format='json',
        )

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertEqual(MessFoodingHeader.objects.filter(mess_fooding=self.mess_hq, pay_period=self.period).count(), 1)

    def test_only_a_draft_can_be_updated(self):
        self.set_status(self.header, 'SUBMITTED')

        response = self.api(self.root).patch(
            f'{HEADERS}{self.header.pk}/update/', {'mess_fooding': self.mess_annex.pk}, format='json',
        )

        self.assertRejected(response, 'cannot be edited')

    def test_only_a_draft_can_be_deleted(self):
        for status in ('SUBMITTED', 'FINALIZED', 'COLLECTED'):
            with self.subTest(status=status):
                self.set_status(self.header, status)
                response = self.api(self.root).delete(f'{HEADERS}{self.header.pk}/delete/')
                self.assertRejected(response, 'cannot be deleted')
                self.assertTrue(MessFoodingHeader.objects.filter(pk=self.header.pk).exists())

    def test_deleting_a_draft_removes_its_entries(self):
        self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '400')

        response = self.api(self.root).delete(f'{HEADERS}{self.header.pk}/delete/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(MessFoodingCredited.objects.filter(mess_fooding_header_id=self.header.pk).exists())
        self.assertFalse(MessFoodingDebited.objects.filter(mess_fooding_header_id=self.header.pk).exists())


class HeaderLifecycleTest(MessFoodingTestBase):

    def submit(self, header, user=None):
        return self.api(user or self.root).post(f'{HEADERS}{header.pk}/submit/')

    def finalize(self, header, user=None):
        return self.api(user or self.root).post(f'{HEADERS}{header.pk}/finalize/')

    def test_draft_to_submitted_to_finalized(self):
        self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '400')

        submitted = self.submit(self.header)
        self.header.refresh_from_db()
        self.assertEqual(submitted.status_code, 200, submitted.data)
        self.assertEqual(self.header.status, 'SUBMITTED')
        self.notifications.send_to_multiple_users.assert_called_once()

        finalized = self.finalize(self.header)
        self.header.refresh_from_db()
        self.assertEqual(finalized.status_code, 200, finalized.data)
        self.assertEqual(self.header.status, 'FINALIZED')

    def test_submit_notifies_the_users_who_can_finalize(self):
        """The recipients come from the header's own feature; a stale name notifies nobody."""
        self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '400')

        self.assertEqual(self.submit(self.header).status_code, 200)

        users = self.notifications.send_to_multiple_users.call_args.kwargs['users']
        self.assertIn(self.alice.pk, [user.pk for user in users])

    def test_cannot_submit_without_collection_entries(self):
        response = self.submit(self.header)

        self.assertRejected(response, 'No Employees added')
        self.header.refresh_from_db()
        self.assertEqual(self.header.status, 'DRAFT')

    def test_cannot_submit_twice(self):
        self.debit(self.header, self.cook, '0')
        self.set_status(self.header, 'SUBMITTED')

        self.assertRejected(self.submit(self.header), 'already in')

    def test_cannot_finalize_a_draft(self):
        self.assertRejected(self.finalize(self.header), 'Cannot finalize')
        self.header.refresh_from_db()
        self.assertEqual(self.header.status, 'DRAFT')

    def test_cannot_finalize_twice(self):
        self.set_status(self.header, 'FINALIZED')
        self.assertRejected(self.finalize(self.header), 'Cannot finalize')
