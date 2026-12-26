import base64
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from agents.models import Agent, AgentCustomField, ManagedRotation, WindowsOverview
from agents.rotation import SecurityOverview, advance
from apiv3.windows_overview import WindowsReport
from clients.models import Client, Site
from core.models import CoreSettings, CustomField
from scripts.models import Script

from .groups import Groups, effective, members
from .jobs import dispatch, enqueue
from .models import AutomationGroup, Policy, ScriptJob

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(tmp_path, monkeypatch):
    CoreSettings.objects.get_or_create()
    c = Client.objects.create(name="Test")
    s = Site.objects.create(client=c, name="West")
    user = User.objects.create(username="operator", is_superuser=True, is_active=True)
    a = Agent.objects.create(
        agent_id="a123",
        plat="windows",
        site=s,
        hostname="Pilot",
        last_seen=timezone.now(),
        description="Blue",
    )
    f = tmp_path / "policy.json"
    f.write_text(json.dumps(dict(operators=[user.pk], agents={a.agent_id: c.pk})))
    monkeypatch.setenv("TRMM_MANAGED_ADMIN_FILE", str(f))
    return user, a


def request(user, a, data=None, view=SecurityOverview, **kwargs):
    f = APIRequestFactory()
    req = f.post("/", data, format="json") if data is not None else f.get("/")
    force_authenticate(req, user=user)
    return view.as_view()(
        req, **({"agent_id": a.agent_id} if view is SecurityOverview else kwargs)
    )


def test_multiple_groups_and_filters(setup):
    user, a = setup
    p, q = [Policy.objects.create(name=n, active=True) for n in ("One", "Two")]
    form = dict(
        name="Test",
        enabled=True,
        rules=dict(
            tag="blue", client=a.site.client_id, platform="windows", hostname="ilo"
        ),
        policies=[p.pk, q.pk],
    )
    res = request(user, a, form, Groups)
    assert res.status_code == 200, res.data
    assert request(user, a, None, Groups).data["groups"][0]["name"] == "Test"
    assert {p.pk, q.pk} == {x.pk for x in effective(a).values() if x}
    q.excluded_agents.add(a)
    assert {p.pk} == {x.pk for x in effective(a).values() if x}
    assert list(p.related_agents()) == [a]
    a.description = "Red"
    a.save()
    assert not any(effective(a).values())
    assert not p.related_agents().exists()
    assert (
        request(user, a, dict(form, name="empty", rules={}), Groups).status_code == 400
    )
    assert (
        request(
            user, a, dict(form, name="unrecognized", rules={"typo": "X"}), Groups
        ).status_code
        == 400
    )
    assert AutomationGroup.objects.count() == 1
    user.is_superuser = False
    assert request(user, a, None, Groups).status_code == 403


def test_boolean_rules_and_inheritance(setup):
    user, a = setup
    f = CustomField.objects.create(model="agent", type="checkbox", name="Leased")
    AgentCustomField.objects.create(agent=a, field=f, bool_value=False)
    rules = dict(field=f.pk, value="false", kind="checkbox")
    assert members(rules).filter(pk=a.pk).exists()
    a.block_policy_inheritance = True
    a.save()
    assert not members(rules).filter(pk=a.pk).exists()


def test_offline_queue_expiry_and_confirmation(setup):
    user, a = setup
    script = Script.objects.create(name="Demo", shell="cmd", script_body="echo OK")
    req = SimpleNamespace(
        data=dict(args=["private-option"], expires_hours=1), user=user
    )
    a.last_seen = None
    a.save()
    enqueue(req, [a.pk], script, bulk=False)
    job = ScriptJob.objects.get()
    assert b"private-option" not in bytes(job.options)
    with (
        patch.object(Agent, "nats_cmd", AsyncMock(return_value="pong")),
        patch.object(Agent, "run_script") as run,
    ):
        dispatch(job.pk)
        run.assert_not_called()
        a.last_seen = timezone.now()
        a.save()
        dispatch(job.pk)
        dispatch(job.pk)
        run.assert_called_once()
        assert run.call_args.kwargs["args"] == ["private-option"]
        job.refresh_from_db()
        assert job.state == "sent, unconfirmed"
        assert not job.options
        enqueue(req, [a.pk], script, bulk=True)
        waiting = ScriptJob.objects.get(state="waiting")
        waiting.expires = timezone.now() - timedelta(seconds=1)
        waiting.save()
        dispatch(waiting.pk)
        waiting.refresh_from_db()
        assert waiting.state == "expired"
        run.assert_called_once()


@pytest.fixture
def authorized_session(monkeypatch):
    # Isolate the state-machine tests from the separate key/session suite.
    from agents import overview_vault

    monkeypatch.setattr(overview_vault, "verified", lambda request: True)
    monkeypatch.setattr(overview_vault, "public_spki", lambda: "test-public-key")
    monkeypatch.setattr(
        overview_vault, "for_session", lambda request, agent, records, admin: records
    )


def test_operator_missing_verified_session(setup):
    user, a = setup
    status = request(user, a).data
    assert status["relogin"] and not status["operator"] and not status["managed"]
    for action in ("initialize", "reveal", "recovery", "escrow"):
        assert request(user, a, dict(action=action)).status_code == 403
    assert not ManagedRotation.objects.exists()


def test_two_drives_and_multiple_protectors(setup, authorized_session):
    user, a = setup
    records = [
        dict(
            drive=d,
            id=f"{i:08d}-AAAA-BBBB-CCCC-123456789ABC",
            sealed=base64.b64encode(bytes([i]) * 384).decode(),
        )
        for i, d in enumerate(["C:", "D:", "D:"])
    ]
    assert request(user, a, dict(action="escrow", records=records)).status_code == 204
    status = request(user, a).data
    assert [r["drive"] for r in status["records"]] == ["C:", "D:", "D:"]
    assert "sealed" not in str(status)
    assert request(user, a, dict(action="recovery")).data == records
    assert request(user, a, dict(action="escrow", records=records)).status_code == 409
    assert request(user, a, dict(ignore=True)).status_code == 204
    assert request(user, a).data["ignore"] is True
    assert request(user, a, dict(action="recovery")).data == records
    user.is_superuser = False
    assert request(user, a, dict(action="recovery")).status_code == 403


def test_hourly_report_rejects_extra_material(setup):
    user, a = setup
    user = User.objects.create(username="agent", agent=a)
    volumes = [
        dict(DriveLetter="C:", ProtectionStatus=1, ConversionStatus=1, extra="redacted")
    ]
    report = dict(
        tpm_present=True,
        tpm_ready=False,
        tpm_version="2.0",
        volumes=volumes,
        collected=timezone.now().isoformat(),
    )
    assert request(user, a, report, WindowsReport).status_code == 204
    saved = WindowsOverview.objects.get(agent=a)
    assert "redacted" not in str(saved.report)
    assert saved.report["tpm_ready"] is False


def test_ambiguous_apply_and_reveal_deadline(setup, authorized_session):
    user, a = setup
    assert request(user, a, dict(action="initialize")).status_code == 409
    assert not ManagedRotation.objects.exists()
    WindowsOverview.objects.create(
        agent=a, reported_at=timezone.now(), report={"admin_rotation_enabled": True}
    )
    assert request(user, a, dict(action="initialize")).status_code == 202
    row = ManagedRotation.objects.get()
    rid = row.pending_id
    sealed = base64.b64encode(b"e" * 384).decode()
    prepare = dict(status="prepared", rotation_id=rid, sealed=sealed)
    applied = dict(status="applied", rotation_id=rid)
    ack = dict(status="committed", rotation_id=rid)
    with patch.object(
        Agent, "nats_cmd", AsyncMock(side_effect=[prepare, "timeout", applied, ack])
    ) as remote:
        from agents.cortendesk import CortenDeskError

        with pytest.raises(CortenDeskError):
            advance(row.pk)
        row.refresh_from_db()
        assert not row.active_id and row.staged
        assert request(user, a, dict(action="reveal")).status_code == 409
        advance(row.pk)
        assert remote.call_args_list[1].args == remote.call_args_list[2].args
        row.refresh_from_db()
        assert row.active_id == rid and not row.due
        advance(row.pk)
        assert remote.await_count == 4
        first = request(user, a, dict(action="reveal"))
        assert first.data["sealed"] == sealed
        assert "no-store" in first["Cache-Control"]
        due = first.data["due"]
        assert (
            timedelta(hours=23, minutes=59)
            < due - timezone.now()
            <= timedelta(hours=24)
        )
        assert request(user, a, dict(action="reveal")).data["due"] == due
        assert "sealed" not in request(user, a).data
        a.last_seen = None
        a.save()
        ManagedRotation.objects.filter(pk=row.pk).update(
            due=timezone.now() - timedelta(minutes=1)
        )
        advance(row.pk)
        assert remote.await_count == 4


def test_changed_script_and_revoked_operator_never_dispatch(setup):
    user, a = setup
    script = Script.objects.create(name="Demo", shell="cmd", script_body="echo OK")
    req = SimpleNamespace(data={}, user=user)
    with patch.object(Agent, "run_script") as run:
        enqueue(req, [a.pk], script, bulk=False)
        job = ScriptJob.objects.get()
        Script.objects.filter(pk=script.pk).update(script_body="echo updated")
        dispatch(job.pk)
        job.refresh_from_db()
        assert job.state == "scope or script changed"
        script.refresh_from_db()
        enqueue(req, [a.pk], script, bulk=False)
        job = ScriptJob.objects.get(state="waiting")
        User.objects.filter(pk=user.pk).update(is_active=False)
        dispatch(job.pk)
        job.refresh_from_db()
        assert job.state == "scope or script changed"
        run.assert_not_called()


def test_overlapping_task_assignments(setup):
    from model_bakery import baker

    user, a = setup
    p = Policy.objects.create(name="Chosen", active=True)
    q = Policy.objects.create(name="Extra", active=True)
    for policy in [p, q]:
        baker.make(
            "autotasks.AutomatedTask",
            agent=None,
            policy=policy,
            task_supported_platforms=["windows"],
        )
    for name in ["First", "Second"]:
        g = AutomationGroup.objects.create(
            name=name, enabled=True, rules={"tag": "Blue"}
        )
        g.policies.add(p, q)
    a.policy = p
    a.save()
    tasks = a.get_tasks_from_policies()
    assert sorted(t.policy_id for t in tasks) == [p.pk, q.pk]
    a.description = "Other"
    a.save()
    assert [t.policy_id for t in a.get_tasks_from_policies()] == [p.pk]


@pytest.mark.django_db(transaction=True)
def test_lost_membership_detaches_schedule_and_preserves_definition():
    import asyncio

    from asgiref.sync import sync_to_async
    from django.db import connections
    from model_bakery import baker

    from agents.tests.test_nats_no_responders import make_nc
    from autotasks.models import AutomatedTask
    from core.tasks import sync_scheduled_tasks

    from .models import GroupSchedule

    CoreSettings.objects.get_or_create()
    agent = baker.make_recipe("agents.online_agent", version="2.12.0")
    p = Policy.objects.create(name="Retired", active=True)
    task = baker.make(
        "autotasks.AutomatedTask",
        agent=None,
        policy=p,
        task_supported_platforms=["windows"],
    )
    tracked = GroupSchedule.objects.create(
        agent=agent, task_pk=task.pk, task_name=task.win_task_name
    )
    try:
        with patch("core.tasks.nats.connect", new_callable=AsyncMock) as nc:
            nc.return_value = make_nc({agent.agent_id: "ok"})
            assert sync_scheduled_tasks() == "ok"
            assert not GroupSchedule.objects.filter(pk=tracked.pk).exists()
            assert AutomatedTask.objects.filter(pk=task.pk).exists()
    finally:
        asyncio.run(sync_to_async(connections.close_all)())
