"""Catalog refresh requests never execute host code or replace trusted pins."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from django.db import close_old_connections, connection
from django.utils.timezone import now
from knox.models import AuthToken
from rest_framework.test import APIClient

from accounts.models import APIKey, Role, User
from agents.models import Agent
from agents.update_group_views import (
    catalog_sync_status,
    claim_catalog_sync,
    finish_catalog_sync,
)
from agents.update_groups import DEFAULT
from clients.models import Client, Site
from core.models import AgentUpdatePolicy, CoreSettings
from logs.models import AuditLog
from tacticalrmm.constants import AuditActionType, AuditObjType

pytestmark = pytest.mark.django_db
URL = "/agents/assets/update-groups/catalog-sync/"


def authenticated(user):
    _, token = AuthToken.objects.create(user=user)
    api = APIClient()
    api.credentials(HTTP_AUTHORIZATION="Token " + token)
    return api, token


@pytest.fixture
def operator():
    user = User.objects.create(username="catalog-admin", is_superuser=True)
    api, token = authenticated(user)
    return user, api, token


@pytest.fixture(autouse=True)
def queue_dispatch():
    with patch("agents.tasks.sync_agent_release_catalog.delay") as queued:
        yield queued


def stored(state="queued", **extra):
    value = dict(
        request_id="a" * 32,
        state=state,
        requested_at=(now() - timedelta(seconds=20)).isoformat(),
        requested_by="original-requester",
        requested_user_id=1,
        started_at=None,
        completed_at=None,
        error=None,
        last_success_at=None,
    )
    value.update(extra)
    return value


def events():
    return AuditLog.objects.filter(
        action=AuditActionType.TASK_RUN,
        object_type=AuditObjType.CORE,
        message="Requested verified agent release catalog sync.",
    )


def test_get_is_read_only_and_missing_state_is_idle(operator):
    _, api, _ = operator
    assert not AgentUpdatePolicy.objects.exists()
    response = api.get(URL)
    assert response.status_code == 200
    assert response.data == dict(
        request_id=None,
        state="idle",
        requested_at=None,
        started_at=None,
        completed_at=None,
        error=None,
        last_success_at=None,
    )
    assert response["Cache-Control"] == "private, no-store"
    assert not AgentUpdatePolicy.objects.exists()
    assert not events().exists()


def test_queue_is_audited_and_does_not_change_policy_or_dispatch_agents(operator):
    user, api, _ = operator
    policy = AgentUpdatePolicy.objects.create(
        pk=1,
        revision=7,
        groups=[DEFAULT],
        history=[{"change": "existing history"}],
    )
    with patch("agents.update_group_views.owned_release") as release, patch(
        "agents.update_group_views.send_agent_update_task.delay"
    ) as send:
        response = api.post(URL, {}, format="json")
    assert response.status_code == 202, response.data
    assert response.data["state"] == "queued"
    assert len(response.data["request_id"]) == 32
    assert response["Cache-Control"] == "private, no-store"
    policy.refresh_from_db()
    assert policy.revision == 7
    assert policy.groups == [DEFAULT]
    assert policy.history == [{"change": "existing history"}]
    assert policy.catalog_sync["requested_by"] == user.username
    assert policy.catalog_sync["requested_user_id"] == user.pk
    assert "requested_by" not in response.data
    assert events().get().after_value == {
        "request_id": response.data["request_id"],
        "state": "queued",
    }
    assert events().get().username == user.username
    release.assert_not_called()
    send.assert_not_called()


def test_dispatch_waits_for_commit_without_inline_verification(
    operator, queue_dispatch, django_capture_on_commit_callbacks
):
    _, api, _ = operator
    with patch("agents.owned_updates.verified_github_catalog") as verify:
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            response = api.post(URL, {}, format="json")
            queue_dispatch.assert_not_called()
            verify.assert_not_called()
        queue_dispatch.assert_called_once_with(response.data["request_id"])
        verify.assert_not_called()
    assert len(callbacks) == 1


@pytest.mark.django_db(transaction=True)
def test_broker_failure_is_failed_and_returns_service_unavailable(
    operator, queue_dispatch
):
    _, api, _ = operator
    queue_dispatch.side_effect = RuntimeError("private broker stderr")
    response = api.post(URL, {}, format="json")
    assert response.status_code == 503
    assert response.data["state"] == "failed"
    assert "private" not in str(response.data)
    row = AgentUpdatePolicy.objects.get(pk=1)
    assert row.catalog_sync["state"] == "failed"
    assert row.catalog_sync["error"] == "worker_failed"
    assert events().count() == 1


@pytest.mark.parametrize("state", ["queued", "running"])
def test_existing_request_is_coalesced(operator, state):
    _, api, _ = operator
    raw = stored(state)
    if state == "running":
        raw["started_at"] = now().isoformat()
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    first = api.post(URL, {}, format="json")
    second = api.post(URL, {}, format="json")
    assert first.status_code == second.status_code == 202
    assert first.data["request_id"] == second.data["request_id"] == raw["request_id"]
    assert first.data["state"] == state
    row.refresh_from_db()
    assert row.catalog_sync == raw
    assert not events().exists()


@pytest.mark.parametrize("state", ["queued", "running"])
def test_expired_request_is_reported_without_get_writes_and_can_retry(operator, state):
    _, api, _ = operator
    old = (now() - timedelta(minutes=6)).isoformat()
    last_success = (now() - timedelta(days=1)).isoformat()
    raw = stored(state)
    raw.update(requested_at=old, last_success_at=last_success)
    if state == "running":
        raw["started_at"] = old
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    response = api.get(URL)
    assert response.data["state"] == "failed"
    assert "timed out" in response.data["error"]
    row.refresh_from_db()
    assert row.catalog_sync == raw
    retry = api.post(URL, {}, format="json")
    assert retry.status_code == 202
    assert retry.data["request_id"] != raw["request_id"]
    assert retry.data["last_success_at"] == last_success
    assert events().count() == 1


@pytest.mark.parametrize("state", ["succeeded", "failed"])
def test_completed_request_is_throttled_then_retry_preserves_last_success(
    operator, state
):
    _, api, _ = operator
    at = now()
    completed = at - timedelta(seconds=10)
    earlier = at - timedelta(days=1)
    raw = stored(state)
    raw.update(completed_at=completed.isoformat(), last_success_at=earlier.isoformat())
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    with patch("agents.update_group_views.now", return_value=at):
        response = api.post(URL, {}, format="json")
    assert response.status_code == 429
    assert 1 <= int(response["Retry-After"]) <= 30
    assert not events().exists()
    with patch(
        "agents.update_group_views.now", return_value=at + timedelta(seconds=25)
    ):
        response = api.post(URL, {}, format="json")
    assert response.status_code == 202
    expected = completed if state == "succeeded" else earlier
    assert response.data["last_success_at"] == expected.isoformat()
    row.refresh_from_db()
    assert row.catalog_sync["last_success_at"] == expected.isoformat()


@pytest.mark.parametrize(
    "body", [{"command": "arbitrary"}, {"url": "https://invalid.test"}, [], None, "x"]
)
def test_request_body_cannot_supply_host_inputs(operator, body):
    _, api, _ = operator
    response = api.generic("POST", URL, json.dumps(body), "application/json")
    assert response.status_code == 400
    assert not AgentUpdatePolicy.objects.exists()
    assert not events().exists()


def test_query_parameters_cannot_supply_host_inputs(operator):
    _, api, _ = operator
    assert api.post(URL + "?command=anything", {}, format="json").status_code == 400
    assert not AgentUpdatePolicy.objects.exists()


def test_no_authentication_or_general_api_key_can_enqueue(operator):
    user, _, _ = operator
    api = APIClient()
    assert api.get(URL).status_code == 401
    assert api.post(URL, {}, format="json").status_code == 401
    key = APIKey.objects.create(name="catalog-key", key="e" * 48, user=user)
    api.credentials(HTTP_X_API_KEY=key.key)
    assert api.get(URL).status_code == 401
    assert api.post(URL, {}, format="json").status_code == 401
    assert not AgentUpdatePolicy.objects.exists()


def test_regular_operator_is_denied_but_superuser_role_is_allowed():
    user = User.objects.create(username="catalog-viewer")
    api, _ = authenticated(user)
    assert api.get(URL).status_code == 403
    assert api.post(URL, {}, format="json").status_code == 403
    user.role = Role.objects.create(name="Catalog administrator", is_superuser=True)
    user.save()
    assert api.post(URL, {}, format="json").status_code == 202


def test_endpoint_token_is_rejected_even_if_its_user_were_misconfigured_as_superuser():
    site = Site.objects.create(client=Client.objects.create(name="Fixture"), name="Lab")
    device = Agent.objects.create(
        hostname="Fixture", agent_id="catalog-fixture", site=site
    )
    user = User.objects.create(
        username="catalog-agent", agent=device, is_superuser=True
    )
    api, _ = authenticated(user)
    assert api.get(URL).status_code == 403
    assert api.post(URL, {}, format="json").status_code == 403
    assert not AgentUpdatePolicy.objects.exists()


def test_audit_failure_rolls_back_the_queued_request(operator):
    _, api, _ = operator
    with patch(
        "agents.update_group_views.AuditLog.objects.create",
        side_effect=RuntimeError("fixture"),
    ), pytest.raises(RuntimeError):
        api.post(URL, {}, format="json")
    assert not AgentUpdatePolicy.objects.exists()


def test_status_is_whitelisted_and_host_errors_are_not_exposed(operator):
    _, api, _ = operator
    raw = stored("failed")
    raw.update(
        completed_at=now().isoformat(),
        error="private stderr and host details",
        private_extra="not public",
    )
    AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    response = api.get(URL)
    assert response.data["state"] == "failed"
    assert "private" not in str(response.data)
    assert "requested_by" not in response.data
    assert "private_extra" not in response.data
    malformed = dict(raw, error={"not": "an error code"})
    assert catalog_sync_status(malformed)["error"]
    assert catalog_sync_status(dict(raw, state={"invalid": "value"}))["state"] == "idle"


def test_normal_snapshot_includes_sync_status(operator):
    _, api, _ = operator
    raw = stored()
    AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    CoreSettings.objects.get_or_create()
    policy = dict(
        catalog={"2.12.0.17": {"windows-amd64.exe": "a" * 64}},
        groups=[DEFAULT],
        revision=0,
        pause_auto=True,
    )
    with patch("agents.update_group_views.owned_release", return_value=policy):
        response = api.get("/agents/assets/update-groups/")
    assert response.status_code == 200
    assert response.data["catalog_sync"]["request_id"] == raw["request_id"]


@pytest.mark.django_db(transaction=True)
def test_concurrent_clicks_use_one_row_locked_request(operator):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locking")
    _, _, token = operator
    AgentUpdatePolicy.objects.create(pk=1)
    barrier = Barrier(2)

    def click():
        close_old_connections()
        try:
            api = APIClient()
            api.credentials(HTTP_AUTHORIZATION="Token " + token)
            barrier.wait(timeout=10)
            response = api.post(URL, {}, format="json")
            return response.status_code, response.data["request_id"]
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = list(workers.map(lambda _: click(), range(2)))
    assert first[0] == second[0] == 202
    assert first[1] == second[1]
    assert events().count() == 1


def test_claim_and_finish_are_single_use_and_audited_for_original_requester():
    raw = stored()
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    claim = claim_catalog_sync()
    assert claim["request_id"] == raw["request_id"]
    assert claim["state"] == "running"
    assert claim["started_at"]
    assert claim_catalog_sync() is None
    finished = finish_catalog_sync(raw["request_id"], "succeeded")
    assert finished["state"] == "succeeded"
    assert finished["last_success_at"] == finished["completed_at"]
    assert finish_catalog_sync(raw["request_id"], "failed") is None
    row.refresh_from_db()
    assert row.catalog_sync["state"] == "succeeded"
    audits = AuditLog.objects.filter(
        action=AuditActionType.TASK_RUN, after_value__request_id=raw["request_id"]
    ).order_by("pk")
    assert list(audits.values_list("username", flat=True)) == [
        raw["requested_by"],
        raw["requested_by"],
    ]
    assert list(audits.values_list("after_value__state", flat=True)) == [
        "running",
        "succeeded",
    ]


def test_claim_is_bound_to_the_expected_request():
    raw = stored()
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    assert claim_catalog_sync("b" * 32) is None
    row.refresh_from_db()
    assert row.catalog_sync == raw
    assert claim_catalog_sync(raw["request_id"])["state"] == "running"


def test_success_saves_private_verified_catalog_and_next_request_preserves_it(operator):
    _, api, _ = operator
    pins = {"2.12.0.17": {"windows-amd64.exe": "b" * 64}}
    raw = stored()
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    claim_catalog_sync(raw["request_id"])
    finished = finish_catalog_sync(
        raw["request_id"], "succeeded", verified_catalog=pins
    )
    assert "verified_catalog" not in finished
    row.refresh_from_db()
    assert row.catalog_sync["verified_catalog"] == pins
    assert "verified_catalog" not in api.get(URL).data
    later = now() + timedelta(seconds=35)
    with patch("agents.update_group_views.now", return_value=later):
        response = api.post(URL, {}, format="json")
        assert response.status_code == 202
        row.refresh_from_db()
        assert row.catalog_sync["verified_catalog"] == pins
        assert "verified_catalog" not in response.data
        claim_catalog_sync(row.catalog_sync["request_id"])
        failed = finish_catalog_sync(row.catalog_sync["request_id"], "failed")
    assert "verified_catalog" not in failed
    row.refresh_from_db()
    assert row.catalog_sync["verified_catalog"] == pins


@pytest.mark.parametrize(
    "pins",
    [
        {"2.12.0.17": {"windows-amd64.exe": "invalid"}},
        {"2.12.0.17": {"arbitrary-command": "b" * 64}},
        {"not-a-version": {"windows-amd64.exe": "b" * 64}},
        [],
    ],
)
def test_completion_rejects_invalid_catalog_without_writing_it(pins):
    raw = stored()
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    claim_catalog_sync(raw["request_id"])
    with pytest.raises(ValueError):
        finish_catalog_sync(raw["request_id"], "succeeded", verified_catalog=pins)
    row.refresh_from_db()
    assert row.catalog_sync["state"] == "running"
    assert "verified_catalog" not in row.catalog_sync
    with pytest.raises(ValueError):
        finish_catalog_sync(raw["request_id"], "failed", verified_catalog={})


def test_completion_cannot_replace_another_request_or_finish_unclaimed_request():
    raw = stored()
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    assert finish_catalog_sync(raw["request_id"], "succeeded") is None
    claim_catalog_sync()
    assert finish_catalog_sync("b" * 32, "succeeded") is None
    replacement = stored(request_id="b" * 32)
    row.catalog_sync = replacement
    row.save(update_fields=["catalog_sync"])
    assert finish_catalog_sync(raw["request_id"], "succeeded") is None
    row.refresh_from_db()
    assert row.catalog_sync == replacement


def test_failed_completion_preserves_last_success_and_returns_safe_error():
    last_success = (now() - timedelta(days=1)).isoformat()
    raw = stored(last_success_at=last_success)
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    claim_catalog_sync()
    result = finish_catalog_sync(raw["request_id"], "failed")
    assert result["state"] == "failed"
    assert "previous verified catalog was retained" in result["error"]
    assert result["last_success_at"] == last_success
    row.refresh_from_db()
    assert row.catalog_sync["error"] == "verification_failed"
    assert row.catalog_sync["last_success_at"] == last_success


def test_claim_refuses_expired_missing_or_malformed_requests():
    assert claim_catalog_sync() is None
    old = (now() - timedelta(minutes=6)).isoformat()
    raw = stored(requested_at=old)
    row = AgentUpdatePolicy.objects.create(pk=1, catalog_sync=raw)
    assert claim_catalog_sync() is None
    row.refresh_from_db()
    assert row.catalog_sync["state"] == "failed"
    assert row.catalog_sync["error"] == "request_expired"
    row.catalog_sync = stored(request_id="not-a-valid-id")
    row.save(update_fields=["catalog_sync"])
    assert claim_catalog_sync() is None
    assert finish_catalog_sync("a" * 32, "succeeded") is None


@pytest.mark.parametrize("request_id", ["invalid", "a" * 33, "a" * 31, None])
def test_completion_rejects_invalid_identity(request_id):
    with pytest.raises(ValueError, match="identity"):
        finish_catalog_sync(request_id, "succeeded")


@pytest.mark.parametrize("state", ["queued", "running", "anything", None])
def test_completion_rejects_nonterminal_state(state):
    with pytest.raises(ValueError, match="state"):
        finish_catalog_sync("a" * 32, state)
