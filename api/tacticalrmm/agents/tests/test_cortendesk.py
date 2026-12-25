import json
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Role, User
from agents.cortendesk import AddressBook, CortenDeskConfig, CortenDeskError
from agents.cortendesk_views import CortenDeskAction, CortenDeskStatus
from agents.models import Agent, CortenDeskLink, WindowsOverview
from clients.models import Client, Site
from logs.models import AuditLog


@pytest.fixture
def configuration(tmp_path, monkeypatch):
    def configure(client_id=1, operator_id=1, **overrides):
        path = tmp_path / "cortendesk.json"
        path.write_text(
            json.dumps(
                {
                    "origin": "https://desk.example.test",
                    "client_api_origin": "https://desk-client.example.test",
                    "automation_origin": "https://desk-automation.example.test:8443",
                    "client_books": {str(client_id): 7},
                    "operator_ids": [operator_id],
                    "pilot_agent_ids": ["desk-pilot"],
                    "id_server": "desk.example.test:21116",
                    "relay_server": "desk.example.test:21117",
                    "public_key": "public-key",
                    "client_sha256": "a" * 64,
                    "client_library_sha256": "b" * 64,
                    "token": "example-server-token-for-tests",
                    "vault_key": Fernet.generate_key().decode("ascii"),
                    **overrides,
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("TRMM_CORTENDESK_CONFIG_FILE", str(path))
        return CortenDeskConfig.load()

    return configure


@pytest.fixture
def pilot(configuration):
    client = Client.objects.create(name="Allowed client")
    site = Site.objects.create(name="Test", client=client)
    agent = Agent.objects.create(
        agent_id="desk-pilot",
        hostname="PILOT",
        last_seen=timezone.now(),
        site=site,
        plat="windows",
    )
    WindowsOverview.objects.create(
        agent=agent,
        reported_at=timezone.now(),
        report={"rustdesk_rotation_enabled": True},
    )
    role = Role.objects.create(
        name="Technician", can_list_agents=True, can_use_mesh=True
    )
    role.can_view_clients.add(client)
    operator = User.objects.create(username="operator", role=role)
    config = configuration(
        client_id=client.pk, operator_id=operator.pk, allow_cli_password_rotation=True
    )
    return agent, operator, config


def call(agent, user, action=None):
    factory = APIRequestFactory()
    if action is None:
        req = factory.get("/cortendesk/")
        view = CortenDeskStatus.as_view()
    else:
        payload = {"action": action}
        if action == "link":
            payload["rustdesk_id"] = "Pilot123"
        req = factory.post("/cortendesk/action/", payload, format="json")
        view = CortenDeskAction.as_view()
    force_authenticate(req, user=user)
    return view(req, agent_id=agent.agent_id)


@pytest.mark.django_db
def test_stock_link_and_launchers_work_with_rotation_disabled(pilot, configuration):
    agent, operator, _ = pilot
    configuration(client_id=agent.site.client_id, operator_id=operator.pk)
    rpc = AsyncMock(return_value={"status": "ok", "id": "Pilot123"})
    with (
        patch.object(Agent, "nats_cmd", rpc),
        patch.object(AddressBook, "check_shared") as book,
    ):
        assert call(agent, operator, "link").status_code == 204
        status = call(agent, operator)
        assert status.data["state"] == "linked"
        assert status.data["allow_cli_password_rotation"] is False
        assert status.data["desktop_url"] == "rustdesk://connection/new/Pilot123"
        assert (
            status.data["web_url"] == "https://desk.example.test/webclient?id=Pilot123"
        )
        assert call(agent, operator, "rotate").status_code == 409
        assert not CortenDeskLink.objects.get(agent=agent).pending_password
        rpc.assert_awaited_once()
        probe = rpc.call_args.args[0]
        assert probe["func"] == "cortendesk_probe"
        assert "password" not in probe["payload"]
        book.assert_not_called()


@pytest.mark.django_db
def test_missing_opt_in_keeps_existing_link_available(pilot):
    from agents.models import ManagedRotation

    agent, operator, _ = pilot
    WindowsOverview.objects.filter(agent=agent).delete()
    rpc = AsyncMock(side_effect=rotation_rpc)
    with patch.object(Agent, "nats_cmd", rpc):
        assert call(agent, operator, "link").status_code == 204
        assert call(agent, operator, "rotate").status_code == 409
        assert not ManagedRotation.objects.filter(agent=agent).exists()
        rpc.assert_awaited_once()


def rotation_rpc(message, **kwargs):
    if message["func"] == "cortendesk_probe":
        return {"status": "ok", "id": "Pilot123"}
    assert message["func"] == "managed_rotation"
    p = message["payload"]
    assert "password" not in p and p["expected_id"] == "Pilot123"
    reply = dict(
        rotation_id=p["rotation_id"],
        status={"prepare": "prepared", "apply": "applied", "commit": "committed"}[
            p["phase"]
        ],
    )
    if p["phase"] == "prepare":
        reply["candidate"] = "A" * 32
    return reply


@pytest.mark.django_db
def test_rotation_resumes_book_sync_without_touching_the_endpoint(pilot):
    from agents.models import ManagedRotation

    agent, operator, config = pilot
    rpc = AsyncMock(side_effect=rotation_rpc)
    with (
        patch.object(Agent, "nats_cmd", rpc),
        patch.object(AddressBook, "check_shared"),
        patch.object(
            AddressBook,
            "sync_password",
            side_effect=[CortenDeskError("sync failed"), None],
        ) as sync,
    ):
        assert call(agent, operator, "link").status_code == 204
        assert call(agent, operator, "rotate").status_code == 409
        row = ManagedRotation.objects.get(agent=agent)
        assert row.phase == "sync"
        assert config.vault.decrypt(bytes(row.staged)) == b"A" * 32
        assert b"A" * 32 not in bytes(row.staged)
        assert call(agent, operator).data["state"] == "sync_pending"
        assert call(agent, operator, "reveal").status_code == 409
        with patch.object(
            CortenDeskConfig,
            "load",
            return_value=replace(config, allow_cli_password_rotation=False),
        ):
            assert call(agent, operator, "retry").status_code == 204
        assert sync.call_args_list[0] == sync.call_args_list[1]
        assert [c.args[0]["payload"].get("phase") for c in rpc.call_args_list] == [
            None,
            "prepare",
            "apply",
            "commit",
        ]
        status = call(agent, operator).data
        assert status["state"] == "ready" and status["rotation_due"] is None
        assert status["desktop_url"] == "rustdesk://connection/new/Pilot123"
        assert "password" not in status
        result = call(agent, operator, "reveal")
        assert (
            result.data == {"password": "A" * 32}
            and "no-store" in result["Cache-Control"]
        )
        due = call(agent, operator).data["rotation_due"]
        assert 86390 < (due - timezone.now()).total_seconds() <= 86400
        assert call(agent, operator, "reveal").status_code == 200
        assert call(agent, operator).data["rotation_due"] == due
        assert all("A" * 32 not in str(entry) for entry in AuditLog.objects.values())


@pytest.mark.django_db
def test_ambiguous_endpoint_timeout_reuses_the_original_candidate(pilot):
    agent, operator, _ = pilot
    replies = []

    def flaky(message, **kwargs):
        resp = rotation_rpc(message, **kwargs)
        if message["payload"].get("phase") == "apply":
            replies.append(message)
            if len(replies) == 1:
                return "timeout"
        return resp

    with (
        patch.object(Agent, "nats_cmd", AsyncMock(side_effect=flaky)),
        patch.object(AddressBook, "check_shared"),
        patch.object(AddressBook, "sync_password"),
    ):
        assert call(agent, operator, "link").status_code == 204
        assert call(agent, operator, "rotate").status_code == 409
        assert call(agent, operator).data["state"] == "apply_pending"
        assert call(agent, operator, "retry").status_code == 204
        assert len(replies) == 2 and replies[0] == replies[1]


@pytest.mark.django_db
def test_operator_and_client_scope_are_both_required(pilot):
    agent, operator, _ = pilot
    viewer = User.objects.create(username="viewer", role=operator.role)
    stranger = User.objects.create(
        username="stranger",
        role=Role.objects.create(
            name="Other technician", can_list_agents=True, can_use_mesh=True
        ),
    )
    stranger.role.can_view_clients.add(Client.objects.create(name="Other client"))
    assert call(agent, viewer).data["operator"] is False
    assert call(agent, viewer, "link").status_code == 403
    assert call(agent, stranger).status_code == 404
    assert call(agent, stranger, "reveal").status_code == 404

    response = CortenDeskAction.as_view()(
        APIRequestFactory().post(
            "/cortendesk/action/",
            {"action": "reveal"},
            format="json",
            HTTP_X_API_KEY="a-valid-key-would-still-be-ignored",
        ),
        agent_id=agent.agent_id,
    )
    assert response.status_code == 401


def test_cortendesk_uses_book_peer_id_and_preserves_existing_fields(configuration):
    book = AddressBook(configuration(), 7)
    with patch.object(
        book,
        "request",
        side_effect=[
            [{"id": 42, "rustdesk_id": "Pilot123"}],
            {"id": 42, "rustdesk_id": "Pilot123", "has_password": True},
        ],
    ) as request:
        book.sync_password("Pilot123", "PILOT", "example-password")
        request.assert_called_with("PUT", "/peers/42", {"password": "example-password"})
    with patch.object(
        book,
        "request",
        side_effect=[
            [],
            {"id": 42, "rustdesk_id": "Pilot123", "has_password": True},
        ],
    ) as request:
        book.sync_password("Pilot123", "PILOT", "example-password")
        assert request.call_args.args[:2] == ("POST", "/peers")
        assert request.call_args.args[2]["rustdesk_id"] == "Pilot123"


def test_cortendesk_rejects_redirect_and_verifies_tls(configuration):
    book = AddressBook(configuration(), 7)
    response = MagicMock(status_code=302)
    response.__enter__.return_value = response
    with patch("agents.cortendesk.requests.Session") as session:
        client = session.return_value.__enter__.return_value
        client.request.return_value = response
        with pytest.raises(CortenDeskError, match="HTTP 302"):
            book.check_shared()
        assert client.trust_env is False
        assert client.request.call_args.args == (
            "GET",
            "https://desk-automation.example.test:8443/api/v1/address-books/7",
        )
        assert client.request.call_args.kwargs["allow_redirects"] is False
        assert client.request.call_args.kwargs["verify"] is True
