"""
Model-level guarantees: the constraints added in migration 0038, and the repair
logic that migration 0037 uses to make existing data satisfy them.
"""

import contextlib
from datetime import date, timedelta

from django.db import IntegrityError, connection, transaction
from django.test import TestCase

TABLE = 'employee_employeereportinghierarchy'
# Conditional UniqueConstraints compile to partial unique INDEXes in Postgres;
# the CheckConstraint is a table constraint. They are dropped differently.
PARTIAL_UNIQUE_INDEXES = (
    'uniq_active_employee_level',
    'uniq_active_employee_manager',
    'uniq_active_primary_manager',
)
CHECK_CONSTRAINTS = ('hierarchy_no_self_report',)


@contextlib.contextmanager
def pre_migration_table():
    """
    Drop the 0038 constraints for the duration of a test.

    The repair logic exists to fix rows that a pre-0038 database already holds,
    and those rows cannot be created while the constraints are in place -- not
    even through `bulk_create`, which skips `save()` but not the database. This
    reproduces the table as it was.

    Postgres DDL is transactional and `TestCase` rolls back each test, so the
    constraints come back regardless of how the test exits.
    """
    with connection.cursor() as cursor:
        for index in PARTIAL_UNIQUE_INDEXES:
            cursor.execute(f'DROP INDEX IF EXISTS {index}')
        for constraint in CHECK_CONSTRAINTS:
            cursor.execute(f'ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {constraint}')
    yield

from audit.models import CRUDLog
from business_company.models import Company, CompanyDepartment
from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from employee.utils.utils_employee_hierarchy.hierarchy_repair import (
    apply_repair_plan,
    build_repair_plan,
    summarise_plan,
)


class HierarchyModelTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(
            name='Model Co', short_name='MC', company_type='LLC',
            email='model@example.com', status='ACTIVE',
        )
        self.department = CompanyDepartment.objects.create(company=self.company, name='Ops')

        self.employee = self._employee('EMP001', 'Ada')
        self.manager_a = self._employee('EMP002', 'Bea')
        self.manager_b = self._employee('EMP003', 'Cal')

    def _employee(self, employee_id, first, company=None):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name=first,
            employee_last_name='Test',
            employee_company=company or self.company,
            employee_department=self.department,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=365),
        )


class HierarchyConstraintTest(HierarchyModelTestBase):

    def test_company_is_derived_from_the_employee_on_save(self):
        line = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )

        self.assertEqual(line.company, self.company)

    def test_an_explicit_company_is_not_overwritten(self):
        other = Company.objects.create(
            name='Other', short_name='OTH', company_type='LLC',
            email='other@example.com', status='ACTIVE',
        )

        line = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1, company=other,
        )

        self.assertEqual(line.company, other)

    def test_self_reporting_is_rejected(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.employee, manager=self.employee, hierarchy_level=1,
                )

    def test_self_reporting_is_rejected_even_when_inactive(self):
        """The check is unconditional, so history cannot smuggle one in either."""
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.employee, manager=self.employee,
                    hierarchy_level=1, is_active=False,
                )

    def test_duplicate_active_level_is_rejected(self):
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.employee, manager=self.manager_b, hierarchy_level=1,
                )

    def test_duplicate_active_manager_is_rejected(self):
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.employee, manager=self.manager_a, hierarchy_level=2,
                )

    def test_a_second_active_primary_is_rejected(self):
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1, is_primary=True,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.employee, manager=self.manager_b,
                    hierarchy_level=2, is_primary=True,
                )

    def test_multiple_managers_at_different_levels_are_allowed(self):
        """
        The shape leave and payroll approvals depend on. The constraints must
        forbid duplicates without forbidding multi-manager reporting itself.
        """
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1, is_primary=True,
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_b, hierarchy_level=2,
        )

        self.assertEqual(
            EmployeeReportingHierarchy.objects.filter(employee=self.employee, is_active=True).count(),
            2,
        )

    def test_the_constraints_only_bind_active_rows(self):
        """Deactivated history must not block a re-assignment at the same level."""
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a,
            hierarchy_level=1, is_primary=True, is_active=False,
        )

        line = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1, is_primary=True,
        )

        self.assertTrue(line.is_active)

    def test_several_rows_without_a_manager_are_allowed(self):
        """
        NULL never equals NULL in a unique index, so the (employee, manager)
        constraint does not collapse an employee's manager-less rows.
        """
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=None, hierarchy_level=1,
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=None, hierarchy_level=2,
        )

        self.assertEqual(
            EmployeeReportingHierarchy.objects.filter(employee=self.employee).count(), 2,
        )


class HierarchyRepairPlanTest(HierarchyModelTestBase):
    """
    The 0037 data migration's logic, exercised directly.

    Tests that need to build violating rows wrap themselves in
    `pre_migration_table()`, because those rows are exactly what the constraints
    now make impossible -- which is the point of the repair, and the reason it has
    to be tested against a table that does not yet have them.
    """

    def _duplicate(self, manager, level):
        """A duplicate row, inserted the way a pre-0038 database would hold one."""
        EmployeeReportingHierarchy.objects.bulk_create([EmployeeReportingHierarchy(
            employee=self.employee, manager=manager, hierarchy_level=level,
            company=self.company, is_active=True,
        )])

    def test_backfills_a_missing_company(self):
        line = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )
        EmployeeReportingHierarchy.objects.filter(id=line.id).update(company=None)

        plan = build_repair_plan(EmployeeReportingHierarchy)
        apply_repair_plan(EmployeeReportingHierarchy, plan)

        line.refresh_from_db()
        self.assertEqual(line.company, self.company)

    def test_marks_the_lowest_active_level_as_primary(self):
        low = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )
        high = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_b, hierarchy_level=2,
        )

        plan = build_repair_plan(EmployeeReportingHierarchy)
        apply_repair_plan(EmployeeReportingHierarchy, plan)

        low.refresh_from_db()
        high.refresh_from_db()
        self.assertTrue(low.is_primary)
        self.assertFalse(high.is_primary)

    def test_a_manager_less_row_is_never_made_primary(self):
        line = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=None, hierarchy_level=1,
        )

        plan = build_repair_plan(EmployeeReportingHierarchy)
        apply_repair_plan(EmployeeReportingHierarchy, plan)

        line.refresh_from_db()
        self.assertFalse(line.is_primary)

    def test_moves_the_primary_flag_to_the_lowest_level(self):
        """
        Deliberately NOT wrapped in `pre_migration_table`.

        The management command runs `--apply` against a database that already has
        the constraints, so moving the flag between two of an employee's rows has
        to clear the old one before setting the new one -- setting first would
        transiently put two primaries on one employee and trip
        `uniq_active_primary_manager`.
        """
        right = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )
        wrong = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_b, hierarchy_level=2,
        )
        EmployeeReportingHierarchy.objects.filter(id=wrong.id).update(is_primary=True)

        plan = build_repair_plan(EmployeeReportingHierarchy)
        apply_repair_plan(EmployeeReportingHierarchy, plan)

        right.refresh_from_db()
        wrong.refresh_from_db()
        self.assertTrue(right.is_primary)
        self.assertFalse(wrong.is_primary)

    def test_deactivates_a_duplicate_level_keeping_the_earliest(self):
        with pre_migration_table():
            keep = EmployeeReportingHierarchy.objects.create(
                employee=self.employee, manager=self.manager_a, hierarchy_level=1,
            )
            self._duplicate(self.manager_b, level=1)
            drop = EmployeeReportingHierarchy.objects.exclude(id=keep.id).get()

            plan = build_repair_plan(EmployeeReportingHierarchy)
            apply_repair_plan(EmployeeReportingHierarchy, plan)

        keep.refresh_from_db()
        drop.refresh_from_db()
        self.assertTrue(keep.is_active)
        self.assertFalse(drop.is_active)

    def test_deactivates_a_duplicate_manager(self):
        with pre_migration_table():
            keep = EmployeeReportingHierarchy.objects.create(
                employee=self.employee, manager=self.manager_a, hierarchy_level=1,
            )
            self._duplicate(self.manager_a, level=2)
            drop = EmployeeReportingHierarchy.objects.exclude(id=keep.id).get()

            plan = build_repair_plan(EmployeeReportingHierarchy)
            apply_repair_plan(EmployeeReportingHierarchy, plan)

        drop.refresh_from_db()
        self.assertFalse(drop.is_active)

    def test_clears_a_self_reporting_row(self):
        with pre_migration_table():
            EmployeeReportingHierarchy.objects.bulk_create([EmployeeReportingHierarchy(
                employee=self.employee, manager=self.employee, hierarchy_level=1,
                company=self.company, is_active=True,
            )])
            line = EmployeeReportingHierarchy.objects.get()

            plan = build_repair_plan(EmployeeReportingHierarchy)
            apply_repair_plan(EmployeeReportingHierarchy, plan)

        line.refresh_from_db()
        self.assertIsNone(line.manager)
        self.assertFalse(line.is_active)

    def test_a_repaired_table_satisfies_the_constraints(self):
        """
        The point of the whole exercise. The repair runs against the table without
        its constraints, exactly as migration 0037 does; the assertion is that the
        constraints can then be applied -- checked by re-saving every row once they
        are back in force.
        """
        with pre_migration_table():
            keep = EmployeeReportingHierarchy.objects.create(
                employee=self.employee, manager=self.manager_a, hierarchy_level=1,
            )
            self._duplicate(self.manager_b, level=1)
            EmployeeReportingHierarchy.objects.bulk_create([EmployeeReportingHierarchy(
                employee=self.manager_a, manager=self.manager_a, hierarchy_level=1,
                company=self.company, is_active=True,
            )])

            plan = build_repair_plan(EmployeeReportingHierarchy)
            apply_repair_plan(EmployeeReportingHierarchy, plan)

        active = EmployeeReportingHierarchy.objects.filter(employee=self.employee, is_active=True)
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.get().id, keep.id)
        for row in EmployeeReportingHierarchy.objects.all():
            row.save()  # raises if any constraint is still violated

    def test_every_deactivation_is_written_to_the_audit_log(self):
        with pre_migration_table():
            EmployeeReportingHierarchy.objects.create(
                employee=self.employee, manager=self.manager_a, hierarchy_level=1,
            )
            self._duplicate(self.manager_b, level=1)
            CRUDLog.objects.all().delete()

            plan = build_repair_plan(EmployeeReportingHierarchy)
            apply_repair_plan(EmployeeReportingHierarchy, plan, log_model=CRUDLog)

        logs = CRUDLog.objects.filter(model_name='EmployeeReportingHierarchy')
        self.assertEqual(logs.count(), 1)
        self.assertEqual(logs.get().operation, 'HIERARCHY_REPAIR_DUPLICATE_LEVEL')

    def test_building_a_plan_changes_nothing(self):
        """`--dry-run` has to be genuinely read-only."""
        line = EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )
        EmployeeReportingHierarchy.objects.filter(id=line.id).update(company=None, is_primary=False)

        plan = build_repair_plan(EmployeeReportingHierarchy)

        self.assertTrue(any(summarise_plan(plan).values()))
        line.refresh_from_db()
        self.assertIsNone(line.company)
        self.assertFalse(line.is_primary)

    def test_a_clean_table_produces_an_empty_plan(self):
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1, is_primary=True,
        )

        plan = build_repair_plan(EmployeeReportingHierarchy)

        self.assertEqual(sum(summarise_plan(plan).values()), 0)

    def test_repair_is_idempotent(self):
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_a, hierarchy_level=1,
        )

        apply_repair_plan(EmployeeReportingHierarchy, build_repair_plan(EmployeeReportingHierarchy))
        second_plan = build_repair_plan(EmployeeReportingHierarchy)

        self.assertEqual(sum(summarise_plan(second_plan).values()), 0)
