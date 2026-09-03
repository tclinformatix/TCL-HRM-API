"""
Bulk assignment and manager reassignment.

The endpoint these replace wrote rows directly with `get_or_create`, skipping the
serializer. Most of this file is about the consequences of that: cycles it let
through, multi-manager rows it collapsed, and partial writes it left behind.
"""

from rest_framework import status

from employee.models import EmployeeReportingHierarchy
from tests.employee_test_cases.test_employee_hierarchy.hierarchy_test_base import HierarchyAPITestBase


class BulkAssignTest(HierarchyAPITestBase):

    def _assign(self, assignments):
        return self.client.post(
            self.url('bulk-assign/'), {'assignments': assignments}, format='json',
        )

    def test_creates_new_reporting_lines(self):
        newcomer = self._employee('EMP010', 'Fay', 'New')

        response = self._assign([
            {'employee_id': 'EMP010', 'manager_id': 'EMP002', 'hierarchy_level': 1,
             'is_primary': True},
        ])

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        line = EmployeeReportingHierarchy.objects.get(employee=newcomer)
        self.assertEqual(line.manager, self.lead)
        self.assertTrue(line.is_primary)

    def test_updates_an_existing_line_at_the_same_level(self):
        response = self._assign([
            {'employee_id': 'EMP003', 'manager_id': 'EMP004', 'hierarchy_level': 1},
        ])

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.engineer_line.refresh_from_db()
        self.assertEqual(self.engineer_line.manager, self.analyst)

    def test_reports_which_rows_were_created(self):
        self._employee('EMP010', 'Fay', 'New')

        response = self._assign([
            {'employee_id': 'EMP010', 'manager_id': 'EMP002', 'hierarchy_level': 1},
            {'employee_id': 'EMP003', 'manager_id': 'EMP004', 'hierarchy_level': 1},
        ])

        created = {row['employee_id']: row['created'] for row in response.data['assignments']}
        self.assertTrue(created['EMP010'])
        self.assertFalse(created['EMP003'])

    def test_an_employees_other_levels_are_left_alone(self):
        """
        The bug this endpoint replaces: matching on employee alone meant a bulk
        edit rewrote whichever row came back first and silently desynced the rest.
        Matching on (employee, level) leaves the other managers in place, which is
        what keeps the leave approval chain intact.
        """
        second = self._line(self.engineer, self.analyst, level=2)

        self._assign([{'employee_id': 'EMP003', 'manager_id': 'EMP001', 'hierarchy_level': 1}])

        second.refresh_from_db()
        self.engineer_line.refresh_from_db()
        self.assertEqual(second.manager, self.analyst)
        self.assertEqual(self.engineer_line.manager, self.ceo)
        self.assertEqual(
            EmployeeReportingHierarchy.objects.filter(
                employee=self.engineer, is_active=True,
            ).count(),
            2,
        )

    def test_a_cycle_is_rejected(self):
        """The single-record endpoint always caught this; the bulk one did not."""
        response = self._assign([
            {'employee_id': 'EMP001', 'manager_id': 'EMP003', 'hierarchy_level': 1},
        ])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('would create a loop', str(response.data['error']))

    def test_self_reporting_is_rejected(self):
        response = self._assign([
            {'employee_id': 'EMP003', 'manager_id': 'EMP003', 'hierarchy_level': 5},
        ])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_one_bad_row_rolls_the_whole_batch_back(self):
        self._employee('EMP010', 'Fay', 'New')

        response = self._assign([
            {'employee_id': 'EMP010', 'manager_id': 'EMP002', 'hierarchy_level': 1},
            {'employee_id': 'EMP001', 'manager_id': 'EMP003', 'hierarchy_level': 1},  # cycle
        ])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(
            EmployeeReportingHierarchy.objects.filter(employee__employee_id='EMP010').exists(),
            'The valid row was committed despite a later row failing',
        )

    def test_the_error_says_which_row_failed(self):
        self._employee('EMP010', 'Fay', 'New')

        response = self._assign([
            {'employee_id': 'EMP010', 'manager_id': 'EMP002', 'hierarchy_level': 1},
            {'employee_id': 'EMP001', 'manager_id': 'EMP003', 'hierarchy_level': 1},
        ])

        self.assertIn('Row 2', str(response.data['error']))
        self.assertIn('EMP001', str(response.data['error']))

    def test_a_duplicated_employee_and_level_in_one_request_is_rejected(self):
        response = self._assign([
            {'employee_id': 'EMP003', 'manager_id': 'EMP001', 'hierarchy_level': 1},
            {'employee_id': 'EMP003', 'manager_id': 'EMP004', 'hierarchy_level': 1},
        ])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('more than once', str(response.data['error']))

    def test_an_unknown_employee_is_rejected(self):
        response = self._assign([
            {'employee_id': 'NOBODY', 'manager_id': 'EMP001', 'hierarchy_level': 1},
        ])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('do not exist', str(response.data['error']))

    def test_an_unknown_manager_is_rejected(self):
        response = self._assign([
            {'employee_id': 'EMP003', 'manager_id': 'NOBODY', 'hierarchy_level': 4},
        ])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('do not exist', str(response.data['error']))

    def test_an_empty_batch_is_rejected(self):
        response = self._assign([])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ReassignManagerTest(HierarchyAPITestBase):
    """The leaver workflow: move a departing manager's reports to someone else."""

    def _reassign(self, **payload):
        return self.client.post(self.url('reassign-manager/'), payload, format='json')

    def setUp(self):
        super().setUp()
        # A successor who is not already inside EMP001's reporting subtree.
        # Reassigning to EMP002 or EMP003 would legitimately be a cycle -- the
        # fixture chain is EMP001 -> EMP002 -> EMP003 -- and those cases are
        # covered by `test_a_reassignment_that_would_create_a_cycle_is_rejected`.
        self.successor = self._employee('EMP010', 'Fay', 'Successor')

    def test_moves_every_direct_report(self):
        response = self._reassign(from_manager_id='EMP001', to_manager_id='EMP010')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.lead_line.refresh_from_db()
        self.analyst_line.refresh_from_db()
        self.assertEqual(self.lead_line.manager, self.successor)
        self.assertEqual(self.analyst_line.manager, self.successor)

    def test_indirect_reports_are_not_touched(self):
        """Only DIRECT reports move; the subtree below them keeps its shape."""
        self._reassign(from_manager_id='EMP001', to_manager_id='EMP010')

        self.engineer_line.refresh_from_db()
        self.assertEqual(self.engineer_line.manager, self.lead)

    def test_record_ids_are_preserved(self):
        """
        Leave and payroll approvals are raised against these rows. Deleting and
        recreating them would break that link, so a reassignment rewrites in place.
        """
        original_id = self.analyst_line.id

        self._reassign(from_manager_id='EMP001', to_manager_id='EMP010')

        self.assertTrue(EmployeeReportingHierarchy.objects.filter(id=original_id).exists())

    def test_reports_can_be_left_without_a_manager(self):
        response = self._reassign(from_manager_id='EMP002')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.engineer_line.refresh_from_db()
        self.assertIsNone(self.engineer_line.manager)

    def test_reassigning_to_the_same_manager_is_rejected(self):
        response = self._reassign(from_manager_id='EMP001', to_manager_id='EMP001')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('must be different', str(response.data['error']))

    def test_a_manager_with_no_reports_is_rejected(self):
        response = self._reassign(from_manager_id='EMP003', to_manager_id='EMP001')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('no active direct reports', str(response.data['error']))

    def test_a_reassignment_that_would_create_a_cycle_is_rejected(self):
        """Moving EMP001's reports to EMP002 would make EMP002 their own manager's manager."""
        response = self._reassign(from_manager_id='EMP001', to_manager_id='EMP002')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.lead_line.refresh_from_db()
        self.assertEqual(
            self.lead_line.manager, self.ceo, 'A rejected reassignment must change nothing',
        )

    def test_from_manager_is_required(self):
        response = self._reassign(to_manager_id='EMP001')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
