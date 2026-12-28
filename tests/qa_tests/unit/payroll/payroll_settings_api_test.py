"""SET: reading a company's payroll settings (service_payroll/views/payroll/payroll_settings.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from rest_framework.test import APIRequestFactory, force_authenticate
from service_payroll.models import PayrollSettings
from service_payroll.views.payroll import payroll_settings as views

USER = SimpleNamespace(pk=1, id=1, is_authenticated=True, is_superuser=True, is_active=True)


def fetch(monkeypatch, params):
    def missing(**_):
        raise PayrollSettings.DoesNotExist("PayrollSettings matching query does not exist.")

    monkeypatch.setattr(views.PrivateUserData, "can_action", staticmethod(lambda *_: True))
    monkeypatch.setattr(PayrollSettings, "objects", SimpleNamespace(get=missing))
    request = APIRequestFactory().get("/company-payroll-settings/", params)
    force_authenticate(request, user=USER)
    view = views.PayrollSettingsViewSet.as_view({"get": "fetch_company_payroll_settings"})
    return view(request)


def test_company_id_is_required(monkeypatch):
    assert fetch(monkeypatch, {}).status_code == 400


@pytest.mark.xfail(raises=PayrollSettings.DoesNotExist,
                   reason="BUG-01: a company with no payroll settings yet gets HTTP 500")
def test_company_without_settings_is_answered_not_crashed(monkeypatch):
    assert fetch(monkeypatch, {"company_id": "2"}).status_code in (200, 404)
