import json
import os
from unittest.mock import patch

from django.conf import settings
from model_bakery import baker

from logs.models import PendingAction
from tacticalrmm.test import TacticalTestCase

from .serializers import InstalledSoftwareSerializer

base_url = "/software"


class TestSoftwareViews(TacticalTestCase):
    def setUp(self):
        self.authenticate()
        self.setup_coresettings()

    def test_retired_package_catalog_is_unavailable(self):
        response = self.client.get(f"{base_url}/chocos/")
        self.assertEqual(response.status_code, 404)

    def test_get_installed_software(self):
        # test a call where agent doesn't exist
        resp = self.client.get("/software/dytthgc/", format="json")
        self.assertEqual(resp.status_code, 404)

        agent = baker.make_recipe("agents.agent")
        url = f"{base_url}/{agent.agent_id}/"

        # test without agent software
        resp = self.client.get(url, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, [])

        # make some software
        software = baker.make(
            "software.InstalledSoftware",
            agent=agent,
            software={},
        )

        serializer = InstalledSoftwareSerializer(software)
        resp = self.client.get(url, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, serializer.data)

        # test checking all software (multiple agents)
        serializer = InstalledSoftwareSerializer([software], many=True)
        resp = self.client.get(f"{base_url}/", format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, serializer.data)

        self.check_not_authenticated("get", url)

    @patch("agents.models.Agent.nats_cmd")
    def test_retired_package_install_does_not_dispatch(self, nats_cmd):
        agent = baker.make_recipe("agents.online_agent")
        response = self.client.post(
            f"{base_url}/{agent.agent_id}/", {"name": "duplicati"}, format="json"
        )
        self.assertEqual(response.status_code, 405)
        nats_cmd.assert_not_called()
        self.assertFalse(PendingAction.objects.filter(agent=agent).exists())

    @patch("agents.models.Agent.nats_cmd")
    def test_refresh_installed_software(self, nats_cmd):
        url = f"{base_url}/76fytfuytff66565f65/"
        r = self.client.put(url, format="json")
        self.assertEqual(r.status_code, 404)

        nats_cmd.return_value = "timeout"
        agent = baker.make_recipe("agents.agent")
        baker.make(
            "software.InstalledSoftware",
            agent=agent,
            software={},
        )
        url = f"{base_url}/{agent.agent_id}/"
        r = self.client.put(url, format="json")
        self.assertEqual(r.status_code, 400)

        with open(
            os.path.join(settings.BASE_DIR, "tacticalrmm/test_data/software1.json")
        ) as f:
            sw = json.load(f)

        nats_cmd.reset_mock()
        nats_cmd.return_value = sw
        r = self.client.put(url, format="json")
        self.assertEqual(r.status_code, 200)

        s = agent.installedsoftware_set.first()
        s.delete()
        r = self.client.put(url, format="json")
        self.assertEqual(r.status_code, 200)

        self.check_not_authenticated("put", url)


class TestSoftwarePermissions(TacticalTestCase):
    def setUp(self):
        self.setup_coresettings()
        self.setup_client()

    def test_list_software_permissions(self):
        agent = baker.make_recipe("agents.agent")
        unauthorized_agent = baker.make_recipe("agents.agent")
        software = baker.make("software.InstalledSoftware", software={}, agent=agent)
        unauthorized_software = baker.make(  # noqa
            "software.InstalledSoftware", software={}, agent=unauthorized_agent
        )

        # test super user access
        self.check_authorized_superuser("get", f"{base_url}/")
        self.check_authorized_superuser("get", f"{base_url}/{agent.agent_id}/")

        user = self.create_user_with_roles([])
        self.client.force_authenticate(user=user)

        self.check_not_authorized("get", f"{base_url}/")
        self.check_not_authorized("get", f"{base_url}/{agent.agent_id}/")

        # add list software role to user
        user.role.can_list_software = True
        user.role.save()

        r = self.check_authorized("get", f"{base_url}/")
        self.assertEqual(len(r.data), 2)
        self.check_authorized("get", f"{base_url}/{agent.agent_id}/")

        # test limiting to client
        user.role.can_view_clients.set([software.agent.client])
        self.check_not_authorized("get", f"{base_url}/{unauthorized_agent.agent_id}/")
        self.check_authorized("get", f"{base_url}/{agent.agent_id}/")

        # make sure queryset is limited too
        r = self.client.get(f"{base_url}/")
        self.assertEqual(len(r.data), 1)

    @patch("agents.models.Agent.nats_cmd")
    def test_refresh_software_permissions(self, nats_cmd):
        agent = baker.make_recipe("agents.agent")
        unauthorized_agent = baker.make_recipe("agents.agent")
        software = baker.make(  # noqa
            "software.InstalledSoftware", software={}, agent=agent
        )
        unauthorized_software = baker.make(  # noqa
            "software.InstalledSoftware", software={}, agent=unauthorized_agent
        )

        nats_cmd.return_value = []
        agent_url = f"{base_url}/{agent.agent_id}/"
        unauthorized_url = f"{base_url}/{unauthorized_agent.agent_id}/"

        self.check_authorized_superuser("put", agent_url)
        self.check_authorized_superuser("put", unauthorized_url)

        user = self.create_user_with_roles([])
        self.client.force_authenticate(user=user)
        self.check_not_authorized("put", agent_url)
        self.check_not_authorized("put", unauthorized_url)

        user.role.can_manage_software = True
        user.role.save()
        self.check_authorized("put", agent_url)
        self.check_authorized("put", unauthorized_url)

        user.role.can_view_sites.set([agent.site])
        self.check_authorized("put", agent_url)
        self.check_not_authorized("put", unauthorized_url)

    def test_uninstall_software(self):
        agent = baker.make_recipe("agents.agent")
        baker.make("software.InstalledSoftware", software={}, agent=agent)
        url = f"{base_url}/{agent.agent_id}/uninstall/"

        user = self.create_user_with_roles([])
        self.client.force_authenticate(user=user)

        self.check_not_authorized("post", url)

        user.role.can_manage_software = True
        user.role.save()

        # still should fail, uninstall needs send_cmd perms
        self.check_not_authorized("post", url)

        user.role.can_send_cmd = True
        user.role.save()

        # should work now
        self.check_authorized("post", url)
