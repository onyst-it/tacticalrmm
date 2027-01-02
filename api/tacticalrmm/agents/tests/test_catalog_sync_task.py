from unittest.mock import patch
from urllib.error import URLError

import pytest

from agents.tasks import sync_agent_release_catalog


@pytest.fixture
def worker():
    with (
        patch("agents.update_group_views.claim_catalog_sync") as claim,
        patch(
            "agents.update_group_views.finish_catalog_sync", return_value=True
        ) as finish,
        patch("agents.owned_updates.owned_release") as policy,
        patch("agents.owned_updates.verified_github_catalog") as verify,
        patch("agents.update_group_views.automatic", return_value=True) as automatic,
        patch("agents.tasks.auto_self_agent_update_task.delay") as update,
    ):
        claim.return_value = {"request_id": "a" * 32, "state": "running"}
        policy.return_value = {"catalog": {"2.12.0.16": {}}}
        verify.return_value = {"2.12.0.17": {"windows-amd64.exe": "b" * 64}}
        yield claim, finish, policy, verify, automatic, update


def test_verified_catalog_is_saved_before_normal_policy_reconciliation(worker):
    claim, finish, policy, verify, automatic, update = worker
    events = []
    finish.side_effect = lambda *args, **kwargs: events.append("saved") or True
    update.side_effect = lambda: events.append("reconcile")
    assert sync_agent_release_catalog("a" * 32) == "succeeded"
    claim.assert_called_once_with("a" * 32)
    verify.assert_called_once_with(policy.return_value["catalog"])
    finish.assert_called_once_with(
        "a" * 32, "succeeded", verified_catalog=verify.return_value
    )
    automatic.assert_called_once_with(policy.return_value)
    assert events == ["saved", "reconcile"]


def test_failed_verification_preserves_catalog_and_never_reconciles(worker):
    _, finish, _, verify, _, update = worker
    verify.side_effect = ValueError("private diagnostic must not enter status")
    assert sync_agent_release_catalog("a" * 32) == "failed"
    finish.assert_called_once_with("a" * 32, "failed", error_code="verification_failed")
    update.assert_not_called()


def test_obsolete_request_does_no_network_work(worker):
    claim, finish, policy, verify, _, update = worker
    claim.return_value = None
    assert sync_agent_release_catalog("a" * 32) == "superseded"
    policy.assert_not_called()
    verify.assert_not_called()
    finish.assert_not_called()
    update.assert_not_called()


def test_replaced_request_does_not_reconcile(worker):
    _, finish, _, _, _, update = worker
    finish.return_value = False
    assert sync_agent_release_catalog("a" * 32) == "superseded"
    update.assert_not_called()


def test_paused_automatic_updates_remain_paused(worker):
    _, finish, _, _, automatic, update = worker
    automatic.return_value = False
    assert sync_agent_release_catalog("a" * 32) == "succeeded"
    assert finish.call_args.args[1] == "succeeded"
    update.assert_not_called()


def test_missing_trusted_policy_is_a_failed_sync(worker):
    _, finish, policy, verify, _, update = worker
    policy.return_value = None
    assert sync_agent_release_catalog("a" * 32) == "failed"
    finish.assert_called_once_with("a" * 32, "failed", error_code="verification_failed")
    verify.assert_not_called()
    update.assert_not_called()


def test_dispatch_failure_does_not_revoke_a_verified_catalog(worker):
    _, finish, _, _, _, update = worker
    update.side_effect = RuntimeError("broker unavailable")
    assert sync_agent_release_catalog("a" * 32) == "succeeded"
    finish.assert_called_once()


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (URLError("private proxy diagnostic"), "download_failed"),
        (TimeoutError("private host name"), "download_failed"),
        (FileNotFoundError("private executable path"), "verifier_unavailable"),
    ],
)
def test_safe_failure_categories_do_not_return_private_diagnostics(worker, error, code):
    _, finish, _, verify, _, update = worker
    verify.side_effect = error
    assert sync_agent_release_catalog("a" * 32) == "failed"
    finish.assert_called_once_with("a" * 32, "failed", error_code=code)
    update.assert_not_called()
