import base64

import pytest
from accounts.models import User
from agents.models import Agent
from clients.models import Client, Site
from core.models import CoreSettings
from rest_framework.test import APIRequestFactory, force_authenticate

from .cortendesk import CortenDeskAgentPolicy, CortenDeskDeploymentSettings
from .models import CortenDeskDeploymentResult, Policy

pytestmark = pytest.mark.django_db


def request(view, user, method="get", data=None):
    factory = APIRequestFactory()
    build = getattr(factory, method)
    req = (
        build("/cortendesk/", data, format="json")
        if data is not None
        else build("/cortendesk/")
    )
    force_authenticate(req, user=user)
    return view.as_view()(req)


@pytest.fixture
def deployment():
    if not CoreSettings.objects.exists():
        CoreSettings.objects.create()
    admin = User.objects.create(username="administrator", is_superuser=True)
    user = User.objects.create(username="pilot-agent")
    policy = Policy.objects.create(name="CortenDesk pilot", active=True)
    client = Client.objects.create(name="Windows client")
    site = Site.objects.create(client=client, name="Office", workstation_policy=policy)
    device = Agent.objects.create(
        agent_id="desktop-pilot",
        hostname="PILOT",
        site=site,
        plat="windows",
        goarch="amd64",
        monitoring_type="workstation",
    )
    user.agent = device
    user.save(update_fields=["agent"])
    inputs = {
        "enabled": True,
        "origin": "https://console.example.test",
        "client_api_origin": "https://client.example.test",
        "id_host": "id.example.test",
        "id_port": 21116,
        "relay_host": "relay.example.test",
        "relay_port": 21117,
        "public_key": base64.b64encode(b"x" * 32).decode(),
        "policy_ids": [policy.pk],
    }
    return admin, user, policy, inputs


def test_builtin_policy_starts_unassigned_and_rejects_agent_admin_access(deployment):
    admin, user, _, inputs = deployment
    default = request(CortenDeskDeploymentSettings, admin)
    assert default.data["enabled"] is False
    assert default.data["policy_ids"] == []
    assert request(CortenDeskAgentPolicy, user).status_code == 204
    assert request(CortenDeskDeploymentSettings, user).status_code == 403
    assert request(CortenDeskDeploymentSettings, user, "put", inputs).status_code == 403
    assert request(CortenDeskAgentPolicy, admin).status_code == 404
    unassigned = {**inputs, "policy_ids": []}
    assert (
        request(CortenDeskDeploymentSettings, admin, "put", unassigned).status_code
        == 200
    )
    assert request(CortenDeskAgentPolicy, user).status_code == 204


def test_policy_follows_inheritance_and_exclusions_and_records_revision(deployment):
    admin, user, policy, inputs = deployment
    assert (
        request(CortenDeskDeploymentSettings, admin, "put", inputs).status_code == 200
    )
    response = request(CortenDeskAgentPolicy, user)
    assert response.status_code == 200
    assert response.data["id_server"] == "id.example.test:21116"
    assert response.data["relay_server"] == "relay.example.test:21117"
    assert response.data["client_api_origin"] == "https://client.example.test"
    assert "token" not in response.data
    report = {"revision": response.data["revision"], "state": "compliant"}
    assert (
        request(
            CortenDeskAgentPolicy, user, "post", {**report, "revision": "stale"}
        ).status_code
        == 400
    )
    assert request(CortenDeskAgentPolicy, user, "post", report).status_code == 204
    assert CortenDeskDeploymentResult.objects.get(agent=user.agent).state == "compliant"
    assert (
        request(CortenDeskDeploymentSettings, admin).data["reports"][0]["state"]
        == "compliant"
    )
    policy.excluded_agents.add(user.agent)
    assert request(CortenDeskAgentPolicy, user).status_code == 204


def test_secure_websocket_policy_uses_hostnames_without_native_tcp_ports(deployment):
    admin, user, _, inputs = deployment
    assert (
        request(
            CortenDeskDeploymentSettings,
            admin,
            "put",
            {**inputs, "use_websocket": True},
        ).status_code
        == 200
    )
    desired = request(CortenDeskAgentPolicy, user).data
    assert desired["use_websocket"] is True
    assert desired["id_server"] == inputs["id_host"]
    assert desired["relay_server"] == inputs["relay_host"]
