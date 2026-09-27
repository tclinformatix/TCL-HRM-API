"""Production settings refuse weak signing keys; login tokens can have their own key."""

import importlib
import os
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

STRONG = 's' * 64
OTHER_STRONG = 'j' * 64


class SigningKeySettingsTests(SimpleTestCase):

    def _load(self, module, **env):
        with mock.patch.dict(os.environ, env):
            try:
                importlib.reload(importlib.import_module('tcl_hrm_api.settings.base'))
                return importlib.reload(importlib.import_module(module))
            finally:
                self.addCleanup(importlib.reload, importlib.import_module('tcl_hrm_api.settings.base'))

    def _without_jwt_key(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('JWT_SIGNING_KEY', None)

    def test_production_refuses_placeholder_and_short_keys(self):
        self._without_jwt_key()
        for key in ('django-insecure-' + 'x' * 60, 'short-key'):
            with self.subTest(key=key[:16]), self.assertRaises(ImproperlyConfigured):
                self._load('tcl_hrm_api.settings.prod', SECRET_KEY=key)

    def test_production_refuses_a_weak_jwt_key_even_with_a_strong_secret_key(self):
        with self.assertRaises(ImproperlyConfigured):
            self._load('tcl_hrm_api.settings.prod', SECRET_KEY=STRONG, JWT_SIGNING_KEY='weak')

    def test_tokens_are_signed_with_the_jwt_key_when_set(self):
        prod = self._load('tcl_hrm_api.settings.prod', SECRET_KEY=STRONG, JWT_SIGNING_KEY=OTHER_STRONG)
        self.assertEqual(prod.SIMPLE_JWT['SIGNING_KEY'], OTHER_STRONG)
        self.assertFalse(prod.DEBUG)

    def test_tokens_fall_back_to_the_secret_key(self):
        self._without_jwt_key()
        prod = self._load('tcl_hrm_api.settings.prod', SECRET_KEY=STRONG)
        self.assertEqual(prod.SIMPLE_JWT['SIGNING_KEY'], STRONG)

    def test_a_missing_secret_key_is_refused_everywhere(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('SECRET_KEY', None)
        with mock.patch('dotenv.load_dotenv'), self.assertRaises(ImproperlyConfigured):
            importlib.reload(importlib.import_module('tcl_hrm_api.settings.base'))
