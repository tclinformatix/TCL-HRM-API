"""
Regression tests for the permission audit trail.

The headline case is `test_non_serializable_changes_are_still_logged`: before
this work, a `datetime`/`Decimal`/model instance anywhere in `changes` raised
inside the mixin and was swallowed by a bare `except`, so the audit row was
silently lost — the worst possible failure mode for an access-control trail.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from django.test import TestCase, RequestFactory
from django.utils import timezone
from rest_framework.request import Request as DRFRequest

from audit.models import CRUDLog
from audit.utils import get_model_class_history, get_object_audit_history
from authentication.models import HRMUser
from manage_permissions.models import Action, Feature, Permission, Role
from manage_permissions.utils.util_audit_log import AuditLogMixin
from manage_permissions.utils.util_permission_audit import PermissionAuditService


class _DummyViewSet(AuditLogMixin):
    """Minimal stand-in exposing the mixin the way the real viewsets use it."""

    def __init__(self, request):
        self.request = request


class AuditLoggingTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = HRMUser.objects.create(username='auditor', email='auditor@example.com')
        self.request = self.factory.get('/')
        self.request.user = self.user
        self.viewset = _DummyViewSet(self.request)

        self.feature = Feature.objects.create(name='requisition-list', description='Requisition List')
        self.action = Action.objects.create(name='approve', display_name='Approve')
        self.permission = Permission.objects.create(feature=self.feature, action=self.action)
        self.role = Role.objects.create(name='Finance Manager')

    def test_non_serializable_changes_are_still_logged(self):
        """A datetime/Decimal/model instance must not silently drop the row."""
        self.viewset.log_action('UPDATE', self.role, changes={
            'when': timezone.now(),
            'amount': Decimal('12.34'),
            'related': self.permission,
            'nested': {'deadline': datetime(2026, 1, 1), 'ids': [Decimal('1'), timezone.now()]},
        })

        log = CRUDLog.objects.get(model_name='Role', record_id=str(self.role.pk))
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('when', log.changes)
        self.assertIsInstance(log.changes['amount'], str)

    def test_read_actions_are_not_logged_by_default(self):
        """Reads of permission config wrote a row on every list request."""
        self.viewset.log_action('READ', self.role, changes={'count': 5})
        self.assertEqual(CRUDLog.objects.count(), 0)

    def test_lowercase_action_is_normalised(self):
        self.viewset.log_action('update', self.role, changes={'a': 1})
        self.assertEqual(CRUDLog.objects.get().action, 'UPDATE')

    def test_actor_survives_user_deletion(self):
        self.viewset.log_action('UPDATE', self.role, changes={'a': 1})
        log = CRUDLog.objects.get()
        self.assertIn('auditor', log.user_display_name)

        self.user.delete()
        log.refresh_from_db()
        self.assertIsNone(log.user_id)
        self.assertIn('auditor', log.actor_label)


class PermissionAuditServiceTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = HRMUser.objects.create(username='granter', email='granter@example.com')
        self.request = self.factory.post('/')
        self.request.user = self.user

        self.feature = Feature.objects.create(name='requisition-list', description='Requisition List')
        self.approve = Action.objects.create(name='approve', display_name='Approve')
        self.view = Action.objects.create(name='view', display_name='View')
        self.permission = Permission.objects.create(feature=self.feature, action=self.approve)
        self.role = Role.objects.create(name='Finance Manager')

    def test_role_grant_is_readable_and_reachable_from_both_sides(self):
        PermissionAuditService.log_role_permission_change(
            self.request, self.role, granted=[self.permission],
        )

        role_log = CRUDLog.objects.get(model_name='Role', record_id=str(self.role.pk))
        self.assertEqual(role_log.action, 'GRANT')
        self.assertIn('Finance Manager', role_log.operation)
        self.assertIn('Approve', role_log.operation)
        self.assertIn('Requisition List', role_log.operation)

        # Mirrored onto the feature so "who can reach this?" is answerable.
        feature_log = CRUDLog.objects.get(model_name='Feature', record_id=str(self.feature.pk))
        self.assertEqual(feature_log.action, 'GRANT')

    def test_revoke_produces_a_matching_entry(self):
        PermissionAuditService.log_role_permission_change(
            self.request, self.role, revoked=[self.permission],
        )
        log = CRUDLog.objects.get(model_name='Role', record_id=str(self.role.pk))
        self.assertEqual(log.action, 'REVOKE')
        self.assertEqual(
            log.changes['requisition-list:approve'],
            {'old': 'granted', 'new': 'no access'},
        )

    def test_bulk_grant_is_one_entry_not_n(self):
        second = Permission.objects.create(feature=self.feature, action=self.view)
        PermissionAuditService.log_role_permission_change(
            self.request, self.role, granted=[self.permission, second],
        )
        role_logs = CRUDLog.objects.filter(model_name='Role', record_id=str(self.role.pk))
        self.assertEqual(role_logs.count(), 1)
        self.assertEqual(len(role_logs.get().changes), 2)

    def test_role_assignment_is_logged_for_user_and_role(self):
        PermissionAuditService.log_role_assignment(
            self.request, self.user, roles_added=[self.role],
        )
        self.assertTrue(CRUDLog.objects.filter(model_name='UserRole', action='ASSIGN').exists())
        self.assertTrue(CRUDLog.objects.filter(model_name='Role', action='ASSIGN').exists())


class HistoryPayloadTests(TestCase):
    """The payload contract the frontend history components already consume."""

    def setUp(self):
        self.factory = RequestFactory()
        self.user = HRMUser.objects.create(username='granter', email='granter@example.com')
        self.request = self.factory.post('/')
        self.request.user = self.user

        self.feature = Feature.objects.create(name='requisition-list', description='Requisition List')
        self.action = Action.objects.create(name='approve', display_name='Approve')
        self.permission = Permission.objects.create(feature=self.feature, action=self.action)
        self.role = Role.objects.create(name='Finance Manager')

        PermissionAuditService.log_role_permission_change(
            self.request, self.role, granted=[self.permission],
        )

    def test_object_history_shape(self):
        payload = get_object_audit_history(self.role, label='Role')

        self.assertEqual(payload['total_changes'], 1)
        entry = payload['history'][0]
        # HistoryRecordCard reads these keys directly.
        for key in ('action', 'action_display', 'performed_by', 'summary',
                    'timestamp', 'ip_address', 'changes_made'):
            self.assertIn(key, entry)
        # ChangesTable reads field_name / old_value / new_value.
        change = entry['changes_made'][0]
        self.assertEqual(set(change) >= {'field_name', 'old_value', 'new_value'}, True)
        self.assertEqual(change['new_value'], 'granted')

    def _history_request(self, **params):
        return DRFRequest(self.factory.get('/', params))

    def test_model_history_drills_down_year_month_date(self):
        """Year -> month -> date -> entries, one level at a time via query params."""
        now = timezone.localtime(timezone.now())

        years_payload = get_model_class_history(Role, self._history_request())
        self.assertEqual(years_payload['level'], 'year')
        self.assertIn(str(now.year), years_payload['years'])

        months_payload = get_model_class_history(Role, self._history_request(year=str(now.year)))
        self.assertEqual(months_payload['level'], 'month')
        self.assertIn(
            {'month': now.month, 'month_name': now.strftime('%B')},
            months_payload['months'],
        )

        dates_payload = get_model_class_history(
            Role, self._history_request(year=str(now.year), month=str(now.month)),
        )
        self.assertEqual(dates_payload['level'], 'date')
        self.assertIn(now.day, dates_payload['dates'])

        audit_payload = get_model_class_history(
            Role,
            self._history_request(year=str(now.year), month=str(now.month), date=str(now.day)),
        )
        self.assertEqual(audit_payload['level'], 'audit')
        self.assertEqual(audit_payload['total_changes'], 1)
        self.assertEqual(audit_payload['history'][0]['action'], 'GRANT')

    def test_history_search_and_date_filters(self):
        finance_years = get_model_class_history(Role, self._history_request(search='Finance'))
        self.assertNotEqual(finance_years['years'], [])

        no_match = get_model_class_history(Role, self._history_request(search='nonexistent'))
        self.assertEqual(no_match['years'], [])

        future = (timezone.localtime(timezone.now()) + timedelta(days=1)).strftime('%Y-%m-%d')
        future_filtered = get_model_class_history(Role, self._history_request(start_date=future))
        self.assertEqual(future_filtered['years'], [])
