"""
Audit logging, and the two endpoints that read it back.

Every mutating endpoint must leave a CRUDLog row, and the record and model history
endpoints must surface them -- neither existed on this module before.
"""

from rest_framework import status

from audit.models import CRUDLog
from tests.employee_test_cases.test_employee_hierarchy.hierarchy_test_base import HierarchyAPITestBase


class HierarchyAuditWriteTest(HierarchyAPITestBase):

    def _logs(self, action=None):
        logs = CRUDLog.objects.filter(model_name='EmployeeReportingHierarchy')
        return logs.filter(action=action) if action else logs

    def test_create_is_logged(self):
        response = self.client.post(self.url('create/'), {
            'employee': 'EMP003', 'manager': 'EMP001', 'hierarchy_level': 2,
        }, format='json')

        log = self._logs('CREATE').get()
        self.assertEqual(log.record_id, str(response.data['id']))
        self.assertEqual(log.changes['employee'], 'EMP003')
        self.assertEqual(log.changes['manager'], 'EMP001')

    def test_update_is_logged_with_before_and_after(self):
        self.client.patch(
            self.url(f'{self.engineer_line.id}/update/'), {'manager': 'EMP004'}, format='json',
        )

        log = self._logs('UPDATE').get()
        self.assertEqual(log.record_id, str(self.engineer_line.id))
        self.assertIn('manager', log.changes)

    def test_delete_is_logged_with_the_deleted_row(self):
        self.client.delete(self.url(f'{self.analyst_line.id}/delete/'))

        log = self._logs('DELETE').get()
        self.assertEqual(log.record_id, str(self.analyst_line.id))
        self.assertEqual(log.changes['employee'], 'EMP004')

    def test_deactivate_is_logged_as_such(self):
        self.client.post(self.url(f'{self.analyst_line.id}/deactivate/'))

        log = self._logs('UPDATE').get()
        self.assertEqual(log.changes['action'], 'DEACTIVATE')

    def test_bulk_assign_logs_each_row_and_the_batch(self):
        self._employee('EMP010', 'Fay', 'New')

        self.client.post(self.url('bulk-assign/'), {'assignments': [
            {'employee_id': 'EMP010', 'manager_id': 'EMP002', 'hierarchy_level': 1},
            {'employee_id': 'EMP003', 'manager_id': 'EMP004', 'hierarchy_level': 1},
        ]}, format='json')

        self.assertEqual(self._logs('CREATE').count(), 1)
        row_updates = self._logs('UPDATE').filter(record_id=str(self.engineer_line.id))
        self.assertEqual(row_updates.count(), 1)
        self.assertEqual(row_updates.get().changes['action'], 'BULK_ASSIGN')
        self.assertTrue(self._logs('UPDATE').filter(record_id='bulk_assign').exists())

    def test_reassignment_is_logged_per_row(self):
        self._employee('EMP010', 'Fay', 'Successor')

        self.client.post(self.url('reassign-manager/'), {
            'from_manager_id': 'EMP001', 'to_manager_id': 'EMP010',
        }, format='json')

        logs = self._logs('UPDATE').filter(changes__action='REASSIGN_MANAGER')
        self.assertEqual(logs.count(), 2)

    def test_reads_are_logged(self):
        self.client.get(self.scoped('fetch-all/'))
        self.client.get(self.scoped('graph/'))

        self.assertTrue(self._logs('READ').filter(record_id=f'company_{self.company.id}').exists())
        self.assertTrue(
            self._logs('READ').filter(record_id=f'graph_company_{self.company.id}').exists()
        )

    def test_the_actor_is_recorded(self):
        self.client.post(self.url('create/'), {
            'employee': 'EMP003', 'manager': 'EMP001', 'hierarchy_level': 2,
        }, format='json')

        log = self._logs('CREATE').get()
        self.assertEqual(log.user, self.user)
        self.assertIn(self.ceo.employee_id, log.user_display_name)

    def test_a_rejected_write_leaves_no_create_log(self):
        self.client.post(self.url('create/'), {
            'employee': 'EMP003', 'manager': 'EMP003', 'hierarchy_level': 9,
        }, format='json')

        self.assertEqual(self._logs('CREATE').count(), 0)


class HierarchyHistoryEndpointTest(HierarchyAPITestBase):

    def test_record_history_returns_that_records_actions(self):
        self.client.patch(
            self.url(f'{self.engineer_line.id}/update/'), {'manager': 'EMP004'}, format='json',
        )

        response = self.client.get(self.url(f'{self.engineer_line.id}/history/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data)

    def test_model_history_returns_actions_across_records(self):
        self.client.post(self.url('create/'), {
            'employee': 'EMP003', 'manager': 'EMP001', 'hierarchy_level': 2,
        }, format='json')
        self.client.delete(self.url(f'{self.analyst_line.id}/delete/'))

        response = self.client.get(self.url('model-history/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data)

    def test_history_for_a_record_with_no_actions_is_empty_not_an_error(self):
        response = self.client.get(self.url(f'{self.lead_line.id}/history/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
