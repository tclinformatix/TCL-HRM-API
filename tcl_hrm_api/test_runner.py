"""
Test runner that keeps the HRM suite off the live ERP server.

Every ERP client in this project derives its address from ``ERP_WEBHOOK_URL``, and the
test settings point that at the real ERP dev server. So a test that never mocked a client
was quietly calling ERP over HTTP: its result depended on whether ERP happened to be up and
what its database held, and the output filled with "No HRM task snapshot found" lines for
objects that only exist inside a test transaction. Only two modules patched the signatory
client at all.

This runner swaps the ``requests`` module those clients use for one that refuses
immediately with a ``ConnectionError`` — the same failure an unreachable ERP produces, which
every client already handles. A test that needs a real answer patches the client, exactly
as the tests that care already do; a patch applied inside a test sits on top of this one.

The signatory client's read circuit breaker is also held shut. It is module-global state:
one refused read would otherwise open it for sixty seconds and short-circuit a *later*
test's patched client, making that test's outcome depend on the order the suite ran in.
"""

from types import SimpleNamespace
from unittest import mock

import requests
from django.test.runner import DiscoverRunner

ERP_CLIENT_MODULES = (
    'signatory_bridge.client',
    'sync_provider.delivery',
    'service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client',
    'manage_permissions.service_client',
    'sync_provider.session_events',
)


def _refuse(*args, **kwargs):
    raise requests.exceptions.ConnectionError(
        "ERP is not reachable from the HRM test suite. Patch the client in the test "
        "that needs a response."
    )


class OfflineERPRunner(DiscoverRunner):

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        offline_requests = SimpleNamespace(
            get=_refuse, post=_refuse, put=_refuse, patch=_refuse, delete=_refuse,
            request=_refuse, exceptions=requests.exceptions,
        )
        self._erp_patchers = [
            mock.patch(f'{module}.requests', offline_requests)
            for module in ERP_CLIENT_MODULES
        ]
        # Deleting a loan, advance, payroll run or regularization request first asks ERP to
        # drop its approval chain, and the pre_delete signal refuses the delete if that call
        # fails. Refusing it here would make every delete test fail on a correct guard. No
        # test record has a chain in ERP, and for such a record ERP's real reply is this one
        # (HRMSignatoryDeleteApprovalsView), so the tests keep the answer they always got.
        self._erp_patchers.append(mock.patch(
            'signatory_bridge.client.ERPSignatoryClient.delete_approvals',
            return_value={'success': True, 'message': 'Nothing to delete.'},
        ))
        # The accounting client imports _breaker_trip by name, so its copy is patched too.
        self._erp_patchers += [
            mock.patch('signatory_bridge.client._breaker_trip'),
            mock.patch(
                'service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client'
                '._breaker_trip'
            ),
        ]
        for patcher in self._erp_patchers:
            patcher.start()

    def teardown_test_environment(self, **kwargs):
        for patcher in reversed(getattr(self, '_erp_patchers', [])):
            patcher.stop()
        super().teardown_test_environment(**kwargs)
