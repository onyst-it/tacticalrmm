from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from accounts.models import Role, User
from clients.models import Client, Site
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from software.inventory import record_software_inventory

from agents.asset_views import Activity, EndpointErrors, LiveStatus
from agents.models import Agent, AssetActivity
from agents.views import GetUpdateDeleteAgent

pytestmark = pytest.mark.django_db


@pytest.fixture
def assets():
    allowed = Client.objects.create(name="Allowed client")
    other = Client.objects.create(name="Other client")
    first = Agent.objects.create(
        hostname="Asset One",
        agent_id="test-asset-first",
        site=Site.objects.create(client=allowed, name="Head office"),
        time_zone="UTC",
        last_seen=timezone.now(),
        description="Legacy tag",
    )
    second = Agent.objects.create(
        hostname="Asset Two",
        agent_id="test-asset-second",
        site=Site.objects.create(client=other, name="Head office"),
    )
    role = Role.objects.create(
        name="Asset viewer",
        can_list_agents=True,
        can_view_eventlogs=True,
        can_list_software=True,
    )
    role.can_view_clients.add(allowed)
    user = User.objects.create(username="asset-viewer", role=role)
    return first, second, user


def test_role_scoped_status_and_activity(assets):
    first, second, user = assets
    factory = APIRequestFactory()
    req = factory.post(
        "/agents/live-status/",
        {"agent_ids": [first.agent_id, second.agent_id]},
        format="json",
    )
    force_authenticate(req, user=user)
    response = LiveStatus.as_view()(req)
    assert response.status_code == 200
    assert [asset["agent_id"] for asset in response.data] == [first.agent_id]
    assert set(response.data[0]) == {
        "agent_id",
        "status",
        "last_seen",
        "battery_status",
    }

    req = factory.get("/agents/asset/activity/")
    force_authenticate(req, user=user)
    assert Activity.as_view()(req, agent_id=second.agent_id).status_code == 403


def test_inventory_records_real_changes_and_preserves_first_baseline(assets):
    first, _, user = assets
    original = [{"name": "Old application", "version": "1"}]
    replacement = [{"name": "New application", "version": "2"}]
    assert record_software_inventory(first, original)
    assert not AssetActivity.objects.exists()
    assert not record_software_inventory(first, {"error": "unavailable"})
    assert record_software_inventory(first, replacement)
    assert record_software_inventory(first, replacement)
    events = set(AssetActivity.objects.values_list("kind", "title", "version"))
    assert events == {
        ("installed", "New application", "2"),
        ("uninstalled", "Old application", "1"),
    }
    req = APIRequestFactory().get("/agents/asset/activity/")
    force_authenticate(req, user=user)
    response = Activity.as_view()(req, agent_id=first.agent_id)
    assert response.status_code == 200
    assert len(response.data["results"]) == 2

    user.role.can_list_software = False
    user.role.save(update_fields=["can_list_software"])
    response = Activity.as_view()(req, agent_id=first.agent_id)
    assert response.data["results"] == []


def test_activity_loads_older_records_with_cursor(assets):
    first, _, user = assets
    observed = timezone.now()
    AssetActivity.objects.bulk_create(
        [
            AssetActivity(
                agent=first,
                occurred_at=observed,
                kind=AssetActivity.Kind.INSTALLED,
                title=f"Application {i}",
            )
            for i in range(27)
        ]
    )
    factory = APIRequestFactory()
    req = factory.get("/agents/asset/activity/")
    force_authenticate(req, user=user)
    page1 = Activity.as_view()(req, agent_id=first.agent_id).data
    assert len(page1["results"]) == 25
    assert page1["next"]

    req = factory.get(page1["next"])
    force_authenticate(req, user=user)
    page2 = Activity.as_view()(req, agent_id=first.agent_id).data
    assert len(page2["results"]) == 2
    assert page2["next"] is None
    assert not (
        {e["id"] for e in page1["results"]} & {e["id"] for e in page2["results"]}
    )


def test_metadata_validates_and_reads_legacy_tag(assets):
    first, _, _ = assets
    cls = GetUpdateDeleteAgent.InputSerializer
    incomplete = cls(instance=first, data={"leased": True}, partial=True)
    assert not incomplete.is_valid()
    lease = cls(
        instance=first,
        data={
            "tag": "Intake",
            "leased": True,
            "lease_term_months": 24,
            "lease_end_date": "2027-10-02",
            "warranty_expiration": "2027-11-04",
        },
        partial=True,
    )
    assert lease.is_valid(), lease.errors
    first = lease.save()
    assert first.description == "Intake"
    release = cls(instance=first, data={"leased": False}, partial=True)
    assert release.is_valid()
    first = release.save()
    assert first.lease_end_date is None and first.lease_term_months is None


def test_only_authorized_windows_errors_are_returned(assets):
    first, second, user = assets
    cache.clear()
    entries = [
        {
            "eventType": "ERROR",
            "eventID": 42,
            "record": 12,
            "source": "Test app",
            "time": "2026-11-07T16:30:00Z",
            "message": "x" * 900,
        },
        {"eventType": "INFO", "record": 13},
    ]
    req = APIRequestFactory().get("/agents/asset/asset-errors/")
    force_authenticate(req, user=user)
    with patch(
        "agents.asset_views._read_events", new=AsyncMock(return_value=[entries, []])
    ):
        result = EndpointErrors.as_view()(req, agent_id=first.agent_id)
        denied = EndpointErrors.as_view()(req, agent_id=second.agent_id)
    assert result.status_code == 200
    assert result.data["state"] == "ready"
    assert len(result.data["events"]) == 1
    assert len(result.data["events"][0]["message"]) == 480
    assert denied.status_code == 403

    cache.clear()
    first.last_seen = timezone.now() - timedelta(hours=1)
    first.save(update_fields=["last_seen"])
    assert (
        EndpointErrors.as_view()(req, agent_id=first.agent_id).data["state"]
        == "offline"
    )
