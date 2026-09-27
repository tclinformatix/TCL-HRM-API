"""
validate-token (ERP's view of a login), uploads, gated CRUD routes and the
WebSocket ticket.
"""
import json
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from authentication.session_security import bump_auth_version, issue_tokens, revoke_session
from authentication.utils.service_signing import sign_headers
from utils.upload_guard import is_blocked_filename

from .base import SECRET, SERVICE, SecurityTestCase

VALIDATE = '/api/auth/service/validate-token/'


def _meta(headers):
    return {f"HTTP_{key.upper().replace('-', '_')}": value for key, value in headers.items()}


class ValidateTokenTests(SecurityTestCase):

    def _validate(self, token):
        body = json.dumps({'token': str(token)})
        return self.client.post(VALIDATE, data=body, content_type='application/json',
                                **_meta(sign_headers(SERVICE, SECRET, body)))

    def test_a_live_access_token_is_valid_and_carries_its_session(self):
        refresh = issue_tokens(self.user)
        response = self._validate(refresh.access_token)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['valid'])
        self.assertEqual(data['sid'], refresh['sid'])
        self.assertEqual(data['auth_version'], 0)

    def test_a_refresh_token_is_not_accepted_as_a_login(self):
        self.assertEqual(self._validate(issue_tokens(self.user)).status_code, 401)

    def test_a_logged_out_session_is_refused_even_when_cached(self):
        refresh = issue_tokens(self.user)
        self.assertEqual(self._validate(refresh.access_token).status_code, 200)  # now cached
        revoke_session(refresh['sid'])
        self.assertEqual(self._validate(refresh.access_token).status_code, 401)

    def test_revoked_and_blocked_users_are_refused(self):
        token = issue_tokens(self.user).access_token
        bump_auth_version(self.user)
        self.assertEqual(self._validate(token).status_code, 401)

        token = issue_tokens(self.user).access_token
        type(self.user).objects.filter(pk=self.user.pk).update(is_blocked=True)
        self.assertEqual(self._validate(token).status_code, 401)

    def test_a_terminated_employee_is_refused(self):
        token = issue_tokens(self.user).access_token
        type(self.employee).objects.filter(pk=self.employee.pk).update(employee_status='Terminated')
        self.assertEqual(self._validate(token).status_code, 401)

    def test_an_unsigned_call_is_refused(self):
        token = issue_tokens(self.user).access_token
        response = self.client.post(VALIDATE, data=json.dumps({'token': str(token)}),
                                    content_type='application/json')
        self.assertEqual(response.status_code, 401)


class UploadGuardTests(SecurityTestCase):

    def test_blocked_names(self):
        for name in ('cv.html', 'x.SVG', 'a.pdf.html', 'shell.php', 'run.exe', 'x.js', 'page.htm.'):
            self.assertTrue(is_blocked_filename(name), name)
        for name in ('cv.pdf', 'photo.JPG', 'sheet.xlsx', 'cv.html.pdf', 'notes.txt', 'noext'):
            self.assertFalse(is_blocked_filename(name), name)

    def test_an_html_upload_is_refused_before_any_view_runs(self):
        self.bearer(self.login().data['access'])
        upload = SimpleUploadedFile('profile.html', b'<script>alert(1)</script>', content_type='text/html')
        response = self.client.post('/api/auth/update-profile/', {
            'employee_id': self.employee.employee_id, 'employee_profile_picture': upload,
        })
        self.assertEqual(response.status_code, 400)
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.employee_photo)


class GatedCrudTests(SecurityTestCase):

    def test_attendance_record_defaults_need_the_feature_permission(self):
        self.bearer(self.login().data['access'])
        self.assertEqual(self.client.get('/api/service_attendance/attendance-records/').status_code, 403)
        self.assertEqual(self.client.post('/api/service_attendance/attendance-records/', {}).status_code, 403)

    def test_document_files_are_superuser_only(self):
        self.bearer(self.login().data['access'])
        self.assertEqual(self.client.get('/api/core_hr/document-file/').status_code, 403)
        self.assertEqual(self.client.get('/api/core_hr/document-file/1/download/').status_code, 403)

    def test_signatory_round_reset_is_superuser_only(self):
        self.bearer(self.login().data['access'])
        with mock.patch('signatory_bridge.views.ERPSignatoryClient') as client:
            response = self.client.post('/api/signatory/reset/', {'task_type': 'leave', 'hrm_object_id': 1},
                                        format='json')
        self.assertEqual(response.status_code, 403)
        client.assert_not_called()


class WebSocketTicketTests(SecurityTestCase):

    def test_ticket_is_single_use(self):
        from notification.middleware import _redeem_ticket
        self.bearer(self.login().data['access'])
        ticket = self.client.post('/api/auth/ws-ticket/').data['ticket']
        self.assertTrue(_redeem_ticket(ticket))
        self.assertIsNone(_redeem_ticket(ticket))

    def test_ticket_needs_a_login(self):
        self.assertEqual(self.client.post('/api/auth/ws-ticket/').status_code, 401)

    def test_socket_user_from_ticket_and_revocation(self):
        # The sync functions behind get_user_from_credentials; its
        # database_sync_to_async wrapper would close the test transaction's
        # connection.
        from notification.middleware import _redeem_ticket, _user_for_token
        self.bearer(self.login().data['access'])
        ticket = self.client.post('/api/auth/ws-ticket/').data['ticket']
        user = _user_for_token(_redeem_ticket(ticket))
        self.assertEqual(user.pk, self.user.pk)

        token = issue_tokens(self.user).access_token
        type(self.user).objects.filter(pk=self.user.pk).update(is_blocked=True)
        self.assertFalse(_user_for_token(str(token)).is_authenticated)

    @override_settings(CORS_ALLOWED_ORIGINS=['https://app.example.com'], CORS_ALLOW_ALL_ORIGINS=False)
    def test_socket_origin_check(self):
        from notification.middleware import _origin_allowed
        self.assertTrue(_origin_allowed({'headers': [(b'origin', b'https://app.example.com')]}))
        self.assertFalse(_origin_allowed({'headers': [(b'origin', b'https://evil.example')]}))
