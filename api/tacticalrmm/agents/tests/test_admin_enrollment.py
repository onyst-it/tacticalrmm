"""Use synthetic inventory and mock receipts. No endpoint or live key access."""

import base64
import hashlib
import json
from unittest.mock import AsyncMock, patch

import pytest
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from agents import overview_vault as vault
from agents.models import Agent, ManagedRotation, WindowsOverview
from agents.rotation import admin_allowed, advance, expose
from apiv3.windows_overview import WindowsReport
from clients.models import Client, Site
from core.models import CoreSettings

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(tmp_path, monkeypatch):
    CoreSettings.objects.get_or_create()
    owner = User.objects.create(username="manager", is_superuser=True)
    agent = Agent.objects.create(
        agent_id="unit-asset",
        hostname="Synthetic",
        plat="windows",
        version="2.12.0.16",
        last_seen=timezone.now(),
        site=Site.objects.create(
            name="West", client=Client.objects.create(name="Test")
        ),
    )
    User.objects.create(username="endpoint", agent=agent)
    policy = tmp_path / "operators.json"
    policy.write_text(json.dumps({"operators": [owner.pk]}))
    monkeypatch.setenv("TRMM_MANAGED_ADMIN_FILE", str(policy))
    monkeypatch.setattr(vault, "public_spki", lambda: "test-recipient")
    return owner, agent, policy


def report(a, **extra):
    data = {"collected": timezone.now().isoformat(), **extra}
    req = APIRequestFactory().post("/", data, format="json")
    force_authenticate(req, user=a.user)
    return WindowsReport.as_view()(req)


def ready(a):
    res = report(a, admin_setup="request")
    assert res.status_code == 200
    assert res.data == dict(
        agent=a.agent_id, client=a.site.client_id, recipient="test-recipient"
    )
    assert "no-store" in res["Cache-Control"]
    binding = hashlib.sha256(
        f"admin-v1:{a.agent_id}:{a.site.client_id}:test-recipient".encode()
    ).hexdigest()
    assert report(a, admin_setup="ready", admin_binding=binding).status_code == 204
    return binding


@pytest.mark.parametrize("upgrade", [False, True])
def test_start_once_and_confirm(setup, upgrade):
    owner, a, _ = setup
    if upgrade:
        a.version = "2.12.0.15"
        a.save()
        assert report(a, admin_setup="request").status_code == 204
        assert not ManagedRotation.objects.exists()
        a.version = "2.12.0.16"
        a.save()
    assert not admin_allowed(owner, a)
    binding = ready(a)
    row = ManagedRotation.objects.get()
    assert (
        row.operator == owner
        and row.phase == "prepare"
        and row.client == a.site.client_id
    )
    rid = row.pending_id
    ready(a)
    assert report(a).status_code == 204
    row.refresh_from_db()
    assert row.pending_id == rid
    assert not admin_allowed(owner, a)
    prepared = dict(
        status="prepared", rotation_id=rid, sealed=base64.b64encode(b"a" * 512).decode()
    )
    applied = dict(status="applied", rotation_id=rid)
    ack = dict(status="committed", rotation_id=rid)
    replies = AsyncMock(side_effect=[prepared, applied, ack])
    with patch.object(Agent, "nats_cmd", replies):
        advance(row.pk)
    assert replies.call_count == 3
    assert all(
        item.args[0]["payload"]["admin_binding"] == binding
        for item in replies.call_args_list
    )
    row.refresh_from_db()
    assert row.phase == "idle" and row.active_id == rid and not row.due
    ready(a)
    row.refresh_from_db()
    assert row.phase == "idle" and not row.pending_id and not row.due
    before = timezone.now()
    due = expose(row, owner)
    assert 86399 < (due - before).total_seconds() < 86402
    assert expose(row, owner) == due


@pytest.mark.parametrize("state", ["disabled", "missing", "review", "unsupported"])
def test_blocked_states_never_initialize(setup, state):
    _, a, _ = setup
    assert (
        report(
            a,
            admin_setup=state,
            admin_rotation_enabled=True,
            admin_managed_client=a.site.client_id,
        ).status_code
        == 204
    )
    stored = WindowsOverview.objects.get().report
    assert stored["admin_setup"] == state and stored["admin_rotation_enabled"] is False
    assert "admin_managed_client" not in stored
    assert not ManagedRotation.objects.exists()


def test_no_cross_client_or_unverified_recipient(setup):
    owner, a, policy = setup
    assert report(a, admin_setup="ready", admin_binding="a" * 64).status_code == 204
    assert WindowsOverview.objects.get().report["admin_setup"] == "review"
    with patch.object(vault, "public_spki", side_effect=PermissionDenied):
        assert report(a, admin_setup="request").status_code == 204
        assert WindowsOverview.objects.get().report["admin_setup"] == "vault"
    assert not ManagedRotation.objects.exists()
    ready(a)
    row = ManagedRotation.objects.get()
    policy.write_text(json.dumps({"operators": [owner.pk], "automatic_admin": False}))
    with patch.object(Agent, "nats_cmd", AsyncMock()) as remote:
        advance(row.pk)
        remote.assert_not_called()
    policy.write_text(json.dumps({"operators": [owner.pk]}))
    a.site = Site.objects.create(
        name="Other", client=Client.objects.create(name="Second")
    )
    a.save()
    assert report(a, admin_setup="request").status_code == 204
    row.refresh_from_db()
    assert (
        row.client != a.site.client_id
        and WindowsOverview.objects.get().report["admin_setup"] == "review"
    )


def test_policy_denial_and_legacy_pilot(setup):
    owner, a, policy = setup
    for cfg in (
        {"operators": []},
        {"operators": [a.user.pk]},
        {"operators": [owner.pk], "agents": {a.agent_id: 0}},
    ):
        policy.write_text(json.dumps(cfg))
        assert report(a, admin_setup="request").status_code == 204
        assert WindowsOverview.objects.get().report["admin_setup"] == "policy"
    assert not ManagedRotation.objects.exists()
    policy.write_text(
        json.dumps({"operators": [owner.pk], "agents": {a.agent_id: a.site.client_id}})
    )
    row = ManagedRotation.objects.create(
        agent=a,
        client=a.site.client_id,
        kind="admin",
        operator=owner,
        active_id="a" * 32,
        current_envelope=b"fixture",
    )
    assert (
        report(a, admin_setup="manual", admin_rotation_enabled=True).status_code == 204
    )
    assert WindowsOverview.objects.get().report["admin_rotation_enabled"] is True
    row.refresh_from_db()
    assert (
        row.active_id == "a" * 32
        and row.current_envelope == b"fixture"
        and not row.pending_id
    )
    assert admin_allowed(owner, a)
    a.plat = "linux"
    a.save()
    assert report(a, admin_setup="request").status_code == 404


def test_missing_then_eligible_and_failed_exchange(setup):
    _, a, _ = setup
    report(a, admin_setup="missing")
    assert report(a, admin_setup="request").status_code == 200
    assert WindowsOverview.objects.get().report["admin_setup"] == "missing"
    assert not ManagedRotation.objects.exists()
    ready(a)
    row = ManagedRotation.objects.get()
    assert row.phase == "prepare"
    report(a, admin_setup="disabled")
    with patch.object(Agent, "nats_cmd", AsyncMock()) as remote:
        advance(row.pk)
        remote.assert_not_called()
    ready(a)
    assert ManagedRotation.objects.get().pending_id == row.pending_id


def test_no_actor_crossover_or_extra_permissions(setup):
    owner, a, _ = setup
    req = APIRequestFactory().post("/", {"admin_setup": "request"}, format="json")
    assert WindowsReport.as_view()(req).status_code == 401
    force_authenticate(req, user=owner)
    assert WindowsReport.as_view()(req).status_code == 404
    assert report(a, admin_binding="bad", admin_setup="ready").status_code == 400
    assert (
        report(
            a, admin_setup="ready", admin_managed_client=a.site.client_id
        ).status_code
        == 204
    )
    assert not ManagedRotation.objects.exists()
    assert "admin_managed_client" not in WindowsOverview.objects.get().report
