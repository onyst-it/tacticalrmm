import pytest
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from agents.models import Agent
from apiv3.views import AgentBattery
from clients.models import Client, Site

pytestmark = pytest.mark.django_db


@pytest.fixture
def agent():
    client = Client.objects.create(name="Battery test")
    site = Site.objects.create(client=client, name="Main")
    return Agent.objects.create(hostname="laptop", agent_id="battery-test", site=site)


def test_battery_post_updates_only_authenticated_agent(agent):
    user = User.objects.create(username="battery-test", agent=agent)
    other = Agent.objects.create(hostname="other", agent_id="other", site=agent.site)
    request = APIRequestFactory().post(
        "/api/v3/battery/", {"state": "on_battery", "percent": 0}, format="json"
    )
    force_authenticate(request, user=user)
    assert AgentBattery.as_view()(request).status_code == 204
    agent.refresh_from_db()
    other.refresh_from_db()
    assert agent.battery_status["state"] == "on_battery"
    assert agent.battery_status["percent"] == 0
    assert "source" not in agent.battery_status
    assert other.battery_status is None


@pytest.mark.parametrize("percent", [-1, 101, True, "50"])
def test_battery_rejects_invalid_percentage(agent, percent):
    user = User.objects.create(username="battery-test", agent=agent)
    request = APIRequestFactory().post(
        "/api/v3/battery/", {"state": "charging", "percent": percent}, format="json"
    )
    force_authenticate(request, user=user)
    assert AgentBattery.as_view()(request).status_code == 400
    agent.refresh_from_db()
    assert agent.battery_status is None


def test_battery_post_preserves_ups_source(agent):
    user = User.objects.create(username="battery-test", agent=agent)
    request = APIRequestFactory().post(
        "/api/v3/battery/",
        {"state": "plugged_in", "percent": 100, "source": "ups"},
        format="json",
    )
    force_authenticate(request, user=user)
    assert AgentBattery.as_view()(request).status_code == 204
    agent.refresh_from_db()
    assert agent.battery_status["source"] == "ups"
    assert agent.battery_status["state"] == "plugged_in"
    assert agent.battery_status["percent"] == 100


@pytest.mark.parametrize(
    "data",
    [
        {"state": "charging", "percent": 30, "source": "usb_battery"},
        {"state": "no_battery", "source": "ups"},
    ],
)
def test_battery_rejects_invalid_source(agent, data):
    user = User.objects.create(username="battery-test", agent=agent)
    request = APIRequestFactory().post("/api/v3/battery/", data, format="json")
    force_authenticate(request, user=user)
    assert AgentBattery.as_view()(request).status_code == 400
    agent.refresh_from_db()
    assert agent.battery_status is None
