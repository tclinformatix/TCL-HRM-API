"""
Login, tokens, logout, refresh, codes and password flows.
"""
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from authentication.models import AuthenticationLog, HRMUser, VerificationCode
from authentication.session_security import (
    PASSWORD_CHANGE_SCOPE, SCOPE_CLAIM, bump_auth_version, consume_code, default_password_for,
    generate_code, is_session_revoked, issue_tokens, revoke_session, set_default_password,
    token_rejection_reason,
)

from .base import SecurityTestCase

REFRESH_COOKIE = 'hrm_refresh'
AJAX = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}


def no_erp_calls():
    return mock.patch('authentication.views.notify_erp_session_revoked')


class LoginEnumerationTests(SecurityTestCase):

    def test_unknown_account_and_wrong_password_look_the_same(self):
        unknown = self.login(identifier='NOPE999', password='whatever')
        wrong = self.login(password='wrong-password')
        by_email = self.login(identifier='nobody@example.com', password='whatever')
        for response in (unknown, wrong, by_email):
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.data, {'error': 'Invalid credentials'})

    def test_inactive_employee_is_revealed_only_after_the_right_password(self):
        self.employee.employee_status = 'Inactive'
        self.employee.save()
        self.assertEqual(self.login(password='wrong').status_code, 401)
        response = self.login()
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('access', response.data)

    def test_blocked_user_cannot_log_in(self):
        self.user.is_blocked = True
        self.user.save()
        response = self.login()
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('access', response.data)

    def test_unverified_user_needs_the_password_before_an_email_is_sent(self):
        self.user.is_verified = False
        self.user.save()
        with mock.patch('authentication.views.send_verification_code', return_value=(True, 'ok')) as send:
            wrong = self.login(password='wrong')
            self.assertEqual(wrong.status_code, 401)
            self.assertNotIn('user_id', wrong.data)
            send.assert_not_called()

            right = self.login()
            self.assertEqual(right.status_code, 401)
            self.assertEqual(right.data['error'], 'Email not verified')
            send.assert_called_once()

    def test_successful_login_sets_an_httponly_refresh_cookie(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.data)
        cookie = response.cookies[REFRESH_COOKIE]
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['path'], '/api/auth/')
        self.assertEqual(cookie['samesite'], 'Lax')

    def test_access_token_carries_session_claims(self):
        token = AccessToken(self.login().data['access'])
        self.assertTrue(token['sid'])
        self.assertEqual(token['auth_version'], self.user.auth_version)
        self.assertIs(token['super_user'], False)

    @override_settings(AUTH_RETURN_REFRESH_IN_BODY=False)
    def test_refresh_token_can_be_kept_out_of_the_body(self):
        response = self.login()
        self.assertNotIn('refresh', response.data)
        self.assertIn(REFRESH_COOKIE, response.cookies)


class LoginRateLimitTests(SecurityTestCase):

    @override_settings(AUTH_RATE_LIMITS={'login_failures': (3, 900)})
    def test_repeated_failures_lock_the_identifier(self):
        for _ in range(3):
            self.assertEqual(self.login(password='wrong').status_code, 401)
        locked = self.login()  # even the right password
        self.assertEqual(locked.status_code, 429)
        self.assertTrue(AuthenticationLog.objects.filter(action='LOGIN_THROTTLED').exists())

    @override_settings(AUTH_RATE_LIMITS={'login_failures': (3, 900)})
    def test_lockout_applies_to_unknown_identifiers_too(self):
        for _ in range(3):
            self.login(identifier='GHOST1', password='x')
        self.assertEqual(self.login(identifier='GHOST1', password='x').status_code, 429)

    @override_settings(AUTH_RATE_LIMITS={'login_failures': (3, 900)})
    def test_success_resets_the_failure_count(self):
        self.login(password='wrong')
        self.login(password='wrong')
        self.assertEqual(self.login().status_code, 200)
        self.login(password='wrong')
        self.login(password='wrong')
        self.assertEqual(self.login().status_code, 200)

    @override_settings(AUTH_RATE_LIMITS={'login_ip': (2, 60)})
    def test_per_ip_limit(self):
        self.login(ip='10.9.9.9')
        self.login(ip='10.9.9.9')
        self.assertEqual(self.login(ip='10.9.9.9').status_code, 429)
        self.assertEqual(self.login(ip='10.9.9.10').status_code, 200)

    @override_settings(AUTH_RATE_LIMITS={'login_ip': (2, 60)}, TRUSTED_PROXY_COUNT=1)
    def test_a_forged_forwarded_for_does_not_escape_the_ip_limit(self):
        for fake in ('1.1.1.1', '2.2.2.2', '3.3.3.3'):
            response = self.client.post(
                '/api/auth/login/', {'identifier': 'x', 'password': 'y'}, format='json',
                REMOTE_ADDR='127.0.0.1', HTTP_X_FORWARDED_FOR=f'{fake}, 10.7.7.7',
            )
        self.assertEqual(response.status_code, 429)

    @override_settings(AUTH_RATE_LIMITS_ENABLED=False)
    def test_limits_can_be_switched_off(self):
        for _ in range(12):
            self.login(password='wrong')
        self.assertEqual(self.login().status_code, 200)


class TokenRevocationTests(SecurityTestCase):

    def _login_tokens(self):
        response = self.login()
        return response.data['access'], response.cookies[REFRESH_COOKIE].value

    def test_logout_revokes_the_access_token_immediately(self):
        access, _ = self._login_tokens()
        self.bearer(access)
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 200)
        with no_erp_calls() as notify:
            self.assertEqual(self.client.post('/api/auth/logout/', {}, format='json').status_code, 200)
        notify.assert_called_once_with(AccessToken(access)['sid'])
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 401)

    def test_logout_revokes_the_refresh_cookie(self):
        access, refresh = self._login_tokens()
        self.bearer(access)
        with no_erp_calls():
            response = self.client.post('/api/auth/logout/', {}, format='json')
        self.assertEqual(response.cookies[REFRESH_COOKIE].value, '')
        self.client.credentials()
        self.client.cookies[REFRESH_COOKIE] = refresh
        self.assertEqual(self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX).status_code, 401)

    def test_logout_with_only_the_cookie_still_revokes(self):
        _, refresh = self._login_tokens()
        self.client.cookies[REFRESH_COOKIE] = refresh
        with no_erp_calls():
            response = self.client.post('/api/auth/logout/', {}, format='json', **AJAX)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(is_session_revoked(RefreshToken(refresh, verify=False)['sid']))

    def test_cookie_only_logout_requires_the_ajax_header(self):
        _, refresh = self._login_tokens()
        self.client.cookies[REFRESH_COOKIE] = refresh
        self.assertEqual(self.client.post('/api/auth/logout/', {}, format='json').status_code, 403)

    def test_logout_ignores_someone_elses_refresh_token(self):
        _, other = self.make_employee_user('SEC002', 'sec002@example.com')
        victim_refresh = issue_tokens(other)
        access, _ = self._login_tokens()
        self.bearer(access)
        with no_erp_calls():
            self.client.post('/api/auth/logout/', {'refresh': str(victim_refresh)}, format='json')
        self.assertFalse(is_session_revoked(victim_refresh['sid']))

    def test_logout_is_not_open_to_anonymous_callers(self):
        self.assertEqual(self.client.post('/api/auth/logout/', {}, format='json').status_code, 401)

    def test_auth_version_bump_retires_every_session(self):
        first, _ = self._login_tokens()
        second, _ = self._login_tokens()
        bump_auth_version(self.user)
        for access in (first, second):
            self.bearer(access)
            self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 401)

    def test_a_stale_instance_cannot_lower_auth_version(self):
        stale = HRMUser.objects.get(pk=self.user.pk)
        bump_auth_version(self.user)
        stale.first_name = 'x'
        stale.save()
        self.user.refresh_from_db()
        self.assertEqual(self.user.auth_version, 1)

    def test_blocking_ends_existing_sessions(self):
        access, _ = self._login_tokens()
        self.user.is_blocked = True
        self.user.save()
        self.bearer(access)
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 401)

    def test_deactivating_ends_existing_sessions(self):
        access, _ = self._login_tokens()
        self.user.is_active = False
        self.user.save()
        self.bearer(access)
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 401)

    def test_rejection_reasons(self):
        token = issue_tokens(self.user).access_token
        self.assertIsNone(token_rejection_reason(self.user, token))
        revoke_session(token['sid'])
        self.assertEqual(token_rejection_reason(self.user, token), 'session_revoked')


class RefreshTests(SecurityTestCase):

    def _cookie(self):
        response = self.login()
        self.client.cookies[REFRESH_COOKIE] = response.cookies[REFRESH_COOKIE].value
        return response

    def test_cookie_refresh_rotates_and_keeps_the_session(self):
        first = self._cookie()
        response = self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AccessToken(response.data['access'])['sid'], AccessToken(first.data['access'])['sid'])
        self.assertNotEqual(response.cookies[REFRESH_COOKIE].value, first.cookies[REFRESH_COOKIE].value)

    def test_cookie_refresh_requires_the_ajax_header(self):
        self._cookie()
        self.assertEqual(self.client.post('/api/auth/token/refresh/', {}, format='json').status_code, 403)

    @override_settings(AUTH_TRUSTED_ORIGINS=['https://app.example.com'])
    def test_cookie_refresh_refuses_a_foreign_origin(self):
        self._cookie()
        response = self.client.post(
            '/api/auth/token/refresh/', {}, format='json', HTTP_ORIGIN='https://evil.example', **AJAX,
        )
        self.assertEqual(response.status_code, 403)

    @override_settings(AUTH_TRUSTED_ORIGINS=['https://app.example.com'])
    def test_cookie_refresh_accepts_the_apis_own_host_on_another_port(self):
        # Frontend :3000 and API :8000 on one dev machine, whatever its IP is today.
        self._cookie()
        response = self.client.post(
            '/api/auth/token/refresh/', {}, format='json', HTTP_ORIGIN='http://testserver:3000', **AJAX,
        )
        self.assertEqual(response.status_code, 200)

    def test_concurrent_refreshes_with_one_cookie_both_succeed(self):
        # Two tabs share the cookie; both send it before either sees the rotation.
        first = self._cookie()
        old = first.cookies[REFRESH_COOKIE].value
        winner = self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        successor = winner.cookies[REFRESH_COOKIE].value  # read before the client reuses the morsel
        self.client.cookies[REFRESH_COOKIE] = old
        late = self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        self.assertEqual(winner.status_code, 200)
        self.assertEqual(late.status_code, 200)
        self.assertNotEqual(successor, old)
        self.assertEqual(late.cookies[REFRESH_COOKIE].value, successor)
        self.assertEqual(AccessToken(late.data['access'])['sid'], AccessToken(first.data['access'])['sid'])

    def test_a_rotated_token_is_refused_once_the_grace_window_passes(self):
        from django.core.cache import cache
        from authentication.session_security import ROTATED_REFRESH_KEY
        old = self._cookie().cookies[REFRESH_COOKIE].value
        self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        cache.delete(ROTATED_REFRESH_KEY.format(RefreshToken(old, verify=False)['jti']))
        self.client.cookies[REFRESH_COOKIE] = old
        self.assertEqual(self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX).status_code, 401)

    def test_the_grace_window_does_not_outlive_logout(self):
        first = self._cookie()
        old = first.cookies[REFRESH_COOKIE].value
        self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        # The client now holds the rotated cookie.
        with no_erp_calls():
            self.client.post('/api/auth/logout/', {}, format='json', **AJAX)
        self.client.cookies[REFRESH_COOKIE] = old
        self.assertEqual(self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX).status_code, 401)

    def test_refresh_refuses_a_blocked_user(self):
        self._cookie()
        HRMUser.objects.filter(pk=self.user.pk).update(is_blocked=True)
        response = self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data['code'], 'user_blocked')

    def test_refresh_refuses_a_terminated_employee(self):
        self._cookie()
        EmployeeBasicInformationUpdate = type(self.employee).objects.filter(pk=self.employee.pk)
        EmployeeBasicInformationUpdate.update(employee_status='Inactive')
        response = self.client.post('/api/auth/token/refresh/', {}, format='json', **AJAX)
        self.assertEqual(response.status_code, 401)

    def test_old_frontend_body_refresh_still_works_during_transition(self):
        refresh = self.login().data['refresh']
        self.client.cookies.clear()  # only the body token, as the old frontend sends it
        response = self.client.post('/api/auth/token/refresh/', {'refresh': refresh}, format='json')
        self.assertEqual(response.status_code, 200)

    @override_settings(AUTH_ACCEPT_REFRESH_IN_BODY=False)
    def test_body_refresh_can_be_turned_off(self):
        refresh = self.login().data['refresh']
        self.client.cookies.clear()  # only the body token, as the old frontend sends it
        response = self.client.post('/api/auth/token/refresh/', {'refresh': refresh}, format='json')
        self.assertEqual(response.status_code, 401)

    def test_an_access_token_is_not_a_refresh_token(self):
        access = self.login().data['access']
        self.client.cookies.clear()  # only the body token, as the old frontend sends it
        response = self.client.post('/api/auth/token/refresh/', {'refresh': access}, format='json')
        self.assertEqual(response.status_code, 401)


class OneTimeCodeTests(SecurityTestCase):

    def test_codes_are_random_and_six_digits(self):
        codes = {generate_code(self.user, VerificationCode.PURPOSE_RESET) for _ in range(20)}
        self.assertGreater(len(codes), 15)
        self.assertTrue(all(len(code) == 6 and code.isdigit() for code in codes))

    def test_a_new_code_retires_the_previous_one(self):
        first = generate_code(self.user, VerificationCode.PURPOSE_RESET)
        second = generate_code(self.user, VerificationCode.PURPOSE_RESET)
        if first != second:
            self.assertFalse(consume_code(self.user, first, VerificationCode.PURPOSE_RESET))
        self.assertTrue(consume_code(self.user, second, VerificationCode.PURPOSE_RESET))

    def test_a_code_works_once(self):
        code = generate_code(self.user, VerificationCode.PURPOSE_RESET)
        self.assertTrue(consume_code(self.user, code, VerificationCode.PURPOSE_RESET))
        self.assertFalse(consume_code(self.user, code, VerificationCode.PURPOSE_RESET))

    def test_codes_are_bound_to_their_purpose(self):
        code = generate_code(self.user, VerificationCode.PURPOSE_VERIFY)
        self.assertFalse(consume_code(self.user, code, VerificationCode.PURPOSE_RESET))
        self.assertTrue(consume_code(self.user, code, VerificationCode.PURPOSE_VERIFY))

    def test_wrong_guesses_burn_the_code(self):
        code = generate_code(self.user, VerificationCode.PURPOSE_RESET)
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(5):
            self.assertFalse(consume_code(self.user, wrong, VerificationCode.PURPOSE_RESET))
        self.assertFalse(consume_code(self.user, code, VerificationCode.PURPOSE_RESET))

    def test_expired_codes_do_not_work(self):
        code = generate_code(self.user, VerificationCode.PURPOSE_RESET)
        VerificationCode.objects.filter(user=self.user).update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertFalse(consume_code(self.user, code, VerificationCode.PURPOSE_RESET))


class PasswordResetTests(SecurityTestCase):

    def _request(self, identifier):
        with mock.patch('authentication.views.PasswordResetRequestView._send_reset_email',
                        return_value=(True, 'sent', 1)):
            return self.client.post('/api/auth/password-reset/request/', {'identifier': identifier}, format='json')

    def test_request_reveals_nothing_about_the_account(self):
        known = self._request(self.user.username)
        unknown = self._request('NOBODY42')
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.data, unknown.data)
        self.assertNotIn('user_id', known.data)

    def test_confirm_with_identifier_resets_and_ends_sessions(self):
        access = self.login().data['access']
        with mock.patch('authentication.session_security.secrets.randbelow', return_value=424242):
            self._request(self.user.username)
        response = self.client.post('/api/auth/password-reset/confirm/', {
            'identifier': self.user.username, 'code': '424242',
            'new_password': 'N3w!Passw0rd-x', 'confirm_password': 'N3w!Passw0rd-x',
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.bearer(access)
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 401)
        self.client.credentials()
        self.assertEqual(self.login(password='N3w!Passw0rd-x').status_code, 200)

    def test_unknown_account_and_bad_code_share_one_answer(self):
        body = {'code': '123456', 'new_password': 'N3w!Passw0rd-x', 'confirm_password': 'N3w!Passw0rd-x'}
        unknown = self.client.post('/api/auth/password-reset/confirm/', {**body, 'identifier': 'NOBODY'}, format='json')
        bad = self.client.post('/api/auth/password-reset/confirm/', {**body, 'identifier': self.user.username},
                               format='json')
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(unknown.data, bad.data)

    @override_settings(AUTH_RATE_LIMITS={'email_identifier': (2, 3600)})
    def test_reset_emails_are_rate_limited(self):
        self._request(self.user.username)
        self._request(self.user.username)
        self.assertEqual(self._request(self.user.username).status_code, 429)

    @override_settings(AUTH_RATE_LIMITS={'code_ip': (3, 900)})
    def test_code_guessing_is_rate_limited_per_ip(self):
        body = {'identifier': self.user.username, 'code': '000000',
                'new_password': 'N3w!Passw0rd-x', 'confirm_password': 'N3w!Passw0rd-x'}
        for _ in range(3):
            self.client.post('/api/auth/password-reset/confirm/', body, format='json', REMOTE_ADDR='10.1.1.1')
        response = self.client.post('/api/auth/password-reset/confirm/', body, format='json', REMOTE_ADDR='10.1.1.1')
        self.assertEqual(response.status_code, 429)


class DefaultPasswordTests(SecurityTestCase):

    def setUp(self):
        super().setUp()
        set_default_password(self.user, self.employee)
        self.user.save()
        self.default = default_password_for(self.employee)

    def test_default_password_login_only_grants_a_password_change(self):
        response = self.login(password=self.default)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['password_change_required'])
        self.assertNotIn(REFRESH_COOKIE, response.cookies)
        token = AccessToken(response.data['access'])
        self.assertEqual(token[SCOPE_CLAIM], PASSWORD_CHANGE_SCOPE)

        self.bearer(response.data['access'])
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 403)
        self.assertEqual(
            self.client.get('/api/service_permission/permission-check/feature-permissions/').status_code, 403,
        )

    def test_changing_the_password_unlocks_the_account(self):
        access = self.login(password=self.default).data['access']
        self.bearer(access)
        response = self.client.post('/api/auth/change-password/', {
            'current_password': self.default, 'new_password': 'Fr3sh!Passw0rd',
            'confirm_new_password': 'Fr3sh!Passw0rd',
        }, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.data)
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)

        self.bearer(response.data['access'])
        self.assertEqual(self.client.get('/api/auth/get-user-details/').status_code, 200)

    def test_weak_new_passwords_are_refused(self):
        self.bearer(self.login(password=self.default).data['access'])
        response = self.client.post('/api/auth/change-password/', {
            'current_password': self.default, 'new_password': '12345678', 'confirm_new_password': '12345678',
        }, format='json')
        self.assertEqual(response.status_code, 400)

    def test_password_change_token_is_not_accepted_by_erp_validation(self):
        from authentication.utils.service_auth import TokenValidationView
        access = self.login(password=self.default).data['access']
        view = TokenValidationView()
        with mock.patch.object(TokenValidationView, 'validate_service_request', return_value=(True, None)):
            request = self.client_request({'token': access})
            response = view.post(request)
        self.assertEqual(response.status_code, 401)

    def client_request(self, data):
        import json
        from django.test import RequestFactory
        return RequestFactory().post('/api/auth/service/validate-token/', data=json.dumps(data),
                                     content_type='application/json')


class FlagDefaultPasswordsCommandTests(SecurityTestCase):

    def test_command_flags_only_default_passwords(self):
        from django.core.management import call_command
        employee2, user2 = self.make_employee_user('SEC003', 'sec003@example.com')
        user2.set_password(default_password_for(employee2))
        user2.save()

        call_command('flag_default_passwords', verbosity=0)
        user2.refresh_from_db()
        self.assertFalse(user2.must_change_password)  # report only

        call_command('flag_default_passwords', '--apply', verbosity=0)
        user2.refresh_from_db()
        self.user.refresh_from_db()
        self.assertTrue(user2.must_change_password)
        self.assertFalse(self.user.must_change_password)

    def test_revoke_sessions_command(self):
        from django.core.management import call_command
        call_command('revoke_sessions', '--users', self.user.username, '--apply', verbosity=0)
        self.user.refresh_from_db()
        self.assertEqual(self.user.auth_version, 1)


class ProfileTests(SecurityTestCase):

    def test_a_user_cannot_edit_someone_elses_profile(self):
        other, _ = self.make_employee_user('SEC004', 'sec004@example.com')
        self.bearer(self.login().data['access'])
        response = self.client.post('/api/auth/update-profile/', {
            'employee_id': other.employee_id, 'employee_first_name': 'Hacked',
        })
        self.assertEqual(response.status_code, 403)
        other.refresh_from_db()
        self.assertNotEqual(other.employee_first_name, 'Hacked')

    def test_a_user_can_edit_their_own_profile(self):
        self.bearer(self.login().data['access'])
        response = self.client.post('/api/auth/update-profile/', {
            'employee_id': self.employee.employee_id, 'employee_first_name': 'Renamed',
        })
        self.assertEqual(response.status_code, 200)
