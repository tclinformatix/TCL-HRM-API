"""
Who can reach what, and how a refusal is reported.

Alice is granted Alpha/HQ. Everything at Alpha Annex and at Beta must be out of her reach,
whether she reads it, edits it, or names it as the parent of something she creates.
"""
from mess_fooding.models import MessFoodingCredited, MessFoodingDebited, MessFoodingHeader

from .base import CONFIG, CREDITED, DEBITED, HEADERS, UTIL, MessFoodingTestBase


class PermissionTest(MessFoodingTestBase):

    def test_a_user_without_the_feature_is_forbidden(self):
        bob = self.user('bob', self.employee(self.alpha, self.alpha_hq))
        client = self.api(bob)

        for url in (f'{CONFIG}list/', f'{HEADERS}list/', f'{CREDITED}list/', f'{DEBITED}list/'):
            with self.subTest(url=url):
                self.assertEqual(client.get(url, {'company_id': self.alpha.pk}).status_code, 403)

    def test_unauthenticated_is_refused(self):
        from rest_framework.test import APIClient
        self.assertIn(APIClient().get(f'{HEADERS}list/').status_code, (401, 403))


class ReadScopeTest(MessFoodingTestBase):

    def test_lists_are_limited_to_the_callers_locations(self):
        self.credit(self.header, '10')
        self.credit(self.annex_header, '10')
        client = self.api(self.alice)

        headers = client.get(f'{HEADERS}list/', {'company_id': self.alpha.pk})
        credited = client.get(f'{CREDITED}list/', {'company_id': self.alpha.pk})

        self.assertEqual([r['pk'] for r in headers.data['results']], [self.header.pk])
        self.assertEqual(credited.data['count'], 1)

    def test_another_company_is_refused(self):
        response = self.api(self.alice).get(f'{HEADERS}list/', {'company_id': self.beta.pk})
        self.assertRejected(response, 'permission for this company')

    def test_details_outside_scope_are_not_served(self):
        entry = self.credit(self.annex_header, '10')
        client = self.api(self.alice)

        self.assertGreaterEqual(client.get(f'{HEADERS}{self.annex_header.pk}/details/').status_code, 400)
        self.assertGreaterEqual(client.get(f'{CREDITED}{entry.pk}/details/').status_code, 400)
        self.assertGreaterEqual(client.get(f'{CONFIG}{self.mess_beta.pk}/details/').status_code, 400)

    def test_edits_outside_scope_are_refused(self):
        entry = self.credit(self.annex_header, '10')
        client = self.api(self.alice)

        client.patch(f'{CREDITED}{entry.pk}/update/', {'amount': '99'}, format='json')
        client.delete(f'{HEADERS}{self.annex_header.pk}/delete/')

        entry.refresh_from_db()
        self.assertEqual(str(entry.amount), '10.00')
        self.assertTrue(MessFoodingHeader.objects.filter(pk=self.annex_header.pk).exists())


class CreateScopeTest(MessFoodingTestBase):
    """Creating a child row under a parent the caller cannot see is the same as editing it."""

    def test_cannot_create_a_mess_for_another_location(self):
        response = self.api(self.alice).post(
            f'{CONFIG}create/', {'company': self.beta.pk, 'location': self.beta_hq.pk}, format='json',
        )
        self.assertRejected(response, 'permission for this company')

    def test_cannot_create_a_header_on_a_mess_outside_scope(self):
        period = self.pay_period(self.beta, 'August 2026', self.period.start_date.replace(month=8),
                                 self.period.end_date.replace(month=8))

        response = self.api(self.alice).post(
            f'{HEADERS}create/', {'mess_fooding': self.mess_beta.pk, 'pay_period': period.pk}, format='json',
        )

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertFalse(MessFoodingHeader.objects.filter(mess_fooding=self.mess_beta, pay_period=period).exists())

    def test_cannot_move_a_header_onto_a_mess_outside_scope(self):
        period = self.pay_period(self.alpha, 'August 2026', self.period.start_date.replace(month=8),
                                 self.period.end_date.replace(month=8))
        header = MessFoodingHeader.objects.create(mess_fooding=self.mess_hq, pay_period=period)

        response = self.api(self.alice).patch(
            f'{HEADERS}{header.pk}/update/', {'mess_fooding': self.mess_annex.pk}, format='json',
        )

        self.assertRejected(response, 'permission for this location')
        header.refresh_from_db()
        self.assertEqual(header.mess_fooding, self.mess_hq)

    def test_cannot_add_a_disbursement_to_a_header_outside_scope(self):
        response = self.api(self.alice).post(f'{CREDITED}create/', {
            'mess_fooding_header': self.annex_header.pk, 'date': self.day(5), 'amount': '500',
        }, format='json')

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertFalse(MessFoodingCredited.objects.filter(mess_fooding_header=self.annex_header).exists())

    def test_cannot_add_a_collection_to_a_header_outside_scope(self):
        self.credit(self.annex_header, '500')

        response = self.api(self.alice).post(f'{DEBITED}create/', {
            'mess_fooding_header': self.annex_header.pk, 'employee': self.cook.pk,
            'date': self.day(5), 'amount': '100',
        }, format='json')

        self.assertGreaterEqual(response.status_code, 400, response.data)
        self.assertFalse(MessFoodingDebited.objects.filter(mess_fooding_header=self.annex_header).exists())


class ValidationStatusCodeTest(MessFoodingTestBase):
    """
    A refused request is the caller's mistake, so it is a 400, not a 500.

    The utils raise ``rest_framework.exceptions.ValidationError`` (directly, from
    ``PrivateUserData.can_action``, and from ``serializer.is_valid(raise_exception=True)``),
    while the views catch ``django.core.exceptions.ValidationError`` -- a different class.
    """

    def test_missing_company_is_a_400(self):
        for url in (f'{CONFIG}list/', f'{HEADERS}list/', f'{CREDITED}list/', f'{DEBITED}list/'):
            with self.subTest(url=url):
                self.assertEqual(self.api(self.root).get(url).status_code, 400)

    def test_serializer_rejection_is_a_400(self):
        response = self.api(self.root).post(
            f'{HEADERS}create/', {'mess_fooding': self.mess_hq.pk, 'pay_period': self.period.pk}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_company_outside_scope_is_a_400(self):
        response = self.api(self.alice).get(f'{HEADERS}list/', {'company_id': self.beta.pk})
        self.assertEqual(response.status_code, 400)

    def test_submitting_an_empty_header_is_a_400(self):
        self.assertEqual(self.api(self.root).patch(f'{DEBITED}{self.header.pk}/submit/').status_code, 400)

    def test_unknown_record_is_a_404(self):
        self.assertEqual(self.api(self.root).get(f'{HEADERS}999999/details/').status_code, 404)


class UtilityEndpointTest(MessFoodingTestBase):

    def test_utility_metadata(self):
        client = self.api(self.alice)

        base = client.get(f'{UTIL}util/', {'static': 'true'})
        header = client.get(f'{UTIL}mess-fooding-header-util/', {
            'static': 'true', 'mess_fooding': 'true', 'company_id': self.alpha.pk,
        })
        debited = client.get(f'{UTIL}mess-fooding-debited-util/', {
            'static': 'true', 'mess_fooding_header': 'true', 'company_id': self.alpha.pk,
        })

        self.assertEqual(base.status_code, 200, base.data)
        self.assertEqual([c['id'] for c in base.data['companies']], [self.alpha.pk])
        self.assertEqual(header.status_code, 200, header.data)
        self.assertIn('DRAFT', header.data['status'])
        self.assertEqual(debited.status_code, 200, debited.data)
        self.assertEqual(debited.data['mess_fooding_header']['results'][0]['id'], self.header.pk)
