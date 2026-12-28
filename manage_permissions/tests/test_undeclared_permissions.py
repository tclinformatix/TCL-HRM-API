from django.test import TestCase

from manage_permissions import reconcile
from manage_permissions.models import Action, Feature, Permission, Role, RolePermission


class UndeclaredPermissionsTests(TestCase):

    def setUp(self):
        Permission.objects.all().delete()
        feature = Feature.objects.create(name='test-page')
        view, _ = Action.objects.get_or_create(name='view')
        export, _ = Action.objects.get_or_create(name='export')
        Permission.objects.create(feature=feature, action=view, permission_name='test-page:view')
        stale = Permission.objects.create(
            feature=feature, action=export, permission_name='test-page:export')
        grant = RolePermission.objects.create(role=Role.objects.create(name='Tester'))
        grant.permission.add(stale)
        self.snapshot = reconcile.Snapshot(source='hrm', pairs={('test-page', 'view')})

    def test_reports_rows_no_source_declares_and_who_holds_them(self):
        drift = reconcile.analyse(reconcile.collect([self.snapshot]))
        self.assertEqual(drift.undeclared_permissions, [('test-page', 'export', 1, 0)])

    def test_a_partial_run_reports_nothing(self):
        plan = reconcile.collect([self.snapshot], exhaustive=False)
        self.assertEqual(reconcile.analyse(plan).undeclared_permissions, [])
