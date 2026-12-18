from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import resolve
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Role, User
from clients.models import Client, Site

pytestmark = pytest.mark.django_db


@pytest.fixture
def install_request(settings):
    client = Client.objects.create(name="Test client")
    site = Site.objects.create(client=client, name="Allowed")
    role = Role.objects.create(name="Installers", can_install_agents=True)
    role.can_view_sites.add(site)
    user = User.objects.create(username="operator", role=role)
    installer = User.objects.create(username="installer", is_installer_user=True)
    settings.LATEST_AGENT_VER = "2.12.0"
    settings.SELF_HOSTED_AGENT_RELEASE = {
        "version": "2.12.0",
        "api_url": "https://api.example.org",
        "artifacts_url": "https://packages.example.org/",
        "sha256": {
            "tacticalagent-v2.12.0-linux-amd64": "a" * 64,
            "tacticalagent-v2.12.0-darwin-arm64": "b" * 64,
        },
    }

    def request(**changes):
        data = {
            "installMethod": "self-hosted",
            "client": client.pk,
            "site": site.pk,
            "agenttype": "workstation",
            "plat": "linux",
            "goarch": "amd64",
            "expires": 3,
            **changes,
        }
        path = "/agents/installer/"
        req = APIRequestFactory().post(path, data, format="json")
        force_authenticate(req, user=user)
        return resolve(path).func(req)

    with patch("agents.self_hosted_installer.AuthToken.objects.create") as issue:
        issue.return_value = (None, "test-only")
        yield request, issue, installer


@pytest.mark.parametrize(
    "platform, arch, verify",
    [("linux", "amd64", "sha256sum -c -"), ("darwin", "arm64", "shasum -a 256 -c -")],
)
def test_installer_dispatch(install_request, settings, platform, arch, verify):
    request, issue, installer = install_request
    response = request(plat=platform, goarch=arch)
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    name = f"tacticalagent-v2.12.0-{platform}-{arch}"
    assert response.data["url"] == f"https://packages.example.org/{name}"
    assert response.data["sha256"] == settings.SELF_HOSTED_AGENT_RELEASE["sha256"][name]
    command = response.data["cmd"]
    assert command.index(verify) < command.index("sudo")
    assert "--nomesh" in command
    issue.assert_called_once_with(user=installer, expiry=timedelta(hours=3))


def test_rejects_invalid_scope_before_issuing_token(install_request):
    request, issue, _ = install_request
    client = Client.objects.create(name="Other client")
    other = Site.objects.create(client=client, name="Excluded")
    assert request(site=other.pk, client=client.pk).status_code == 403
    assert request(client=client.pk).status_code == 400
    assert request(expires=25).status_code == 400
    assert request(plat="windows").status_code == 400
    issue.assert_not_called()


@pytest.mark.parametrize(
    "override",
    [
        {"version": "2.11.0"},
        {"sha256": {}},
        {"api_url": "http://api.example.org"},
        {"artifacts_url": "http://packages.example.org"},
    ],
)
def test_rejects_unverified_release(install_request, settings, override):
    request, issue, _ = install_request
    settings.SELF_HOSTED_AGENT_RELEASE.update(override)
    assert request().status_code == 400
    issue.assert_not_called()
