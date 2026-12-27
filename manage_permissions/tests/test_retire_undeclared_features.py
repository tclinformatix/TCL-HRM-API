from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from manage_permissions import reconcile
from manage_permissions.models import Action, Feature, Permission, Role, RolePermission


class RetireUndeclaredFeaturesTests(TestCase):

    def setUp(self):
        Feature.objects.all().delete()
        self.view, _ = Action.objects.get_or_create(name='view')
        self.delete_action, _ = Action.objects.get_or_create(name='delete')
        self.live = self._feature('live-page')
        self.old = self._feature('old-page', description='Old Page')
        self.grant = RolePermission.objects.create(role=Role.objects.create(name='Tester'))
        self.grant.permission.add(self.old.permissions.get())
        self.snapshot = reconcile.Snapshot(source='local', pairs={('live-page', 'view')})

    def _feature(self, name, **fields):
        feature = Feature.objects.create(name=name, **fields)
        Permission.objects.create(feature=feature, action=self.view, permission_name=f'{name}:view')
        return feature

    def _run(self, *args, snapshots=None):
        out, err = StringIO(), StringIO()
        with patch('manage_permissions.sources.collect_all',
                   return_value=snapshots or [self.snapshot]):
            call_command('reconcile_permissions', *args, stdout=out, stderr=err)
        return out.getvalue()

    def _active(self, feature):
        return Feature.objects.get(pk=feature.pk).is_active

    def test_a_dry_run_lists_the_feature_and_writes_nothing(self):
        output = self._run('--retire-undeclared')
        self.assertIn('old-page  [Old Page]  (1 role(s), 0 direct user(s))', output)
        self.assertNotIn('live-page', output)
        self.assertIn('Dry run', output)
        self.assertTrue(self._active(self.old))

    def test_check_never_writes(self):
        self._run('--retire-undeclared', '--apply', '--check')
        self.assertTrue(self._active(self.old))

    def test_apply_alone_does_not_retire(self):
        self._run('--apply')
        self.assertTrue(self._active(self.old))

    def test_apply_switches_it_off_and_keeps_the_grants(self):
        self._run('--retire-undeclared', '--apply')
        self.assertFalse(self._active(self.old))
        self.assertTrue(self._active(self.live))
        self.assertEqual(self.grant.permission.count(), 1)

    def test_an_undeclared_action_on_a_live_feature_is_left_alone(self):
        extra = Permission.objects.create(
            feature=self.live, action=self.delete_action, permission_name='live-page:delete')
        self._run('--retire-undeclared', '--apply')
        extra.refresh_from_db()
        self.assertTrue(extra.is_active)

    def test_the_parent_of_a_live_feature_is_kept(self):
        parent = self._feature('section')
        Feature.objects.filter(pk=self.live.pk).update(parent_feature=parent)
        self._run('--retire-undeclared', '--apply')
        self.assertTrue(self._active(parent))

    def test_a_feature_the_code_only_reads_is_kept(self):
        with patch.object(reconcile, 'REFERENCED_FEATURES', {'old-page'}):
            self._run('--retire-undeclared', '--apply')
        self.assertTrue(self._active(self.old))

    def test_the_approval_center_keeps_the_features_it_reads(self):
        from dashboard.approvals.registry import all_workflows
        read = {feature for workflow in all_workflows() for feature, _ in workflow.requires}
        self.assertIn('leave-approval', read)
        self.assertLessEqual(read, reconcile.REFERENCED_FEATURES)

    def test_it_refuses_when_a_source_is_missing_or_out_of_date(self):
        for broken in (reconcile.Snapshot(source='erp_service', error='unreachable'),
                       reconcile.Snapshot(source='erp_service', stale=True)):
            with self.subTest(broken=broken), self.assertRaises(SystemExit) as caught:
                self._run('--retire-undeclared', '--apply', snapshots=[self.snapshot, broken])
            self.assertEqual(caught.exception.code, 2)
        with self.assertRaises(SystemExit):
            self._run('--retire-undeclared', '--apply', '--skip-services')
        self.assertTrue(self._active(self.old))

    def test_a_retired_feature_comes_back_when_it_is_declared_again(self):
        self._run('--retire-undeclared', '--apply')
        self.snapshot.pairs.add(('old-page', 'view'))
        self.assertIn('SWITCHED OFF BUT IN USE (1)', self._run())
        self.assertFalse(self._active(self.old))
        self._run('--apply')
        self.assertTrue(self._active(self.old))
