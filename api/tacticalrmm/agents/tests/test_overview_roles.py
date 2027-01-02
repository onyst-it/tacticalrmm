"""Role boundaries and audit durability using synthetic records only."""

import base64
import json
from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.apps import apps
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from knox.models import AuthToken
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Role, User
from accounts.serializers import RoleSerializer
from agents import overview_vault as vault
from agents.models import Agent, ManagedRotation, WindowsOverview
from agents.rotation import SecurityOverview, advance, rotation_deadline
from automation.tasks import advance_rotation, process_due, retry_admin_checkins
from clients.models import Client, Site
from core.models import CoreSettings
from logs.models import AuditLog
from tacticalrmm.constants import AuditActionType

pytestmark = pytest.mark.django_db
ADMIN = "View Local Admin Password"
RECOVERY = "View BitLocker Recovery Keys"


def call(user, agent, action=None, *, session=None, **extra):
    factory = APIRequestFactory()
    request = (
        factory.get("/")
        if action is None
        else factory.post("/", {"action": action, **extra}, format="json")
    )
    force_authenticate(request, user=user, token=session)
    return SecurityOverview.as_view()(request, agent_id=agent.agent_id)


def events(user):
    return AuditLog.objects.filter(
        action=AuditActionType.VIEW,
        username=user.username,
        message__startswith="Windows Overview - ",
    ).order_by("pk")


@pytest.fixture
def device(tmp_path, monkeypatch):
    cache.clear()
    owner = User.objects.create(username="test-manager", is_superuser=True)
    agent = Agent.objects.create(
        hostname="Synthetic",
        agent_id="test-overview-windows-asset",
        site=Site.objects.create(client=Client.objects.create(name="Unit"), name="Lab"),
    )
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {"operators": [owner.pk], "agents": {agent.agent_id: agent.site.client_id}}
        )
    )
    monkeypatch.setenv("TRMM_MANAGED_ADMIN_FILE", str(policy))
    monkeypatch.setattr(vault, "verified", lambda request: True)
    monkeypatch.setattr(vault, "public_spki", lambda: "test-public")
    monkeypatch.setattr(
        vault, "for_session", lambda request, agent, records, admin: records
    )
    ManagedRotation.objects.create(
        agent=agent,
        client=agent.site.client_id,
        operator=owner,
        kind="admin",
        active_id="a" * 32,
        current_envelope=b"test-envelope",
        last_confirmed=timezone.now(),
    )
    WindowsOverview.objects.create(
        agent=agent,
        reported_at=timezone.now(),
        recovery_client=agent.site.client_id,
        recovery_records=[{"drive": "C:", "id": "fixture-id", "sealed": "fixture-box"}],
    )
    return owner, agent


def test_previous_backend_can_create_roles_without_overview_access():
    state = MigrationExecutor(connection).loader.project_state(
        [("accounts", "0044_copy_mesh_permission_to_file_browser")]
    )
    previous = state.apps.get_model("accounts", "Role")
    old_role = previous.objects.create(name="Prior application", can_list_agents=True)
    role = Role.objects.get(pk=old_role.pk)
    assert role.can_list_agents
    assert not role.can_view_local_admin_password
    assert not role.can_view_bitlocker_recovery_keys


def test_roles_are_unassigned_and_migration_preserves_existing_permissions():
    migration = import_module("accounts.migrations.0045_overview_view_roles")
    for name, admin in ((ADMIN, True), (RECOVERY, False)):
        role = Role.objects.get(name=name)
        assert not role.users.exists()
        data = RoleSerializer(role).data
        assert data["can_view_local_admin_password"] is admin
        assert data["can_view_bitlocker_recovery_keys"] is not admin
        assert data["can_list_agents"] and not data["can_edit_agent"]
        assert not role.is_superuser
    Role.objects.filter(name=ADMIN).update(can_view_local_admin_password=False)
    migration.add_view_roles(apps, SimpleNamespace(connection=connection))
    assert not Role.objects.get(name=ADMIN).can_view_local_admin_password


@pytest.mark.parametrize("name,admin", [(ADMIN, True), (RECOVERY, False)])
def test_one_permission_never_grants_the_other_or_editing(device, name, admin):
    manager, agent = device
    viewer = User.objects.create(username="reader", role=Role.objects.get(name=name))
    status = call(viewer, agent).data
    assert status["can_view_admin"] is admin
    assert status["can_view_recovery"] is not admin
    assert not status["operator"] and not status["can_initialize_admin"]
    assert not status["can_add_recovery"] and not status["editable"]
    assert bool(status["records"]) is not admin
    assert "fixture-box" not in str(status)
    assert not events(viewer).exists()
    for action in ("initialize", "escrow"):
        assert call(viewer, agent, action).status_code == 403
    for action in ("reveal", "recovery"):
        expected = 200 if (action == "reveal") == admin else 403
        assert (
            call(viewer, agent, action, recipient="test-recipient").status_code
            == expected
        )
    row = ManagedRotation.objects.get(agent=agent)
    assert row.operator == manager and bool(row.due) is admin
    audits = list(events(viewer))
    assert len(audits) == 2
    assert "Local admin password" in audits[0].message
    assert "BitLocker recovery" in audits[1].message
    assert ("released" in audits[0].message) is admin
    assert ("denied" in audits[1].message) is admin
    for audit in audits:
        assert audit.agent == agent.hostname and audit.agent_id == agent.agent_id
        assert not audit.debug_info and not audit.before_value and not audit.after_value
        assert "fixture" not in audit.message and "test-recipient" not in audit.message


@pytest.mark.parametrize("mode", ["user", "role", "combined", "edit-only"])
def test_existing_and_new_assets_use_effective_role_without_a_device_list(device, mode):
    owner, agent = device
    role = Role.objects.create(
        name="Scoped user",
        can_list_agents=True,
        is_superuser=mode == "role",
        can_view_local_admin_password=mode == "combined",
        can_view_bitlocker_recovery_keys=mode == "combined",
        can_edit_agent=mode == "edit-only",
    )
    user = (
        owner if mode == "user" else User.objects.create(username="second", role=role)
    )
    fresh = Agent.objects.create(
        hostname="New", agent_id="new-windows-test", site=agent.site
    )
    for target in (agent, fresh):
        status = call(user, target).data
        assert status["can_view_admin"] is (mode != "edit-only")
        assert status["can_view_recovery"] is (mode != "edit-only")
        assert status["can_add_recovery"] is (mode in ("user", "role"))
    assert not WindowsOverview.objects.filter(agent=fresh).exists()
    assert not ManagedRotation.objects.filter(agent=fresh).exists()
    expected = 403 if mode == "edit-only" else 200
    for action in ("reveal", "recovery"):
        assert call(user, agent, action).status_code == expected


def test_denial_or_rollback_does_not_change_rotation_or_erase_audit(device):
    user, agent = device
    with patch.object(
        vault, "for_session", side_effect=PermissionDenied("test-private")
    ):
        assert call(user, agent, "reveal").status_code == 403
    assert not ManagedRotation.objects.get(agent=agent).due
    ManagedRotation.objects.filter(agent=agent).update(phase="prepare")
    assert call(user, agent, "reveal").status_code == 409
    with patch.object(vault, "verified", return_value=False):
        assert call(user, agent).data["relogin"]
        assert call(user, agent, "recovery").status_code == 403
    assert [entry.message.split()[-1] for entry in events(user)] == [
        "denied.",
        "unavailable.",
        "denied.",
    ]


def test_audit_failure_rolls_back_admin_deadline(device):
    user, agent = device
    with patch.object(AuditLog.objects, "create", side_effect=RuntimeError("test")):
        with pytest.raises(RuntimeError):
            call(user, agent, "reveal")
    assert not ManagedRotation.objects.get(agent=agent).due


def test_client_move_and_scope_are_enforced_even_with_both_permissions(device):
    user, agent = device
    CoreSettings.objects.get_or_create()
    reader = Role.objects.create(
        name="Other client",
        can_list_agents=True,
        can_view_local_admin_password=True,
        can_view_bitlocker_recovery_keys=True,
    )
    reader.can_view_clients.add(agent.site.client)
    other = User.objects.create(username="other", role=reader)
    agent.site = Site.objects.create(
        client=Client.objects.create(name="Elsewhere"), name="Other"
    )
    agent.save()
    assert call(other, agent).status_code == 403
    assert call(other, agent, "recovery").status_code == 403
    assert "denied" in events(other).get().message
    assert not call(user, agent).data["records"]
    assert call(user, agent, "recovery").status_code == 403
    assert call(user, agent, "reveal").status_code == 409
    WindowsOverview.objects.filter(agent=agent).update(recovery_client=None)
    assert call(user, agent, "recovery").status_code == 403


def test_fresh_asset_checks_role_session_and_revocation_without_device_entry(
    settings, tmp_path, monkeypatch
):
    settings.DEBUG = settings.DEMO = False
    settings.CACHES = {
        "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    }
    monkeypatch.setattr(User, "is_sso_user", False)
    monkeypatch.setattr(vault, "public_spki", lambda: "test-public")
    user = User.objects.create(
        username="scoped-reader",
        role=Role.objects.get(name=RECOVERY),
        totp_key="fixture",
    )
    session = AuthToken(user=user, digest="test-session")
    policy = tmp_path / "operators.json"
    monkeypatch.setenv("TRMM_MANAGED_ADMIN_FILE", str(policy))
    agent = Agent.objects.create(
        hostname="New",
        agent_id="synthetic-asset-with-no-records",
        site=Site.objects.create(client=Client.objects.create(name="Lab"), name="Test"),
    )
    assert call(user, agent, session=session).data["operator_approval_required"]
    policy.write_text(json.dumps({"operators": [user.pk]}))
    assert call(user, agent, session=session).data["relogin"]
    vault.mark_login(user, session)
    status = call(user, agent, session=session).data
    assert status["can_view_recovery"] and not status["can_view_admin"]
    assert call(user, agent, "recovery", session=session).data == []
    assert not WindowsOverview.objects.filter(agent=agent).exists()
    assert "no records" in events(user).get().message
    policy.unlink()
    assert call(user, agent, "recovery", session=session).status_code == 403
    assert events(user).count() == 2


def test_reveal_shortens_weekly_deadline_without_extending_it(device, monkeypatch):
    owner, agent = device
    row = ManagedRotation.objects.get(agent=agent, kind="admin")
    first = timezone.now()
    row.last_confirmed = first - timedelta(days=1)
    row.save(update_fields=["last_confirmed"])
    when = first
    monkeypatch.setattr(timezone, "now", lambda: when)
    Agent.objects.filter(pk=agent.pk).update(last_seen=when)
    WindowsOverview.objects.filter(agent=agent).update(
        report={"admin_rotation_enabled": True}, reported_at=when
    )

    with patch.object(Agent, "nats_cmd") as remote:
        assert call(owner, agent).data["due"] == first + timedelta(days=6)
        assert call(owner, agent, "recovery").status_code == 200
        advance(row.pk)
        row.refresh_from_db()
        assert row.due is None and row.phase == "idle"

        assert call(owner, agent, "reveal").status_code == 200
        deadline = first + timedelta(hours=24)
        row.refresh_from_db()
        assert row.due == deadline
        when = deadline - timedelta(seconds=1)
        Agent.objects.filter(pk=agent.pk).update(last_seen=when)
        WindowsOverview.objects.filter(agent=agent).update(reported_at=when)
        assert call(owner, agent, "reveal").status_code == 200
        advance(row.pk)
        row.refresh_from_db()
        assert row.due == deadline and row.phase == "idle"

        when = deadline + timedelta(days=3)
        Agent.objects.filter(pk=agent.pk).update(last_seen=None)
        advance(row.pk)
        row.refresh_from_db()
        assert row.due == deadline and row.phase == "idle"
        remote.assert_not_called()


def test_weekly_deadline_wins_over_late_reveal_and_excludes_rustdesk(
    device, monkeypatch
):
    owner, agent = device
    row = ManagedRotation.objects.get(agent=agent, kind="admin")
    deadline = row.last_confirmed + timedelta(days=7)
    when = deadline - timedelta(minutes=5)
    monkeypatch.setattr(timezone, "now", lambda: when)
    assert call(owner, agent, "reveal").data["due"] == deadline
    row.refresh_from_db()
    assert rotation_deadline(row) == deadline
    other = ManagedRotation.objects.create(
        agent=agent,
        kind="rustdesk",
        client=agent.site.client_id,
        operator=owner,
        active_id="b" * 32,
        last_confirmed=when - timedelta(days=30),
    )
    assert rotation_deadline(other) is None
    with patch.object(advance_rotation, "apply_async") as queue, patch(
        "automation.jobs.sweep"
    ):
        process_due()
        queue.assert_not_called()
        when = deadline
        process_due()
        queue.assert_called_once_with(args=(row.pk,), expires=55)


def test_unrevealed_weekly_renewal_defers_until_new_heartbeat(device, monkeypatch):
    owner, agent = device
    row = ManagedRotation.objects.get(agent=agent, kind="admin")
    when = row.last_confirmed + timedelta(days=7)
    monkeypatch.setattr(timezone, "now", lambda: when)
    Agent.objects.filter(pk=agent.pk).update(last_seen=None)
    assert call(owner, agent).data["due"] == when
    with patch.object(advance_rotation, "apply_async") as queue, patch(
        "automation.jobs.sweep"
    ):
        process_due()
        queue.assert_called_once_with(args=(row.pk,), expires=55)
    with patch.object(Agent, "nats_cmd") as remote:
        advance(row.pk)
        remote.assert_not_called()
    row.refresh_from_db()
    assert row.phase == "idle" and not row.due
    assert rotation_deadline(row) == when

    def heartbeat():
        Agent.objects.filter(pk=agent.pk).update(last_seen=when)
        WindowsOverview.objects.filter(agent=agent).update(
            report={"admin_rotation_enabled": True}, reported_at=when
        )

    requests = []

    async def fixture(message, timeout):
        p = message["payload"]
        requests.append((p["phase"], p["rotation_id"]))
        response = {"rotation_id": p["rotation_id"]}
        if p["phase"] == "commit":
            return dict(response, status="committed")
        assert p["kind"] == "admin_renewal"
        if len(requests) in (1, 3):
            return dict(response, status="session_deferred")
        if p["phase"] == "prepare":
            return dict(
                response,
                status="prepared",
                sealed=base64.b64encode(b"s" * 512).decode(),
            )
        return dict(response, status="applied")

    heartbeat()
    with patch.object(Agent, "nats_cmd", side_effect=fixture), patch.object(
        advance_rotation, "apply_async"
    ) as queue:
        for phase in ("prepare", "apply"):
            advance(row.pk)
            row.refresh_from_db()
            assert row.phase == phase and row.retry_at == when
            assert bytes(row.current_envelope) == b"test-envelope"
            assert row.active_id == "a" * 32
            count = len(requests)
            advance(row.pk)
            assert len(requests) == count
            retry_admin_checkins()
            queue.assert_not_called()
            when += timedelta(seconds=40)
            heartbeat()
            retry_admin_checkins()
            queue.assert_called_once_with(args=(row.pk,), expires=10)
            queue.reset_mock()
        advance(row.pk)
    row.refresh_from_db()
    assert [step for step, _ in requests] == [
        "prepare",
        "prepare",
        "apply",
        "apply",
        "commit",
    ]
    assert {rid for _, rid in requests} == {row.active_id}
    assert row.phase == "idle" and not row.due and not row.retry_at
    assert row.last_confirmed == when
    assert rotation_deadline(row) == when + timedelta(days=7)
