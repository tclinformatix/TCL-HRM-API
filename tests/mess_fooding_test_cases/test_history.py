"""
Audit history: ``<pk>/history/`` for one record and ``model-history/`` for the whole model.

Both read the CRUD log that the utils write through ``AuditLogMixin.log_action``, keyed on the
model's class name, so these pin that what the API writes is what the history endpoints find.
"""
from .base import CONFIG, CREDITED, DEBITED, HEADERS, MessFoodingTestBase

ENDPOINTS = (
    ('mess-fooding-config', CONFIG),
    ('mess-fooding-management', HEADERS),
    ('mess-fooding-disbursement', CREDITED),
    ('mess-fooding-collection', DEBITED),
)


class HistoryTest(MessFoodingTestBase):

    def test_record_history_follows_its_create_and_update(self):
        self.credit(self.header, '1000')
        client = self.api(self.root)

        created = client.post(f'{DEBITED}create/', {
            'mess_fooding_header': self.header.pk, 'employee': self.cook.pk,
            'date': self.day(5), 'amount': '300',
        }, format='json')
        pk = created.data['pk']
        client.patch(f'{DEBITED}{pk}/update/', {'amount': '350'}, format='json')

        response = client.get(f'{DEBITED}{pk}/history/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['model_name'], 'MessFoodingDebited')
        actions = [entry['action'] for entry in response.data['history']]
        self.assertIn('CREATE', actions)
        self.assertIn('UPDATE', actions)

    def test_a_record_with_no_log_has_empty_history(self):
        response = self.api(self.root).get(f'{HEADERS}{self.header.pk}/history/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['total_changes'], 0)
        self.assertEqual(response.data['history'], [])

    def test_model_history_is_served_for_every_resource(self):
        for _feature, url in ENDPOINTS:
            with self.subTest(url=url):
                response = self.api(self.root).get(f'{url}model-history/')
                self.assertEqual(response.status_code, 200, response.data)

    def records(self, header):
        """One record per endpoint, all under ``header``'s mess."""
        credit = self.credit(header, '1000')
        debit = self.debit(header, self.cook, '100')
        return {CONFIG: header.mess_fooding, HEADERS: header, CREDITED: credit, DEBITED: debit}

    def grant_audit(self, user):
        self.grant(user, *[(feature, action) for feature, _ in ENDPOINTS
                           for action in ('audit-view', 'audit-view-model')])

    def test_history_needs_the_audit_actions(self):
        records = self.records(self.header)
        client = self.api(self.alice)

        for _feature, url in ENDPOINTS:
            with self.subTest(url=url):
                self.assertEqual(client.get(f'{url}{records[url].pk}/history/').status_code, 403)
                self.assertEqual(client.get(f'{url}model-history/').status_code, 403)

        self.grant_audit(self.alice)

        for _feature, url in ENDPOINTS:
            with self.subTest(url=url, granted=True):
                self.assertEqual(client.get(f'{url}{records[url].pk}/history/').status_code, 200)
                self.assertEqual(client.get(f'{url}model-history/').status_code, 200)

    def test_record_history_outside_the_callers_scope_is_not_served(self):
        """Alice is granted Alpha HQ; the Annex records are someone else's."""
        records = self.records(self.annex_header)
        self.grant_audit(self.alice)
        client = self.api(self.alice)

        for _feature, url in ENDPOINTS:
            with self.subTest(url=url):
                response = client.get(f'{url}{records[url].pk}/history/')
                self.assertEqual(response.status_code, 404, response.data)
                self.assertNotIn('history', response.data)

    def test_history_of_a_deleted_record_is_not_served_by_id(self):
        """Nothing is left to check scope against; model history still lists the delete."""
        entry = self.debit(self.header, self.cook, '100')
        client = self.api(self.root)
        client.delete(f'{DEBITED}{entry.pk}/delete/')

        self.assertEqual(client.get(f'{DEBITED}{entry.pk}/history/').status_code, 404)
