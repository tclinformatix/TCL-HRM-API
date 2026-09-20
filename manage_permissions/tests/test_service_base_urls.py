"""Which sibling services reconciliation will ask.

The function promises in its own docstring that "adding a second service must
never be able to break reconciliation of the first". It did not keep that
promise while the ERP fallback ran only when PERMISSION_REGISTRY_SERVICES was
entirely empty: naming any other service stopped ERP being reconciled, and the
symptom would have been ERP features drifting into orphans weeks later.
"""
from django.test import SimpleTestCase, override_settings

from manage_permissions.service_client import service_base_urls

ERP_WEBHOOK = 'https://erp.example.com/api/sync_consumer/webhook/'


class ServiceBaseUrlsTests(SimpleTestCase):

    @override_settings(PERMISSION_REGISTRY_SERVICES={}, ERP_WEBHOOK_URL=ERP_WEBHOOK)
    def test_erp_is_derived_from_the_webhook_when_nothing_is_configured(self):
        self.assertEqual(service_base_urls(), {'erp_service': 'https://erp.example.com'})

    @override_settings(
        PERMISSION_REGISTRY_SERVICES={'nexora_ai': 'http://ai.example.com'},
        ERP_WEBHOOK_URL=ERP_WEBHOOK,
    )
    def test_adding_a_second_service_does_not_drop_erp(self):
        self.assertEqual(service_base_urls(), {
            'erp_service': 'https://erp.example.com',
            'nexora_ai': 'http://ai.example.com',
        })

    @override_settings(
        PERMISSION_REGISTRY_SERVICES={'erp_service': 'https://explicit.example.com'},
        ERP_WEBHOOK_URL=ERP_WEBHOOK,
    )
    def test_an_explicit_erp_entry_still_overrides_the_derivation(self):
        self.assertEqual(service_base_urls(),
                         {'erp_service': 'https://explicit.example.com'})

    @override_settings(
        PERMISSION_REGISTRY_SERVICES={'nexora_ai': ''},
        ERP_WEBHOOK_URL=ERP_WEBHOOK,
    )
    def test_a_service_with_no_url_is_dropped_rather_than_asked(self):
        self.assertEqual(service_base_urls(), {'erp_service': 'https://erp.example.com'})

    @override_settings(PERMISSION_REGISTRY_SERVICES={}, ERP_WEBHOOK_URL=None)
    def test_no_webhook_and_no_config_means_no_services(self):
        self.assertEqual(service_base_urls(), {})

    @override_settings(
        PERMISSION_REGISTRY_SERVICES={'nexora_ai': 'http://ai.example.com/'},
        ERP_WEBHOOK_URL=ERP_WEBHOOK,
    )
    def test_trailing_slashes_are_stripped(self):
        """The caller appends an absolute path, so a trailing slash would
        produce '//api/...'."""
        self.assertEqual(service_base_urls()['nexora_ai'], 'http://ai.example.com')
