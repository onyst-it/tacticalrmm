import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils.timezone import now
from rest_framework.test import APIClient

from accounts.models import User
from agents.models import Agent
from agents.owned_updates import owned_release
from agents.update_groups import DEFAULT, resolve, validate_groups
from clients.models import Client, Site
from core.models import AgentUpdatePolicy, CoreSettings
from logs.models import PendingAction
from core.tasks import resolve_pending_actions

OLD, NEW = "2.12.0.12", "2.12.0.13"
CAT = {v: {"windows-amd64.exe": "a" * 64, "linux-amd64": "b" * 64} for v in (NEW, OLD)}
GROUP = dict(
    DEFAULT,
    id="a" * 32,
    name="Client",
    members=[1],
    scope="clients",
    priority=2,
    target=OLD,
)
EXCEPT = dict(
    GROUP,
    id="b" * 32,
    name="Override",
    members=[5],
    scope="endpoints",
    priority=1,
    rollback=True,
)


def test_resolver_and_rollback_gates():
    a = SimpleNamespace(
        pk=5,
        site=SimpleNamespace(client_id=1),
        agent_id="one",
        plat="windows",
        goarch="amd64",
        version=NEW,
    )
    p = dict(catalog=CAT, groups=[DEFAULT, GROUP, EXCEPT])
    plan = resolve(a, p)
    assert plan["status"] == "Rollback"
    assert (
        plan["payload"]["url"]
        == "https://github.com/onyst-it/rmmagent/releases/download/v2.12.0.12/tacticalagent-v2.12.0.12-windows-amd64.exe"
    )
    assert plan["payload"]["device"] == "one"
    a.pk = 6
    assert resolve(a, p)["status"] == "Held above pin"
    a.site.client_id = 2
    assert resolve(a, p)["status"] == "Current"
    a.version = OLD
    assert resolve(a, p)["payload"]["url"].startswith("https://rmm.onyst.it/")
    a.plat = "linux"
    p["local_agent_ids"] = ["one"]
    assert ":18443/" in resolve(a, p)["payload"]["url"]
    a.plat = "darwin"
    assert resolve(a, p)["payload"] is None
    a.plat = "windows"
    a.version = "2.12.0.6"
    assert resolve(a, p)["payload"] is None
    p.update(
        legacy_windows_versions=[a.version],
        sha256={f"tacticalagent-v{OLD}-windows-amd64-ota.exe": "c" * 64},
    )
    assert resolve(a, p)["payload"]["version"] == OLD
    assert resolve(a, p)["status"] == "Bridge first"


def test_ambiguity_and_inheritance():
    for invalid in (
        [GROUP],
        [DEFAULT, dict(GROUP, priority=0)],
        [DEFAULT, EXCEPT, dict(EXCEPT, id="e" * 32, name="Conflict")],
        [DEFAULT, dict(GROUP, target="0.0.0.1")],
        [DEFAULT, dict(GROUP, scope="clients", members=[2])],
        [DEFAULT, dict(GROUP, rollback=True, target="latest")],
    ):
        with pytest.raises(ValueError):
            validate_groups(invalid, {1}, {5}, CAT)
    assert validate_groups([DEFAULT, GROUP, EXCEPT], {1}, {5}, CAT)[0] == EXCEPT


@pytest.mark.django_db
def test_dashboard(tmp_path, django_capture_on_commit_callbacks):
    path = Path(tmp_path) / "policy"
    path.write_text(json.dumps(dict(pause_auto=False, catalog=CAT)))
    url = "/agents/assets/update-groups/"
    api = APIClient()
    user = User.objects.create(username="policy")
    c = Client.objects.create(name="Test")
    site = Site.objects.create(client=c, name="Test")
    a = Agent.objects.create(
        agent_id="device",
        hostname="Pilot",
        site=site,
        version=NEW,
        goarch="amd64",
        plat="windows",
        last_seen=now(),
    )
    CoreSettings.objects.get_or_create(defaults={"agent_auto_update": True})
    with override_settings(ONYST_AGENT_UPDATE_POLICY_FILE=path), patch(
        "agents.tasks.send_agent_update_task.delay"
    ) as send:
        api.force_authenticate(user)
        assert api.get(url).status_code == 403
        user.is_superuser = True
        user.save()
        assert api.get(url).data["groups"] == [DEFAULT]
        body = dict(revision=0, group=dict(EXCEPT, members=[a.pk]), action="preview")
        res = api.post(url, body, format="json")
        assert res.status_code == 200, res.data
        assert res.data["changes"][0]["status"] == "Rollback"
        send.assert_not_called()
        body.update(action="apply", preview=res.data["preview"])
        assert api.post(url, body, format="json").status_code == 400
        body.update(approveRollback=True)
        with django_capture_on_commit_callbacks(execute=True):
            assert api.post(url, body, format="json").status_code == 200
        assert send.call_args.kwargs["agent_ids"] == ["device"]
        assert api.post(url, body, format="json").status_code == 409
        assert AgentUpdatePolicy.objects.get(pk=1).revision == 1
        assert resolve(a, owned_release())["status"] == "Rollback"
        with patch.object(Agent, "nats_cmd") as nats:
            assert a.do_update() == "created"
            assert nats.call_args.args[0]["payload"]["rollback"] == "approved"
        resolve_pending_actions()
        assert PendingAction.objects.get(agent=a).status == "pending"
        send.reset_mock()
        call_command("update_agents")
        assert send.call_args.kwargs["agent_ids"] == ["device"]
        Agent.objects.filter(pk=a.pk).update(version=OLD)
        resolve_pending_actions()
        assert PendingAction.objects.get(agent=a).status == "completed"
        body.update(action="preview", revision=1, delete=True)
        body.update(
            action="apply", preview=api.post(url, body, format="json").data["preview"]
        )
        assert api.post(url, body, format="json").data["groups"] == [DEFAULT]
