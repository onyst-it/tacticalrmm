import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import transaction
from django.test import override_settings
from django.utils.timezone import now

from agents.models import Agent
from agents.tasks import reconcile_agent_checkin
from agents.update_listener import enqueue_checkin, open_listener
from clients.models import Client, Site
from core.models import AgentUpdatePolicy, CoreSettings
from logs.models import PendingAction
from agents.update_groups import DEFAULT

OLD = "2.12.0.6"
BRIDGE = "2.12.0.12"
LATEST = "2.12.0.13"
POLICY = {
    "pause_auto": False,
    "legacy_windows_versions": [OLD],
    "catalog": {
        BRIDGE: {"windows-amd64.exe": "a" * 64},
        LATEST: {"windows-amd64.exe": "b" * 64},
    },
    "sha256": {"tacticalagent-v2.12.0.12-windows-amd64-ota.exe": "c" * 64},
}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "checkin-tests",
    }
}


@pytest.fixture
def device(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(POLICY))
    with override_settings(ONYST_AGENT_UPDATE_POLICY_FILE=path, CACHES=CACHES):
        from django.core.cache import cache

        cache.clear()
        CoreSettings.objects.get_or_create(defaults={"agent_auto_update": True})
        site = Site.objects.create(
            name="Main", client=Client.objects.create(name="Checkin")
        )
        a = Agent.objects.create(
            hostname="test",
            agent_id="test-agent",
            site=site,
            version=OLD,
            plat="windows",
            goarch="amd64",
            last_seen=now() - timedelta(hours=5),
        )
        yield a
        cache.clear()


@pytest.mark.django_db(transaction=True)
def test_notification_on_real_return_and_version_commit_only(device):
    a = device
    with open_listener() as conn:

        def events():
            return [e.payload for e in conn.notifies(timeout=0.2, stop_after=2)]

        with transaction.atomic():
            Agent.objects.filter(pk=a.pk).update(last_seen=now(), version=OLD)
            transaction.set_rollback(True)
        assert events() == []
        Agent.objects.filter(pk=a.pk).update(last_seen=now(), version=OLD)
        assert events() == [f"{a.pk}:online"]
        Agent.objects.filter(pk=a.pk).update(last_seen=now(), version=OLD)
        assert events() == []
        Agent.objects.filter(pk=a.pk).update(last_seen=now(), version=BRIDGE)
        assert events() == [f"{a.pk}:version"]


def test_message_cannot_supply_payload():
    with patch.object(reconcile_agent_checkin, "apply_async") as enqueue:
        for invalid in (
            "0:online",
            "-1:version",
            "1:bad",
            "1:online:version",
            "2147483648:online",
        ):
            enqueue_checkin(invalid)
        enqueue.assert_not_called()
        enqueue_checkin("5:online")
        enqueue.assert_called_once_with(args=(5, "online"), expires=180)


@pytest.mark.django_db
def test_bridge_follows_actual_versions_and_keeps_both_jobs(device):
    a = device
    with patch.object(Agent, "nats_cmd") as nats, patch.object(
        reconcile_agent_checkin, "apply_async"
    ) as scheduled:
        assert a.do_update() == "queued"
        assert reconcile_agent_checkin(a.pk, "online") == "offline"
        nats.assert_not_called()
        Agent.objects.filter(pk=a.pk).update(last_seen=now())
        assert reconcile_agent_checkin(a.pk, "online") == "created"
        assert nats.call_args.args[0]["payload"]["url"].endswith("-ota.exe")
        assert reconcile_agent_checkin(a.pk, "online") == "already dispatched"
        assert nats.call_count == 1
        Agent.objects.filter(pk=a.pk).update(version=BRIDGE, last_seen=now())
        assert reconcile_agent_checkin(a.pk, "version") == "settling"
        scheduled.assert_called_once_with(
            args=(a.pk, "settled", BRIDGE), countdown=12, expires=180
        )
        assert PendingAction.objects.get(agent=a).status == "completed"
        assert reconcile_agent_checkin(a.pk, "settled", BRIDGE) == "created"
        assert nats.call_args.args[0]["payload"]["version"] == LATEST
        assert nats.call_args.args[0]["payload"]["url"].endswith("-amd64.exe")
        Agent.objects.filter(pk=a.pk).update(version=LATEST, last_seen=now())
        assert reconcile_agent_checkin(a.pk, "settled", BRIDGE) == "superseded"
        assert reconcile_agent_checkin(a.pk, "version") == "Current"
        assert reconcile_agent_checkin(a.pk, "online") == "Current"
        assert nats.call_count == 2
        assert PendingAction.objects.filter(agent=a, status="completed").count() == 2
        assert not PendingAction.objects.filter(agent=a, status="pending").exists()


@pytest.mark.django_db
def test_new_pin_pause_and_disconnect_cancel_followup(device):
    a = device
    Agent.objects.filter(pk=a.pk).update(version=BRIDGE, last_seen=now())
    with patch.object(Agent, "nats_cmd") as nats, patch.object(
        reconcile_agent_checkin, "apply_async"
    ):
        assert reconcile_agent_checkin(a.pk, "version") == "settling"
        with override_settings(TRMM_DISABLE_AGENT_AUTO_UPDATE_TASK=True):
            assert reconcile_agent_checkin(a.pk, "settled", BRIDGE) == "paused"
        AgentUpdatePolicy.objects.create(pk=1, groups=[dict(DEFAULT, target=BRIDGE)])
        assert reconcile_agent_checkin(a.pk, "settled", BRIDGE) == "Current"
        Agent.objects.filter(pk=a.pk).update(last_seen=now() - timedelta(hours=2))
        assert reconcile_agent_checkin(a.pk, "settled", BRIDGE) == "offline"
        nats.assert_not_called()
