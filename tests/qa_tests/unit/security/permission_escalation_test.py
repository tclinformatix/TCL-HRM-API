"""SEC: nobody can give themselves access they do not hold (manage_permissions/escalation.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from manage_permissions import escalation


def person(pk="a", superuser=False, authenticated=True):
    return SimpleNamespace(pk=pk, is_superuser=superuser, is_authenticated=authenticated)


def permission(name):
    feature, action = name.split(":")
    return SimpleNamespace(feature=SimpleNamespace(name=feature), action=SimpleNamespace(name=action))


@pytest.fixture(autouse=True)
def holds(monkeypatch):
    """The actor holds employee:view and the role 7."""
    monkeypatch.setattr(escalation, "permission_cache",
                        SimpleNamespace(get_effective_set=lambda _user: {"employee:view"}))
    monkeypatch.setattr(escalation, "_active_role_ids", lambda _user: {"7"})


def refused(actor, wanted, **to):
    return escalation.escalation_response(actor, [permission(w) for w in wanted], **to)


def test_granting_yourself_something_new_is_refused_and_named():
    answer = refused(person(), ["employee:view", "payroll:approve"], target_user=person())
    assert answer.status_code == 403 and answer.data["permissions"] == ["payroll:approve"]


def test_adding_to_a_role_you_hold_is_refused():
    assert refused(person(), ["payroll:approve"], target_role_ids=[7]).status_code == 403


@pytest.mark.parametrize("actor, wanted, to", [
    (person(), ["employee:view"], {"target_user": person()}),
    (person(), ["payroll:approve"], {"target_user": person("b")}),
    (person(), ["payroll:approve"], {"target_role_ids": [8]}),
    (person(superuser=True), ["payroll:approve"], {"target_user": person()}),
    (person(), ["payroll:approve"], {})])
def test_allowed_grants(actor, wanted, to):
    assert refused(actor, wanted, **to) is None
